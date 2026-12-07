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

## Verify

```sh
uv run --locked playwright install chromium
uv run --locked python -m pytest -q
```

The browser tests use a mobile Chromium profile and a real temporary SQLite file.
