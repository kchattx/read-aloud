# Read Along

Read Along is a private, single-owner library for pasted text. Use the library to save and reopen a Reading, optionally with a link back to its source.

## Run locally

With [uv](https://docs.astral.sh/uv/) installed, run these commands from the repository root:

```sh
uv sync --locked
export READ_ALONG_SECRET_KEY="$(uv run python -c 'import secrets; print(secrets.token_hex(32))')"
export READ_ALONG_OWNER_PASSWORD_HASH="$(uv run python -c 'from getpass import getpass; from werkzeug.security import generate_password_hash; print(generate_password_hash(getpass("Owner password: ")))')"
READ_ALONG_SESSION_COOKIE_SECURE=false uv run flask --app read_along run
```

Open <http://127.0.0.1:5000> and sign in with the password you entered. The app stores Readings in `instance/library.sqlite3` by default; set `READ_ALONG_DATABASE` to use a different file. The cookie override is for local HTTP only. For hosted use, keep the default secure cookies, serve over HTTPS, and persist the signing key and database across restarts.

## Submit from the homelab agent

Set `READ_ALONG_AGENT_TOKEN` in the deployment's secret configuration and give the same token to the homelab agent. Generate a dedicated token with `uv run python -c 'import secrets; print("agent_" + secrets.token_urlsafe(32))'`. Send it only over HTTPS outside local development. To rotate or revoke it, replace or remove the setting and restart all app processes. When unset or empty, agent submissions are disabled.

Send `POST /api/readings` with `Authorization: Bearer <token>`, `Content-Type: application/json`, and a body such as:

```json
{"original_text": "The text to save.", "source_url": "https://example.org/source"}
```

`original_text` must be a nonblank string and is saved verbatim. `source_url` may be omitted or `null`; otherwise it must be an absolute HTTP(S) URL with a hostname. Surrounding whitespace on the URL is stripped, and the server never fetches it. Extra fields are rejected. Numerical text limits are deferred to provider findings.

Success returns `201` with `{"status":"saved"}`. It creates a Reading without starting narration, and returns no Reading ID or library link. Missing or invalid credentials return `401`; invalid submissions return `400`. Both errors have a JSON `error` message and create no Reading. Each successful POST creates a separate Reading, even for identical input. A retry after an ambiguous timeout can create a duplicate, so avoid automatic retries in that case.

The bearer token grants submission only. Library access and future owner-only actions require the owner session.

## Verify

```sh
uv run --locked playwright install chromium
uv run --locked python -m pytest -q
```

The browser tests use a mobile Chromium profile and a real temporary SQLite file.
