"""ChatGPT plan sign-in on OpenAI's open-source route. No network: every call
goes to an httpx.MockTransport, and the ID tokens are signed with a throwaway
RSA key made at test time."""
import asyncio
import base64
import hashlib
import json
import random
import time
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from poseidon import codex

ISSUED = "oaiapp_test123"


# ---------- a throwaway RS256 signer ----------
def _probable_prime(bits, rng):
    while True:
        n = rng.getrandbits(bits) | (1 << (bits - 1)) | 1
        if all(n % p for p in (3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37)) and _miller_rabin(n, rng):
            return n


def _miller_rabin(n, rng, rounds=24):
    d, r = n - 1, 0
    while d % 2 == 0:
        d //= 2
        r += 1
    for _ in range(rounds):
        x = pow(rng.randrange(2, n - 1), d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


@pytest.fixture(scope="module")
def rsa_key():
    rng = random.Random(4747)
    e = 65537
    while True:
        p, q = _probable_prime(1024, rng), _probable_prime(1024, rng)
        n, phi = p * q, (p - 1) * (q - 1)
        if p != q and n.bit_length() == 2048 and phi % e:
            return n, e, pow(e, -1, phi)


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def sign(key, claims, kid="k1", alg="RS256"):
    n, _, d = key
    h = b64(json.dumps({"alg": alg, "kid": kid, "typ": "JWT"}).encode())
    p = b64(json.dumps(claims).encode())
    k = (n.bit_length() + 7) // 8
    t = codex._SHA256_DIGEST_INFO + hashlib.sha256(f"{h}.{p}".encode()).digest()
    em = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    return f"{h}.{p}.{b64(pow(int.from_bytes(em, 'big'), d, n).to_bytes(k, 'big'))}"


def jwks(key, kid="k1"):
    n, e, _ = key
    return {"keys": [{"kty": "RSA", "alg": "RS256", "use": "sig", "kid": kid,
                      "n": b64(n.to_bytes(256, "big")), "e": b64(e.to_bytes(3, "big"))}]}


# ---------- fixtures ----------
@pytest.fixture()
def env(tmp_path, monkeypatch, rsa_key):
    monkeypatch.setattr(codex, "AUTH_PATH", tmp_path / "chatgpt_auth.json")
    monkeypatch.setattr(codex, "HOST_ID_PATH", tmp_path / "chatgpt_host_id")
    monkeypatch.setattr(codex, "LEGACY_AUTH_PATH", tmp_path / "codex_auth.json")
    codex._jwks_cache.update(keys={}, at=0.0)
    codex._pending.clear()
    codex._pending["status"] = "idle"
    calls = []
    routes = {}

    def handler(req: httpx.Request):
        calls.append(req)
        fn = routes.get((req.method, str(req.url).split("?")[0]))
        if fn is None:
            return httpx.Response(404, json={"error": "no route in test"})
        return fn(req)

    routes[("GET", codex.JWKS_URL)] = lambda req: httpx.Response(200, json=jwks(rsa_key))
    monkeypatch.setattr(codex, "_transport", httpx.MockTransport(handler))

    class Env:
        pass
    e = Env()
    e.calls, e.routes, e.key, e.tmp = calls, routes, rsa_key, tmp_path
    return e


def run(coro):
    return asyncio.run(coro)


def claims(**over):
    c = {"iss": codex.ISSUER, "aud": ISSUED, "sub": "user-abc", "email": "pat@example.com",
         "exp": time.time() + 3600, "iat": time.time(), "nonce": "NONCE"}
    c.update(over)
    return c


def token_response(env, scope=codex.SCOPES, **claim_over):
    return {"access_token": "AT1", "refresh_token": "RT1", "token_type": "Bearer",
            "expires_in": 3600, "scope": scope, "id_token": sign(env.key, claims(**claim_over))}


def start(env):
    """begin_signin without a real listener: the pending attempt is what matters."""
    async def go():
        async def fake_listen():
            class S:
                def close(self): pass
                async def wait_closed(self): pass
            return S(), 1455
        codex._listen = fake_listen
        return await codex.begin_signin()
    real = codex._listen
    try:
        out = run(go())
    finally:
        codex._listen = real
    codex._pending["nonce"] = "NONCE"  # so claims() matches
    return out


def callback(env, tok, **q):
    env.routes[("POST", codex.TOKEN_URL)] = lambda req: httpx.Response(200, json=tok)
    query = {"state": codex._pending["state"], "code": "CODE", "client_id": ISSUED,
             "iss": codex.ISSUER}
    query.update(q)
    return run(codex.handle_callback({k: v for k, v in query.items() if v is not None}))


# ---------- authorize request ----------
def test_first_signin_registers_dynamically(env):
    q = parse_qs(urlparse(start(env)["auth_url"]).query)
    one = {k: v[0] for k, v in q.items()}
    assert one["client_id"] == "dynamic_agent_client"
    assert one["agent_name_hint"] == "Poseidon"
    assert one["ext_agent_host_id"].startswith("urn:uuid:")
    assert one["redirect_uri"] == "http://127.0.0.1:1455/auth/callback"
    assert one["resource"] == "https://api.openai.com/v1"
    assert set(one["scope"].split()) == {"openid", "profile", "email", "offline_access",
                                         "resource.invoke", "chatgpt.tokens.use.direct"}
    assert one["code_challenge_method"] == "S256" and one["state"] and one["nonce"]
    assert "id_token_hint" not in one


def test_host_id_is_stable(env):
    assert codex.host_id() == codex.host_id()
    assert (env.tmp / "chatgpt_host_id").stat().st_mode & 0o777 == 0o600


def test_returning_signin_uses_issued_client(env):
    codex._save_record({"client_id": ISSUED, "subject": "user-abc", "email": "pat@example.com",
                        "id_token": "OLD.ID.TOKEN"})
    one = {k: v[0] for k, v in parse_qs(urlparse(start(env)["auth_url"]).query).items()}
    assert one["client_id"] == ISSUED
    assert "agent_name_hint" not in one
    assert one["id_token_hint"] == "OLD.ID.TOKEN" and one["login_hint"] == "pat@example.com"


# ---------- callback ----------
def test_good_callback_saves_account(env):
    start(env)
    status, _ = callback(env, token_response(env))
    assert status == 200 and codex.signin_status()["status"] == "authorized"
    rec = codex.load_record()
    assert rec["client_id"] == ISSUED and rec["subject"] == "user-abc"
    assert rec["refresh_token"] == "RT1" and codex.is_linked()
    assert (env.tmp / "chatgpt_auth.json").stat().st_mode & 0o777 == 0o600
    form = parse_qs(env.calls[0].content.decode())
    assert env.calls[0].headers["content-type"].startswith("application/x-www-form-urlencoded")
    assert form["client_id"] == [ISSUED] and form["resource"] == [codex.RESOURCE]
    assert form["redirect_uri"] == ["http://127.0.0.1:1455/auth/callback"]
    assert form["code_verifier"][0] == codex._pending["verifier"]


def test_state_mismatch_is_refused_and_attempt_survives(env):
    start(env)
    status, _ = callback(env, token_response(env), state="someone-else")
    assert status == 400 and codex._pending["status"] == "waiting"
    assert not env.calls  # no code exchange


@pytest.mark.parametrize("over,why", [
    ({"nonce": "OTHER"}, "nonce"),
    ({"iss": "https://evil.example"}, "issuer"),
    ({"aud": "oaiapp_someone_else"}, "different app"),
    ({"exp": time.time() - 3600}, "expired"),
])
def test_bad_id_token_is_refused(env, over, why):
    start(env)
    status, msg = callback(env, token_response(env, **over))
    assert status == 400 and not codex.is_linked()
    assert codex.signin_status()["status"] == "error"


def test_forged_signature_is_refused(env):
    start(env)
    tok = token_response(env)
    h, p, s = tok["id_token"].split(".")
    tok["id_token"] = f"{h}.{b64(json.dumps(claims(sub='attacker')).encode())}.{s}"
    status, msg = callback(env, tok)
    assert status == 400 and "signature" in msg and not codex.load_record()


def test_missing_plan_scope_keeps_signin_but_not_plan(env):
    start(env)
    status, _ = callback(env, token_response(env, scope="openid profile email offline_access"))
    assert status == 200 and codex.signin_status()["status"] == "no_plan"
    assert codex.load_record()["subject"] == "user-abc" and not codex.is_linked()
    with pytest.raises(codex.SignInRequired):
        run(codex.valid_record())


def test_new_registration_without_issued_client_is_incomplete(env):
    start(env)
    status, msg = callback(env, token_response(env), client_id=None)
    assert status == 400 and "Registration" in msg


def test_reauth_rejects_a_different_client_or_account(env):
    codex._save_record({"client_id": ISSUED, "subject": "user-abc"})
    start(env)
    assert callback(env, token_response(env), client_id="oaiapp_other")[0] == 400
    codex._save_record({"client_id": ISSUED, "subject": "user-abc"})
    start(env)
    assert callback(env, token_response(env, sub="user-xyz"), client_id=None)[0] == 400


def test_access_denied_stops_without_exchange(env):
    start(env)
    status, msg = callback(env, token_response(env), code=None, error="access_denied")
    assert status == 400 and "not allowed" in msg and not env.calls


# ---------- refresh ----------
def linked(env, **over):
    rec = {"client_id": ISSUED, "subject": "user-abc", "access_token": "AT1",
           "refresh_token": "RT1", "scopes": sorted(codex.SCOPES.split()),
           "expires_at": time.time() + 3600}
    rec.update(over)
    codex._save_record(rec)


def test_refresh_near_expiry_rotates_tokens(env):
    linked(env, expires_at=time.time() + 30)
    env.routes[("POST", codex.TOKEN_URL)] = lambda req: httpx.Response(
        200, json={"access_token": "AT2", "refresh_token": "RT2", "expires_in": 3600})
    rec = run(codex.valid_record())
    assert rec["access_token"] == "AT2" and codex.load_record()["refresh_token"] == "RT2"
    form = parse_qs(env.calls[0].content.decode())
    assert form["grant_type"] == ["refresh_token"] and form["client_id"] == [ISSUED]
    assert form["refresh_token"] == ["RT1"] and form["resource"] == [codex.RESOURCE]
    assert "scope" not in form


def test_dead_refresh_token_asks_to_sign_in_again(env):
    linked(env, expires_at=time.time() - 10)
    env.routes[("POST", codex.TOKEN_URL)] = lambda req: httpx.Response(
        400, json={"error": "refresh_token_reused"})
    with pytest.raises(codex.SignInRequired):
        run(codex.valid_record())
    rec = codex.load_record()
    assert not rec.get("refresh_token") and rec["client_id"] == ISSUED  # mapping kept


def test_network_failure_keeps_credentials(env):
    linked(env, expires_at=time.time() - 10)

    def boom(req):
        raise httpx.ConnectError("down", request=req)
    env.routes[("POST", codex.TOKEN_URL)] = boom
    with pytest.raises(codex.ChatGPTError) as e:
        run(codex.valid_record())
    assert not isinstance(e.value, codex.SignInRequired)
    assert codex.load_record()["refresh_token"] == "RT1"


def test_old_codex_signin_asks_to_sign_in_again(env):
    (env.tmp / "codex_auth.json").write_text('{"access_token": "x"}')
    assert codex.status()["old_signin"] is True
    with pytest.raises(codex.SignInRequired, match="Sign in again"):
        run(codex.valid_record())


# ---------- models ----------
def test_model_list_keeps_listed_models_in_order(env):
    linked(env)
    env.routes[("GET", f"{codex.API}/models")] = lambda req: httpx.Response(200, json={"models": [
        {"slug": "gpt-6.2-sol", "display_name": "GPT-6.2 Sol", "visibility": "list"},
        {"slug": "internal-x", "display_name": "X", "visibility": "hide"},
        {"slug": "gpt-6-luna", "display_name": "GPT-6 Luna", "visibility": "list"},
    ]})
    models = run(codex.list_models())
    assert [m["slug"] for m in models] == ["gpt-6.2-sol", "gpt-6-luna"]
    assert env.calls[-1].headers["authorization"] == "Bearer AT1"


# ---------- inference ----------
def sse(*events):
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events).encode()


