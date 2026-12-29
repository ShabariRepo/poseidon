# ChatGPT plan sign-in

Poseidon's "ChatGPT plan" connection follows OpenAI's route for open-source
and local apps:
https://developers.openai.com/siwc/token-sharing-open-source (a preview).
Code: `poseidon/codex.py`. Tests: `tests/test_codex_siwc.py`.

Until 0.16 this file described a sign-in that borrowed the Codex CLI's client
id and called `chatgpt.com/backend-api`. OpenAI says other apps must not do
that, and `gpt-5.5` was retired for it, so that code is gone.

## Status

- Built and unit-tested with mocked OpenAI responses. Not yet tried with a
  real ChatGPT account.
- The card is hidden unless Poseidon starts with `POSEIDON_CHATGPT=1`.
  Unhide it (index.html `hidden` plus `chatgpt_preview` in `/api/state`) once
  a real sign-in and one reply have worked.

## How it works

1. **Host id.** `~/.poseidon/chatgpt_host_id` holds a `urn:uuid:` made once
   per machine and sent as `ext_agent_host_id`. It is not a secret and is kept
   apart from the credentials, so copying credentials to a VM never copies it.
2. **Authorize.** The browser opens
   `https://auth.openai.com/api/accounts/authorize` with
   `client_id=dynamic_agent_client` and `agent_name_hint=Poseidon` on the first
   sign-in, or the saved issued client id plus `id_token_hint`/`login_hint`
   after that. Scopes `openid profile email offline_access resource.invoke
   chatgpt.tokens.use.direct`, `resource=https://api.openai.com/v1`, PKCE S256,
   fresh state and nonce each time. Callback
   `http://127.0.0.1:<port>/auth/callback` (1455 if free, any port otherwise).
3. **Callback.** State checked first (a stray request does not end the
   attempt), `iss` if present, `access_denied`, the issued client id (required
   on registration, must match on reauthorization).
4. **Code exchange.** Form POST to `/api/accounts/oauth/token` with the issued
   client id, verifier, the same redirect URI and resource.
5. **ID token.** RS256 signature against OpenAI's JWKS (checked in pure
   Python, no new dependency; OpenAI's discovery document lists RS256 only),
   issuer, audience = issued client id, expiry, nonce, `sub`. A reauthorization
   must come back as the saved account.
6. **Plan permission.** Without `chatgpt.tokens.use.direct` in the granted
   scopes the sign-in is kept but the plan is off, and Poseidon says to allow
   it or use an API key.
7. **Storage.** `~/.poseidon/chatgpt_auth.json`, written atomically, 0600:
   email, subject, issued client id, host id, tokens, scopes, expiry.
8. **Refresh.** Form POST `grant_type=refresh_token` with the issued client id
   and resource, no scope, one at a time. A dead refresh token clears the
   tokens (the client id and account stay for the next sign-in); a network
   error keeps everything.
9. **Models.** `GET https://api.openai.com/v1/models` with the user's token,
   `models[]` with `visibility: "list"`, in server order. Settings shows them
   after sign-in; nothing is hard-coded.
10. **Replies.** `POST https://api.openai.com/v1/responses`, `store: false`,
    `stream: true`, system text as `instructions`, tools inside one
    `namespace` (this route takes function tools only that way), none of the
    fields the route rejects (`temperature`, `max_output_tokens`, `user`,
    ...). Only `response.completed` counts as a reply; a stream that stops
    early, `response.incomplete`, `response.failed` and `error` are errors.
    The `subscription_sharing_*` codes have their own messages; the usage
    limit points to ChatGPT Settings > Usage.
11. **Sign out.** Revokes the refresh token at
    `/api/accounts/oauth/revoke` (retried), then clears tokens. If OpenAI does
    not confirm, Settings says so and points to ChatGPT Settings.

Old sign-ins (`~/.poseidon/codex_auth.json`) are not migrated: those tokens
belong to the Codex client. Poseidon asks the user to sign in again and
deletes the old file on the next sign-in or sign-out. "Import Codex CLI" and
the device-code option are gone; OpenAI's self-hosted guide says to sign in
locally and copy the credential file instead.

## Proving it with a real account

1. `POSEIDON_CHATGPT=1 poseidon ~/some-folder`
2. Settings > ChatGPT plan (preview) > Continue with ChatGPT. Approve the app
   in the browser tab.
3. Back in Settings, pick a model from the list and click Use it.
4. Send one message and check a reply arrives and the cost meter shows $0.
5. Optional: Sign out, then sign in again (should skip consent and keep the
   same app registration).
