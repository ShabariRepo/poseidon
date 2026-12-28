"""Check a model connection before the UI calls it "Connected".

Ollama only for now. The shape (one GET of the OpenAI-compatible /models list,
a short timeout, a reason the UI can act on) is meant to cover the keyed
providers later too.
"""
import httpx

TIMEOUT_SECS = 3.0


def _has_model(ids: list[str], model: str) -> bool:
    # Ollama names an untagged pull "<name>:latest".
    return model in ids or (":" not in model and f"{model}:latest" in ids)


async def check_ollama(base_url: str, model: str, transport: httpx.AsyncBaseTransport | None = None) -> dict:
    url = base_url.rstrip("/") + "/models"
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SECS, transport=transport) as client:
            r = await client.get(url)
        r.raise_for_status()
        ids = [m.get("id", "") for m in r.json().get("data", [])]
    except (httpx.HTTPError, ValueError, AttributeError):
        return {"ok": False, "reason": "not_running",
                "message": "Ollama isn't running. Open the Ollama app (or install it from ollama.com), then choose Local again."}
    if not _has_model(ids, model):
        return {"ok": False, "reason": "model_missing", "models": ids,
                "message": f"Ollama is running, but the model {model} isn't downloaded. "
                           f"Run: ollama pull {model}   then choose Local again."}
    return {"ok": True, "reason": "ok"}
