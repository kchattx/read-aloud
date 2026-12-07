# Read Along

Read Along is a private, single-owner library for uploaded documents. Preview a UTF-8 TXT, Markdown, or DOCX document before saving it as a Reading. You can download the original for Readings saved from an upload.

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
takes `spoken_text` (the visible text without Markdown syntax, or literal text
for TXT and legacy Readings) and returns nonempty bytes containing the entire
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
- `NARRATION_ALIGNER(wav_bytes, spoken_text) -> sequence[(start, end)]` is for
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
narration becomes **Interrupted** only if no live worker holds its attempt lock. The original text
remains available, and only the owner can start a fresh attempt with
**Try again**. Provider failures and completed narration cannot be retried.

### Resume position

Playing or seeking transfers control of the Resume position to that player.
Within a player, observation order prevents delayed writes from undoing newer
actions. Across players, the server applies claims in database acceptance order,
so device clock skew cannot block takeover. If claims from different devices
cross in flight, the last accepted claim wins even if its action happened first.

## Upgrading from pasted text

Existing Readings keep their text, audio, verification, and Resume position. Startup removes legacy source links. Readings without a retained original file have no original download. The old `POST /api/readings` endpoint and `READ_ALONG_AGENT_TOKEN` setting are retired.

## Verify

```sh
uv run --locked playwright install chromium
uv run --locked python -m pytest -q
```

The browser tests use a mobile Chromium profile and a real temporary SQLite file.
The upload boundary test streams generated 1 GB multipart requests and needs
about 3 GB of free temporary storage at peak.
