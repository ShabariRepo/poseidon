"""Sign in with ChatGPT and use the plan as a model provider.

Follows OpenAI's route for open-source and local apps ("ChatGPT plan usage",
https://developers.openai.com/siwc/token-sharing-open-source, a preview):
dynamic client registration on first sign-in, PKCE + state + nonce, a
127.0.0.1 loopback callback, a verified ID token, and inference on the public
Responses API (store false, stream true). The module name stays `codex` and
the provider type stays "codex" so saved configs keep loading.

Files in ~/.poseidon:
  chatgpt_auth.json  the account: issued client id, identity, tokens (0600)
  chatgpt_host_id    this machine's ext_agent_host_id; never copied with the
                     credentials, so a VM keeps its own (self-hosted VM guide)
  codex_auth.json    a sign-in from before 0.16 (Codex CLI route); only read
                     to tell the user to sign in again
"""
import asyncio
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import uuid
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from .config import CONFIG_DIR

ISSUER = "https://auth.openai.com"
AUTHORIZE_URL = f"{ISSUER}/api/accounts/authorize"
TOKEN_URL = f"{ISSUER}/api/accounts/oauth/token"
REVOKE_URL = f"{ISSUER}/api/accounts/oauth/revoke"
JWKS_URL = f"{ISSUER}/.well-known/jwks.json"
API = "https://api.openai.com/v1"
RESOURCE = API
REGISTRATION_CLIENT = "dynamic_agent_client"  # first sign-in only, never saved
AGENT_NAME = "Poseidon"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
SCOPES = f"openid profile email offline_access resource.invoke {PLAN_SCOPE}"
CALLBACK_PATH = "/auth/callback"
PREFERRED_PORT = 1455  # only the port may change between sign-ins
SIGNIN_TIMEOUT = 600
EXPIRY_SKEW = 120  # refresh this many seconds before the access token expires
CLOCK_LEEWAY = 60
NAMESPACE = "poseidon"  # this route takes function tools only inside a namespace

AUTH_PATH = CONFIG_DIR / "chatgpt_auth.json"
HOST_ID_PATH = CONFIG_DIR / "chatgpt_host_id"
LEGACY_AUTH_PATH = CONFIG_DIR / "codex_auth.json"

_transport: httpx.AsyncBaseTransport | None = None  # tests swap in a MockTransport
_jwks_cache: dict = {"keys": {}, "at": 0.0}
_refresh_lock = asyncio.Lock()


class ChatGPTError(RuntimeError):
    """A failure the user can act on; the message is shown as is."""


class SignInRequired(ChatGPTError):
    pass


