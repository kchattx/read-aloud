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

## Narration

Configure `create_app({"NARRATION_SYNTHESIZER": synthesize})` with a callable that
takes a Reading's original text and returns browser-playable WAV bytes or raises
on failure. The browser tests use a deterministic synthetic WAV. The default app
has no synthesis provider configured; any previously saved audio remains playable.

Use **Request narration** on a saved Reading, then **Check narration status** if
it is pending. Each Reading gets one attempt; retry and regeneration are not
supported. Synthesis runs in-process, so keep the app running until it finishes.
Stopping the process mid-attempt can leave that Reading pending.

## Verify

```sh
uv run --locked playwright install chromium
uv run --locked python -m pytest -q
```

The browser tests use a mobile Chromium profile and a real temporary SQLite file.