def responses(env, status=200, body=b"", events=()):
    seen = {}

    def h(req):
        seen["body"] = json.loads(req.content)
        if status != 200:
            return httpx.Response(status, content=body, headers={"x-request-id": "req_1"})
        return httpx.Response(200, content=sse(*events), headers={"content-type": "text/event-stream"})
    env.routes[("POST", f"{codex.API}/responses")] = h
    return seen


MSGS = [{"role": "system", "content": "be brief"}, {"role": "user", "content": "hi"}]


def test_completed_stream_is_a_reply(env):
    linked(env)
    seen = responses(env, events=[
        {"type": "response.output_text.delta", "delta": "Hel"},
        {"type": "response.output_text.delta", "delta": "lo"},
        {"type": "response.completed", "response": {"usage": {"input_tokens": 5, "output_tokens": 2}}}])
    out = run(codex.responses_request("gpt-6.2-sol", MSGS, None))
    assert out["choices"][0]["message"]["content"] == "Hello"
    assert out["usage"] == {"prompt_tokens": 5, "completion_tokens": 2}
    b = seen["body"]
    assert b["store"] is False and b["stream"] is True and b["instructions"] == "be brief"
    assert all(i.get("role") != "system" for i in b["input"])
    assert not {"temperature", "max_output_tokens", "metadata", "user", "top_p"} & set(b)


