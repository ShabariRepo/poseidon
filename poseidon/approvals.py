"""The trust dial. Writes and commands pause the turn and ask in chat;
"always allow" saves a pattern rule so trust accumulates over time.
"""
import asyncio
import fnmatch
import glob
import uuid
from pathlib import PurePath

from .config import load_config, save_config

APPROVAL_TIMEOUT_SECS = 600


# Characters that let one command line run a second command or redirect output.
# Checked even inside quotes: quoting rules differ between sh and cmd.exe, and a
# needless question is cheaper than a missed one.
_SHELL_CONTROL = (";", "&", "|", "<", ">", "`", "$(", "\n", "\r")
# Commands whose arguments are themselves commands, so the word alone says nothing.
_WRAPPERS = {"sudo", "doas", "env", "nohup", "time", "xargs", "sh", "bash", "zsh", "dash",
             "fish", "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh"}


def _is_compound(command: str) -> bool:
    return any(c in command for c in _SHELL_CONTROL)


def derive_pattern(tool: str, subject: str) -> str:
    """What 'always allow' generalizes to: same command word, or same directory."""
    if tool == "run_command":
        head = subject.split()[0] if subject.split() else subject
        if _is_compound(subject) or "=" in head or PurePath(head).name in _WRAPPERS:
            return glob.escape(subject)  # only this exact command
        return f"{head} *" if " " in subject else head
    if tool in ("schedule_task",):
        return "*"
    if tool in ("send_email", "slack_post", "mcp"):
        return subject  # that recipient / channel / server.tool
    return str(PurePath(subject).parent / "*")


class ApprovalBroker:
    def __init__(self):
        self._pending: dict[str, asyncio.Future] = {}

    def _rule_allows(self, tool: str, subject: str) -> bool:
        rules = load_config().get("approvals", {}).get("rules", [])
        if tool == "run_command" and _is_compound(subject):
            # "git *" must not cover "git status; rm -rf ~"
            exact = (subject, glob.escape(subject))
            return any(r.get("tool") == tool and r.get("pattern") in exact for r in rules)
        return any(
            r.get("tool") == tool and fnmatch.fnmatch(subject, r.get("pattern", ""))
            for r in rules
        )

    # permission presets: one dial for non-technical users.
    # careful   — everything asks (default)
    # balanced  — file edits auto-approved (they're versioned), commands/sends ask
    # autonomous— everything but outward sends (email/slack) auto-approved
    MODE_AUTO = {
        "careful": set(),
        "balanced": {"write_file", "edit_file", "edit_spreadsheet"},
        "autonomous": {"write_file", "edit_file", "edit_spreadsheet", "run_command", "schedule_task"},
    }

    async def request(self, emit, tool: str, subject: str, detail: str, unattended: bool = False) -> dict:
        """Returns {"approved": bool, "always": bool, "auto": bool}."""
        mode = (load_config().get("approvals", {}) or {}).get("mode", "careful")
        if tool in self.MODE_AUTO.get(mode, set()):
            return {"approved": True, "always": False, "auto": True}
        if self._rule_allows(tool, subject):
            return {"approved": True, "always": False, "auto": True}
        if unattended:
            # nobody's watching: only pre-earned trust ("always allow" rules) acts
            return {"approved": False, "always": False, "auto": True, "unattended": True}

        aid = uuid.uuid4().hex[:12]
        fut: asyncio.Future = asyncio.get_event_loop().create_future()
        self._pending[aid] = fut
        await emit(
            {
                "type": "approval_required",
                "id": aid,
                "tool": tool,
                "subject": subject,
                "detail": detail[:4000],
            }
        )
        try:
            result = await asyncio.wait_for(fut, timeout=APPROVAL_TIMEOUT_SECS)
        except asyncio.TimeoutError:
            result = {"approved": False, "always": False, "timeout": True}
        finally:
            self._pending.pop(aid, None)

        if result.get("approved") and result.get("always"):
            cfg = load_config()
            cfg.setdefault("approvals", {}).setdefault("rules", []).append(
                {"tool": tool, "pattern": derive_pattern(tool, subject)}
            )
            save_config(cfg)
        result["auto"] = False
        return result

    def resolve(self, aid: str, approved: bool, always: bool) -> bool:
        fut = self._pending.get(aid)
        if fut and not fut.done():
            fut.set_result({"approved": approved, "always": always})
            return True
        return False
