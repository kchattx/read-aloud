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
takes a Reading's original text and returns nonempty bytes containing the entire
browser-playable WAV (use PCM for timing verification), or raises on failure.
Return the WAV container, including its headers, rather than raw PCM, a file path,
or encoded text. With `SPEECHIFY_API_KEY` set in the environment, the default app uses
Speechify Simba 3.5 and streams word timings with the audio. See the
[streaming evaluation](docs/research/speechify-streaming.md) for data handling
and validation instructions. Previously saved audio remains playable without a key.

### Verified read-along

Configure two optional `create_app` callables:

- `NARRATION_TRANSCRIBER(wav_bytes) -> str` independently transcribes the exact
  published WAV. It receives no Reading text, prompt or phrase hints.
- `NARRATION_ALIGNER(wav_bytes, original_text) -> sequence[(start, end)]` is for
  WAV-only synthesizers. Speechify uses its streamed word timings instead.
  Return one interval in seconds
  per display word, in source order. For an expansion such as `$12`, return
  one interval covering the whole spoken phrase. Missing, overlapping or
  out-of-bounds intervals disable synchronization.

No live transcription provider is bundled. Without both checks, basic
playback remains available. The app and offline evaluator ignore case and ordinary
punctuation when comparing wording. They expand `Dr.`, `Mr.`, `Mrs.`, and `Ms.`
to “Doctor,” “Mister,” “Missus,” and “Miz,” including beside quotes or commas.
Whole US dollar amounts up through billions expand in US English (`$1` → “one
dollar,” `$12` → “twelve dollars,” `$20` → “twenty dollars”). Signed currency
amounts retain their signs and are not expanded. Decimal amounts, other
currencies, and other number or date forms are outside the expansion rules.
The comparison leaves the original Reading unchanged. Sentence boundaries use basic
punctuation and paragraph breaks. Timing validation checks structure and WAV
duration; acoustic accuracy requires independent assessment.

For #7, follow the current sentence during playback by default. Touch scrolling,
the mouse wheel and keyboard scrolling suspend following while word highlighting
continues. “Follow current sentence” jumps back and re-enables following. A
sentence tap seeks to its first timed word, re-enables following, and starts
playback if paused.
These are v1 defaults pending hands-on owner feedback on a phone.

Use **Request narration** on a saved Reading, then **Check narration status** if
it is pending. Synthesis runs in-process. Instances sharing a database must use
the same database path and a filesystem that supports `flock`; keep the attempt
lock files alongside the database while the app runs. On startup, pending
narration becomes **Interrupted** only if no live worker holds its attempt lock. The original text and
source link remain available, and only the owner can start a fresh attempt with
**Try again**. Provider failures and completed narration cannot be retried.

### Resume position

Playing or seeking transfers control of the Resume position to that player.
Within a player, observation order prevents delayed writes from undoing newer
actions. Across players, the server applies claims in database acceptance order,
so device clock skew cannot block takeover. If claims from different devices
cross in flight, the last accepted claim wins even if its action happened first.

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