def _client(timeout=30) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout, transport=_transport)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _b64url_decode(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# ---------- files ----------
def _write_private(path, text: str) -> None:
    """Atomic write, owner-only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def host_id() -> str:
    """This host's ext_agent_host_id, created once before the first sign-in."""
    try:
        v = HOST_ID_PATH.read_text().strip()
        if v.startswith("urn:uuid:"):
            return v
    except OSError:
        pass
    v = f"urn:uuid:{uuid.uuid4()}"
    _write_private(HOST_ID_PATH, v + "\n")
    return v


def load_record() -> dict:
    try:
        d = json.loads(AUTH_PATH.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_record(rec: dict) -> None:
    _write_private(AUTH_PATH, json.dumps(rec, indent=2))


def _has_plan(rec: dict) -> bool:
    return bool(rec.get("access_token")) and PLAN_SCOPE in (rec.get("scopes") or [])


def is_linked() -> bool:
    return _has_plan(load_record())


def status() -> dict:
    rec = load_record()
    if rec.get("access_token"):
        return {"linked": _has_plan(rec), "email": rec.get("email", ""),
                "plan_enabled": _has_plan(rec)}
    return {"linked": False, "email": rec.get("email", ""),
            "old_signin": LEGACY_AUTH_PATH.exists()}


def _clear_tokens(rec: dict) -> None:
    """Drop the tokens, keep the account/client mapping for the next sign-in."""
    for k in ("access_token", "refresh_token", "id_token", "expires_at",
              "earliest_refresh_at", "expires_in"):
        rec.pop(k, None)
    rec["scopes"] = []
    _save_record(rec)


# ---------- ID token (RS256, verified against OpenAI's JWKS) ----------
_SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")


def _rsa_verify(n: int, e: int, signing_input: bytes, sig: bytes) -> bool:
    k = (n.bit_length() + 7) // 8
    if n.bit_length() < 2048 or len(sig) != k:
        return False
    s = int.from_bytes(sig, "big")
    if s >= n:
        return False
    em = pow(s, e, n).to_bytes(k, "big")
    t = _SHA256_DIGEST_INFO + hashlib.sha256(signing_input).digest()
    if k < len(t) + 11:
        return False
    expected = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    return hmac.compare_digest(em, expected)


async def _jwks(force=False) -> dict:
    if force or not _jwks_cache["keys"] or time.time() - _jwks_cache["at"] > 3600:
        async with _client() as c:
            r = await c.get(JWKS_URL)
        r.raise_for_status()
        keys = {}
        for k in r.json().get("keys", []):
            if k.get("kty") == "RSA" and k.get("kid") and k.get("use", "sig") == "sig":
                keys[k["kid"]] = (int.from_bytes(_b64url_decode(k["n"]), "big"),
                                  int.from_bytes(_b64url_decode(k["e"]), "big"))
        _jwks_cache.update(keys=keys, at=time.time())
    return _jwks_cache["keys"]


async def verify_id_token(id_token: str, client_id: str, nonce: str) -> dict:
    """Return the claims of a valid ID token, or raise ChatGPTError."""
    try:
        h64, p64, s64 = id_token.split(".")
        header = json.loads(_b64url_decode(h64))
        claims = json.loads(_b64url_decode(p64))
        sig = _b64url_decode(s64)
    except (ValueError, TypeError):
        raise ChatGPTError("OpenAI sent an ID token Poseidon could not read. Sign in again.")
    if header.get("alg") != "RS256":
        raise ChatGPTError("The ID token is not signed the way OpenAI documents (RS256).")
    keys = await _jwks()
    if header.get("kid") not in keys:
        keys = await _jwks(force=True)  # OpenAI may have rotated its keys
    key = keys.get(header.get("kid"))
    if not key or not _rsa_verify(*key, f"{h64}.{p64}".encode(), sig):
        raise ChatGPTError("The ID token's signature did not check out. Sign in again.")
    now = time.time()
    aud = claims.get("aud")
    auds = aud if isinstance(aud, list) else [aud]
    if claims.get("iss") != ISSUER:
        raise ChatGPTError("The ID token came from an unexpected issuer.")
    if client_id not in auds or (len(auds) > 1 and claims.get("azp") != client_id):
        raise ChatGPTError("The ID token was issued for a different app.")
    if not isinstance(claims.get("exp"), (int, float)) or claims["exp"] < now - CLOCK_LEEWAY:
        raise ChatGPTError("The ID token has expired. Sign in again.")
    if not hmac.compare_digest(str(claims.get("nonce", "")), nonce):
        raise ChatGPTError("The ID token does not belong to this sign-in. Sign in again.")
    if not claims.get("sub"):
        raise ChatGPTError("The ID token has no account identity.")
    return claims


# ---------- sign-in ----------
_pending: dict = {"status": "idle"}  # one attempt at a time


def signin_status() -> dict:
    return {"status": _pending.get("status", "idle"), "error": _pending.get("error", ""),
            "warning": _pending.get("warning", "")}


async def _close_listener():
    server = _pending.pop("server", None)
    if server:
        server.close()
        try:
            await server.wait_closed()
        except Exception:
            pass


async def _listen():
    for port in (PREFERRED_PORT, 0):
        try:
            server = await asyncio.start_server(_on_connection, "127.0.0.1", port)
            return server, server.sockets[0].getsockname()[1]
        except OSError:
            continue
    raise ChatGPTError("Poseidon could not open a port on 127.0.0.1 for the sign-in callback.")


async def begin_signin() -> dict:
    """Start the listener and return the URL to open in the browser."""
    await _close_listener()
    rec = load_record()
    issued = rec.get("client_id") or ""
    verifier = _b64url(secrets.token_bytes(48))
    state, nonce = _b64url(secrets.token_bytes(32)), _b64url(secrets.token_bytes(32))
    server, port = await _listen()
    redirect_uri = f"http://127.0.0.1:{port}{CALLBACK_PATH}"
    params = {
        "client_id": issued or REGISTRATION_CLIENT,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": SCOPES,
        "resource": RESOURCE,
        "state": state,
        "nonce": nonce,
        "code_challenge": _b64url(hashlib.sha256(verifier.encode()).digest()),
        "code_challenge_method": "S256",
        "ext_agent_host_id": host_id(),
    }
    if issued:
        if rec.get("id_token"):
            params["id_token_hint"] = rec["id_token"]
        if rec.get("email"):
            params["login_hint"] = rec["email"]
    else:
        params["agent_name_hint"] = AGENT_NAME
    _pending.clear()
    _pending.update(status="waiting", error="", warning="", state=state, nonce=nonce,
                    verifier=verifier, redirect_uri=redirect_uri, client_id=issued,
                    subject=rec.get("subject", "") if issued else "", server=server)

    async def expire(expected):
        await asyncio.sleep(SIGNIN_TIMEOUT)
        if _pending.get("state") == expected and _pending.get("status") == "waiting":
            _pending.update(status="error", error="The sign-in timed out. Try again.")
            await _close_listener()

    asyncio.ensure_future(expire(state))
    # Holds id_token_hint on reauthorization: return it, never log it.
    return {"auth_url": f"{AUTHORIZE_URL}?{urlencode(params)}", "status": "waiting"}


def _fail(msg: str) -> tuple[int, str]:
    _pending.update(status="error", error=msg)
    return 400, msg


async def handle_callback(query: dict) -> tuple[int, str]:
    """Validate the loopback callback, exchange the code, store the account.
    Returns (HTTP status, message for the browser tab)."""
    q = {k: (v[0] if isinstance(v, list) else v) for k, v in query.items()}
    if _pending.get("status") != "waiting" or not hmac.compare_digest(
            str(q.get("state", "")), str(_pending.get("state", ""))):
        return 400, "This sign-in does not match the one Poseidon started. Start again from Poseidon."
    if q.get("iss") and q["iss"] != ISSUER:
        return _fail("The sign-in came back from an unexpected issuer.")
    if q.get("error"):
        if q["error"] == "access_denied":
            return _fail("ChatGPT plan use was not allowed. Sign in again and allow it, "
                         "or use an API key instead.")
        return _fail(f"Sign-in failed: {q.get('error_description') or q['error']}")
    if not q.get("code"):
        return _fail("The sign-in came back without a code. Try again.")

    client_id = _pending["client_id"]
    if client_id:
        if q.get("client_id") and q["client_id"] != client_id:
            return _fail("OpenAI returned a different app registration. Sign-in stopped.")
    else:
        client_id = q.get("client_id") or ""
        if not client_id or client_id == REGISTRATION_CLIENT:
            return _fail("Registration did not finish (no app id came back). Try again.")

    try:
        async with _client() as c:
            r = await c.post(TOKEN_URL, data={
                "grant_type": "authorization_code", "client_id": client_id,
                "code": q["code"], "code_verifier": _pending["verifier"],
                "redirect_uri": _pending["redirect_uri"], "resource": RESOURCE})
    except httpx.HTTPError:
        return _fail("Could not reach OpenAI to finish the sign-in. Check your connection and try again.")
    if r.status_code >= 400:
        code = _error_code(r)
        if code == "invalid_grant":
            return _fail("That sign-in code was already used or expired. Try again.")
        return _fail(f"OpenAI refused the sign-in ({r.status_code} {code or ''}).".replace(" )", ")"))
    tok = r.json()

    try:
        claims = await verify_id_token(tok.get("id_token", ""), client_id, _pending["nonce"])
    except ChatGPTError as e:
        return _fail(str(e))
    except httpx.HTTPError:
        return _fail("Could not fetch OpenAI's signing keys to check the sign-in. Try again.")
    if _pending["subject"] and claims["sub"] != _pending["subject"]:
        return _fail("You signed in as a different ChatGPT account than the saved one. Sign out first to switch.")

    now = time.time()
    scopes = sorted((tok.get("scope") or "").split())
    rec = {
        "email": claims.get("email", ""),
        "issuer": ISSUER,
        "subject": claims["sub"],
        "client_id": client_id,
        "ext_agent_host_id": host_id(),
        "id_token": tok["id_token"],
        "access_token": tok.get("access_token", ""),
        "refresh_token": tok.get("refresh_token", ""),
        "token_type": tok.get("token_type", "Bearer"),
        "expires_in": tok.get("expires_in", 3600),
        "expires_at": now + float(tok.get("expires_in", 3600)),
        "earliest_refresh_at": tok.get("earliest_refresh_at"),
        "scopes": scopes,
        "saved_at": datetime.now(timezone.utc).isoformat(),
    }
    _save_record(rec)
    LEGACY_AUTH_PATH.unlink(missing_ok=True)
    if PLAN_SCOPE not in scopes:
        _pending.update(status="no_plan", warning=(
            "Signed in, but ChatGPT plan use was not allowed, so Poseidon can't use it yet. "
            "Sign in again and allow it, or use an API key."))
        return 200, "Signed in, but ChatGPT plan use was not allowed. Return to Poseidon."
    _pending["status"] = "authorized"
    return 200, "Signed in. You can close this tab and return to Poseidon."


async def _on_connection(reader, writer):
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10)
    except Exception:
        writer.close()
        return
    status, message = 500, "Something went wrong. Return to Poseidon and try again."
    try:
        parts = head.split(b"\r\n", 1)[0].decode(errors="replace").split(" ")
        target = urlparse(parts[1] if len(parts) > 1 else "/")
        if target.path != CALLBACK_PATH:
            status, message = 404, "Not the sign-in callback."
        else:
            status, message = await handle_callback(parse_qs(target.query))
            if _pending.get("status") != "waiting":
                asyncio.ensure_future(_close_listener())
    except Exception:
        _pending.update(status="error", error="The sign-in failed unexpectedly. Try again.")
    body = ("<!doctype html><meta charset='utf-8'><title>Poseidon</title>"
            "<body style='font-family:system-ui;display:grid;place-items:center;height:90vh'>"
            f"<p style='max-width:28rem;text-align:center'>{_html(message)}</p></body>").encode()
    writer.write((f"HTTP/1.1 {status} {'OK' if status == 200 else 'Error'}\r\n"
                  f"Content-Type: text/html; charset=utf-8\r\nContent-Length: {len(body)}\r\n"
                  "Connection: close\r\n\r\n").encode() + body)
    try:
        await writer.drain()
    finally:
        writer.close()


def _html(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


async def logout() -> dict:
    """Revoke the refresh token at OpenAI, then clear the tokens here."""
    rec = load_record()
    LEGACY_AUTH_PATH.unlink(missing_ok=True)
    revoked = not rec.get("refresh_token")
    for attempt in range(3):
        if revoked:
            break
        try:
            async with _client() as c:
                r = await c.post(REVOKE_URL, data={
                    "token": rec["refresh_token"], "token_type_hint": "refresh_token",
                    "client_id": rec.get("client_id", "")})
            if r.status_code == 200:
                revoked = True
            elif r.status_code < 500:
                break
        except httpx.HTTPError:
            pass
        if not revoked:
            await asyncio.sleep(0.5 * (attempt + 1))
    if rec:
        _clear_tokens(rec)
    return {"ok": True, "revoked": revoked}


# ---------- tokens ----------
def _error_code(r: httpx.Response) -> str:
    try:
        d = r.json()
    except ValueError:
        return ""
    err = d.get("error")
    if isinstance(err, dict):
        return err.get("code") or err.get("type") or ""
    return err or d.get("code") or ""


_DEAD_REFRESH = {"invalid_grant", "invalid_refresh_token", "token_expired",
                 "refresh_token_expired", "refresh_token_invalidated", "refresh_token_reused"}


async def _refresh(rec: dict) -> dict:
    if not rec.get("refresh_token"):
        _clear_tokens(rec)
        raise SignInRequired("Your ChatGPT sign-in has ended. Sign in again in Settings.")
    try:
        async with _client() as c:
            r = await c.post(TOKEN_URL, data={
                "grant_type": "refresh_token", "client_id": rec["client_id"],
                "refresh_token": rec["refresh_token"], "resource": RESOURCE})
    except httpx.HTTPError:
        raise ChatGPTError("Could not reach OpenAI to renew your ChatGPT sign-in. Try again shortly.")
    if r.status_code >= 400:
        code = _error_code(r)
        if code in _DEAD_REFRESH:
            _clear_tokens(rec)
            raise SignInRequired("Your ChatGPT sign-in has ended. Sign in again in Settings.")
        if code == "invalid_client":
            raise ChatGPTError("OpenAI no longer recognises Poseidon's registration (invalid_client). "
                               "Sign out and sign in again.")
        raise ChatGPTError(f"Could not renew your ChatGPT sign-in ({r.status_code}). Try again shortly.")
    tok = r.json()
    now = time.time()
    rec.update(access_token=tok["access_token"],
               refresh_token=tok.get("refresh_token", rec["refresh_token"]),
               expires_in=tok.get("expires_in", 3600),
               expires_at=now + float(tok.get("expires_in", 3600)),
               earliest_refresh_at=tok.get("earliest_refresh_at"))
    if tok.get("scope"):
        rec["scopes"] = sorted(tok["scope"].split())
    _save_record(rec)
    return rec


def _needs_refresh(rec: dict) -> bool:
    now = time.time()
    exp = float(rec.get("expires_at") or 0)
    if now >= exp:
        return True
    early = rec.get("earliest_refresh_at")
    if isinstance(early, (int, float)) and now < early:
        return False
    return now >= exp - EXPIRY_SKEW


async def valid_record() -> dict:
    rec = load_record()
    if not rec.get("access_token"):
        if LEGACY_AUTH_PATH.exists():
            raise SignInRequired("Poseidon now signs in to ChatGPT through OpenAI's route for "
                                 "open-source apps. Sign in again in Settings.")
        raise SignInRequired("Not signed in to ChatGPT. Sign in in Settings.")
    if PLAN_SCOPE not in rec.get("scopes", []):
        raise SignInRequired("ChatGPT plan use isn't allowed for this sign-in. Sign in again and "
                             "allow it, or use an API key.")
    if _needs_refresh(rec):
        async with _refresh_lock:  # rotating refresh tokens: one refresh at a time
            rec = load_record()
            if _needs_refresh(rec):
                rec = await _refresh(rec)
    return rec


# ---------- errors from the Responses API ----------
_USAGE_LINK = "Open ChatGPT, then Settings > Usage, to see your limits."
_CODE_MESSAGES = {
    "subscription_sharing_usage_limit_exceeded":
        "You've reached the usage limit for ChatGPT plan use in Poseidon. " + _USAGE_LINK,
    "subscription_sharing_usage_unavailable":
        "ChatGPT couldn't check your plan's usage right now. Try again in a minute.",
    "subscription_sharing_user_not_eligible":
        "Your ChatGPT plan or workspace can't be used from other apps.",
    "subscription_sharing_user_unavailable":
        "ChatGPT couldn't load your account right now. Try again in a minute.",
    "subscription_sharing_invalid_user":
        "ChatGPT couldn't validate your sign-in. Sign out and sign in again in Settings.",
    "subscription_sharing_route_not_supported":
        "ChatGPT refused this kind of request from Poseidon.",
}


def _api_error(status: int, body: str, request_id: str, code: str = "", param: str = "",
               message: str = "") -> ChatGPTError:
    if not code and body:
        try:
            d = json.loads(body)
            err = d.get("error") if isinstance(d.get("error"), dict) else {}
            code, param = err.get("code") or "", err.get("param") or ""
            message = err.get("message") or d.get("detail") or ""
        except (ValueError, AttributeError):
            message = body[:300]
    text = _CODE_MESSAGES.get(code)
    if code == "subscription_sharing_unsupported_capability":
        text = f"ChatGPT plan use doesn't support part of this request ({param or 'unknown'})."
    if not text:
        if status == 401:
            text = "ChatGPT didn't accept the sign-in. Sign out and sign in again in Settings."
        elif status == 403:
            text = f"ChatGPT refused the request: {message or 'permission or region check'}."
        elif status == 503:
            text = "ChatGPT plan use is unavailable right now. Try again shortly."
        else:
            text = f"ChatGPT returned an error{f' ({status})' if status else ''}: {message or code or 'unknown'}."
    ref = f" [{code}]" if code else ""
    rid = f" (request {request_id})" if request_id else ""
    err = SignInRequired if code == "subscription_sharing_invalid_user" else ChatGPTError
    return err(text + ref + rid)


# ---------- models ----------
async def list_models() -> list[dict]:
    rec = await valid_record()
    async with _client() as c:
        r = await c.get(f"{API}/models", headers={"Authorization": f"Bearer {rec['access_token']}"})
    if r.status_code >= 400:
        raise _api_error(r.status_code, r.text, r.headers.get("x-request-id", ""))
    d = r.json()
    rows = d.get("models") if isinstance(d.get("models"), list) else d.get("data", [])
    return [{"slug": m.get("slug") or m.get("id"),
             "display_name": m.get("display_name") or m.get("slug") or m.get("id")}
            for m in rows if m.get("visibility") == "list" and (m.get("slug") or m.get("id"))]


# ---------- chat-completions <-> Responses translation ----------
def _to_responses(messages: list) -> tuple[str, list]:
    """(instructions, input items). System messages become instructions: this
    route rejects system-role items."""
    instructions, items = [], []
    for m in messages:
        role = m.get("role")
        if role == "system":
            if isinstance(m.get("content"), str):
                instructions.append(m["content"])
            continue
        if role == "tool":
            items.append({"type": "function_call_output", "call_id": m.get("tool_call_id", ""),
                          "output": m.get("content", "")})
            continue
        if role == "assistant" and m.get("tool_calls"):
            if m.get("content"):
                items.append({"type": "message", "role": "assistant",
                              "content": [{"type": "output_text", "text": m["content"]}]})
            for tc in m["tool_calls"]:
                fn = tc.get("function", {})
                items.append({"type": "function_call", "call_id": tc.get("id", ""),
                              "namespace": NAMESPACE, "name": fn.get("name", ""),
                              "arguments": fn.get("arguments", "")})
            continue
        text = m.get("content")
        if isinstance(text, str) and text:
            tt = "output_text" if role == "assistant" else "input_text"
            items.append({"type": "message", "role": role, "content": [{"type": tt, "text": text}]})
    return "\n\n".join(instructions), items


def _responses_tools(tools: list | None) -> list | None:
    if not tools:
        return None
    fns = [{"type": "function", "name": t.get("function", {}).get("name"),
            "description": t.get("function", {}).get("description", ""),
            "parameters": t.get("function", {}).get("parameters", {})} for t in tools]
    return [{"type": "namespace", "name": NAMESPACE,
             "description": "Poseidon's tools for files, commands, tasks and connected apps.",
             "tools": fns}]


def _usage(resp: dict):
    u = (resp or {}).get("usage")
    if not u:
        return None
    return {"prompt_tokens": u.get("input_tokens", 0), "completion_tokens": u.get("output_tokens", 0)}


async def responses_request(model: str, messages: list, tools: list | None, on_delta=None) -> dict:
    """One Responses call on the user's ChatGPT plan, returned in the
    chat-completions shape {choices:[{message}], usage} the orchestrator uses.
    Only a stream that reaches response.completed counts as a reply."""
    rec = await valid_record()
    instructions, items = _to_responses(messages)
    # store/stream are required; temperature, max_output_tokens, metadata, user
    # and the like are rejected on this route, so they are never sent.
    body = {"model": model, "instructions": instructions, "input": items,
            "store": False, "stream": True}
    rtools = _responses_tools(tools)
    if rtools:
        body["tools"] = rtools
    headers = {"Authorization": f"Bearer {rec['access_token']}", "Content-Type": "application/json"}

    content, calls, usage, completed = "", {}, None, False
    try:
        async with _client(timeout=300) as c:
            async with c.stream("POST", f"{API}/responses", json=body, headers=headers) as r:
                rid = r.headers.get("x-request-id", "")
                if r.status_code >= 400:
                    raise _api_error(r.status_code, (await r.aread()).decode(errors="replace"), rid)
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if not raw or raw == "[DONE]":
                        continue
                    try:
                        ev = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    et = ev.get("type", "")
                    if et == "response.output_text.delta":
                        piece = ev.get("delta", "")
                        content += piece
                        if on_delta and piece:
                            await on_delta(piece)
                    elif et in ("response.output_item.added", "response.output_item.done"):
                        it = ev.get("item", {})
                        if it.get("type") == "function_call":
                            tc = calls.setdefault(it.get("id") or it.get("call_id"), {
                                "id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                            tc["id"] = it.get("call_id") or tc["id"]
                            tc["function"]["name"] = it.get("name") or tc["function"]["name"]
                            if et == "response.output_item.done" and "arguments" in it:
                                tc["function"]["arguments"] = it["arguments"]
                    elif et == "response.function_call_arguments.delta":
                        tc = calls.get(ev.get("item_id"))
                        if tc:
                            tc["function"]["arguments"] += ev.get("delta", "")
                    elif et == "response.completed":
                        completed = True
                        usage = _usage(ev.get("response"))
                    elif et == "response.failed":
                        err = (ev.get("response") or {}).get("error") or {}
                        raise _api_error(0, "", rid, err.get("code") or "unknown_error",
                                         err.get("param") or "", err.get("message") or "")
                    elif et == "response.incomplete":
                        why = ((ev.get("response") or {}).get("incomplete_details") or {}).get("reason")
                        raise ChatGPTError(f"ChatGPT stopped the reply before it finished ({why or 'incomplete'}).")
                    elif et == "error":
                        raise _api_error(0, "", rid, ev.get("code") or "", ev.get("param") or "",
                                         ev.get("message") or "")
    except httpx.HTTPError:
        completed = False
    if not completed:
        raise ChatGPTError("The reply from ChatGPT was cut off before it finished. Try again.")
    msg = {"role": "assistant", "content": content or None}
    if calls:
        msg["tool_calls"] = list(calls.values())
    return {"choices": [{"message": msg}], "usage": usage}