def test_cut_off_stream_is_an_error(env):
    linked(env)
    responses(env, events=[{"type": "response.output_text.delta", "delta": "Hel"}])
    with pytest.raises(codex.ChatGPTError, match="cut off"):
        run(codex.responses_request("gpt-6.2-sol", MSGS, None))


def test_usage_limit_mid_stream(env):
    linked(env)
    responses(env, events=[
        {"type": "response.output_text.delta", "delta": "Hel"},
        {"type": "response.failed", "response": {"error": {
            "code": "subscription_sharing_usage_limit_exceeded", "message": "limit"}}}])
    with pytest.raises(codex.ChatGPTError, match="usage limit") as e:
        run(codex.responses_request("gpt-6.2-sol", MSGS, None))
    assert "Settings > Usage" in str(e.value)


def test_usage_limit_before_stream(env):
    linked(env)
    responses(env, status=429, body=json.dumps({"error": {
        "code": "subscription_sharing_usage_limit_exceeded", "message": "limit"}}).encode())
    with pytest.raises(codex.ChatGPTError, match="usage limit") as e:
        run(codex.responses_request("gpt-6.2-sol", MSGS, None))
    assert "req_1" in str(e.value)


def test_admission_detail_body(env):
    linked(env)
    responses(env, status=403, body=b'{"detail": "region not permitted"}')
    with pytest.raises(codex.ChatGPTError, match="region not permitted"):
        run(codex.responses_request("gpt-6.2-sol", MSGS, None))


