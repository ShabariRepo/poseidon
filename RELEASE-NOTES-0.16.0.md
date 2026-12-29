# Poseidon 0.16.0

**Security**
- Team mode (`--host 0.0.0.0`) needs a member token on every request, including requests from the host machine. Update if you run Poseidon for a team.
- "Always allow" covers one command shape only. It no longer approves commands chained after it (`;`, `&&`, `|`, `$(...)` and so on).

**Models**
- New defaults: `gpt-6-luna` for OpenAI and `openai/gpt-oss-120b` for Groq. The old Groq default is gone, and `gpt-4o-mini` shuts down on January 14, 2027. If you already use OpenAI or Groq, click that card in Settings once to switch.
- Current prices in the cost meter, Claude 5 included.

**Setup**
- ChatGPT sign-in is paused while it moves to OpenAI's sign-in for open-source apps. Use an API key, Bonito Gateway or local Ollama for now.
- Choosing Local checks that Ollama is running and has the model before it says Connected.
- The Windows installer works in the PowerShell that comes with Windows (5.1).
- Release builds for Mac (Apple silicon and Intel), Windows and Linux are attached to the GitHub release. They are unsigned, so your system will warn before opening them.
- Double-click installers (a Mac .dmg and a Windows Setup) are built for testing but not published yet. They come with a signed release.