def test_tools_go_in_a_namespace_and_calls_come_back(env):
    linked(env)
    tools = [{"type": "function", "function": {"name": "read_file", "description": "d",
                                               "parameters": {"type": "object"}}}]
    seen = responses(env, events=[
        {"type": "response.output_item.added", "item": {"type": "function_call", "id": "fc_1",
                                                        "call_id": "call_1", "name": "read_file",
                                                        "namespace": "poseidon"}},
        {"type": "response.function_call_arguments.delta", "item_id": "fc_1", "delta": '{"pa'},
        {"type": "response.function_call_arguments.delta", "item_id": "fc_1", "delta": 'th":"a"}'},
        {"type": "response.completed", "response": {}}])
    out = run(codex.responses_request("gpt-6.2-sol", MSGS, tools))
    assert seen["body"]["tools"][0]["type"] == "namespace"
    assert seen["body"]["tools"][0]["tools"][0]["name"] == "read_file"
    tc = out["choices"][0]["message"]["tool_calls"][0]
    assert tc["id"] == "call_1" and tc["function"]["arguments"] == '{"path":"a"}'
    _, items = codex._to_responses([{"role": "assistant", "content": None, "tool_calls": [tc]}])
    assert items[0]["namespace"] == "poseidon"


# ---------- sign out ----------
def test_logout_revokes_and_keeps_mapping(env):
    linked(env)
    env.routes[("POST", codex.REVOKE_URL)] = lambda req: httpx.Response(200)
    assert run(codex.logout())["revoked"] is True
    form = parse_qs(env.calls[0].content.decode())
    assert form["token"] == ["RT1"] and form["token_type_hint"] == ["refresh_token"]
    rec = codex.load_record()
    assert not rec.get("access_token") and rec["client_id"] == ISSUED
