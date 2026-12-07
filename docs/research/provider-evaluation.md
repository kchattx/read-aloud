# Gemini narration pilot (#4)

**Status:** Offline scorer and runbook verified. One short live Gemini pilot produced audio. Human listening, independently annotated timings, and the length and control matrix are pending. There is no validated timing threshold or supported Reading length yet.

## First live pilot

On December 6, 2026, `gemini-2.5-flash-preview-tts` with the Kore voice generated 51.302 seconds of audio from the 150-word synthetic `voice` Reading in two requests (518 and 259 passage bytes). The assembled PCM matched the concatenated chunks; the join is at 34.731 seconds.

Independent Whisper Base transcription flagged three edits in the assembled audio, including the expected name `Élodie` and the homophones `fairy`/`ferry`. These flags need listening adjudication. Whisper and PocketSphinx forced alignment yielded comparable onsets for 147 of 150 words: absolute differences were 50 ms median and 180 ms p95. This comparison measures agreement between tools. Timing accuracy against a human reference and audible continuity at the join are still unmeasured.

Local audio, manifests, and reproducibility scripts were retained in `/tmp/opencode/read-along-voice-pilot`.

## Additional live samples

- **Spoken expansions:** The request took 2.833 seconds and produced 4.131 seconds of audio. Whisper flagged one edit in nine normalized words (`Vela` → `Vella`). The transcript printed `Dr.` and `$12`; listening is needed to confirm the spoken forms.
- **Medium Reading:** The run timed out before completing all four chunks. The two saved requests took 152.786 and 28.601 seconds and produced 147.942 seconds of audio. No assembled WAV was produced. Whisper flagged 11 edits in 450 words, including a possible omitted sentence around 25–28 seconds in the first chunk. Listening is needed to adjudicate the flag.

Local reproduction notes are in `/tmp/opencode/read-along-voice-pilot/expansions-and-medium.md`. Live seeded discrepancies and repeatability remain untested.

## Gemini 3.8 Flash: passage-only comparison

Both runs used `gemini-3.8-flash-tts` via the Gemini Developer API `generateContent`, the Kore voice, and the same 900-word synthetic Medium Reading split into four chunks with a 1,200-byte passage budget. Medium repeats the same scenes six times, which limits generalization. The passage-only run used an empty direction, leaving only leading newlines before each chunk. Local Whisper Base decoded both completed recordings without a source prompt; the same scorer compared each transcript with the original Reading.

| Input | Audio duration | Omissions | Insertions | Substitutions | Raw transcript word error rate | Instruction openings |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Inline direction and passage | 341.76 s | 1 | 66 | 22 | 9.89% | 4 |
| Passage only | 420.41 s | 0 | 370 | 15 | 42.78% | 0 |

Passage-only input eliminated detected instruction openings, but total flagged edits rose from 89 to 385. The passage-only transcript has 18 exact occurrences of “The bell rang once” against 12 in the source and 12 in the inline transcript. In a targeted listening review of passage-only chunk 1, the owner heard the two expected bell sentences and confirmed unexpected restarts around 95.6 and 143.1 seconds. The independent chunk decode found eight bell sentences against two in the source, accounting for the six extra occurrences in the assembled transcript. In inline-directions chunk 1, the owner confirmed that the opening instruction was spoken and noticed no other discrepancy. Both runs fail the wording check on confirmed audio differences; neither establishes a supported length for Verified read-along.

Local manifests, WAVs, transcripts, and edit details were retained under `/tmp/opencode/gemini38.3hgwTI/` in `gemini-3.8-flash-tts-medium` and `flash-passage-only-medium`.

## Reproduce the offline controls

From the repository root, with Python 3.9+:

```sh
uv run --locked python -m pytest -q tests/test_provider_evaluation.py
python3 -B -m evaluation.run controls
python3 -B -m evaluation.run score evaluation/timing-example.json
```

The reference is retained independently of injected edits. The fixture transcript scores 0 edits for the approved spoken forms, one omission, one insertion, four insertions for the repeated sentence, one substitution, and four omissions for truncation. Repetition is an insertion subtype identified by inspection, not a separate edit-distance operation. The evaluator uses the [same wording rules as the app](../../README.md), which do not map timings to display spans. Repeated-word diffs can have multiple equally good placements.

The timing example is fabricated: it demonstrates absolute median and nearest-rank p95 timing error, signed onset drift, and missing anchors. Its ASR fixture has two matched anchors out of three, with p95 onset error of 50 ms. This is a check of arithmetic, not a timing measurement.

## Live protocol (opt-in)

1. Use a Gemini Developer API project with access to a speech model on **`generateContent`**, approved quota/billing for the run, and `GEMINI_API_KEY` injected into the environment. Check the chosen model ID/route against its current official model card; the dated [research snapshot](narration-alignment.md) lists 3.8 Flash and Flash-Lite as candidates, not confirmed working on this route. The runner uses a single prompt containing instructions and passage; its susceptibility to instruction leakage is part of the evaluation. If a model is unavailable on this route, record that result and do not substitute a different surface under the same run label.
2. With one stock voice (`Kore` by default) and fixed direction, run `expansions`, `voice`, `medium`, and `long` at 600 and 1,200 UTF-8 passage bytes per request. Repeat each recipe twice per model in distinct output directories; review the short pilot before paying for the full matrix. `medium` and `long` repeat synthetic scenes 6 and 24 times respectively. Record repetition as a limitation and add distinct longer prose before making a launch commitment. Example (set `MODEL` to the verified model ID):

   ```sh
   python3 -B -m evaluation.run live --model "$MODEL" --tier paid \
     --voice Kore --reading voice --bytes 600 --out evaluation-results/voice-600-r1
   ```

   Manifests record source slices (Python character offsets), exact sample offsets, decoded durations, request latency, reported model version/usage, and audio identity. The runner stops on failure and does not retry; retry manually in a new directory and keep failed manifests. The `control-*` runs intentionally synthesize altered inputs; their manifest `reference` remains the clean text and input spans for these runs index the altered input.
3. Transcribe the emitted WAV independently with a local recognizer (e.g. Whisper), with no initial prompt, source text, phrase hints or carried-over text from other trials. Record tool/model version and settings. Score each chunk against its manifest `text` (use the clean manifest `reference` for injected controls); inspect the complete assembled asset for missing tail words, duplicated or cut words at seams, narration of instructions, and drift in voice and delivery. Listen to seeded edits to confirm each is audible before counting it in recall. Listen to a held-out subset of apparent passes, too. A transcript discrepancy can come from ASR; adjudicate it by listening and record that separately.
4. On wording passes, compare unaligned ASR word offsets with an independently run forced aligner such as Montreal Forced Aligner (MFA). Supply the normalized source to MFA, never to the recognizer. Record the aligner and acoustic/dictionary versions, OOV words, and any manual changes. Listen against the assembled `reading.wav` in a waveform editor; annotate start/end independently of either tool, sampling the opening, middle, last words, contractions/expansions and anchors on both sides of chunk boundaries. Map each prediction to the same normalized word occurrence using `chunk_index:word_index` (zero-based); leave ambiguous or unmatched anchors absent or null. Convert per-chunk seconds to assembled milliseconds with `1000 * (sample_offset / sample_rate + seconds)`. Do not stretch timings or assign an interval to a missing word. Export JSON using the structure in `evaluation/timing-example.json`, then run `score`. This export step is manual; the harness does not install or run either model. A sampled pass does not establish coverage of every display word. Inspect monotonicity and full-track coverage separately.
5. Record run date, requested and returned model, surface, tier, billing/rate limits, each fixture's words/bytes/chunks/duration, completion and failed attempts, cost per accepted minute, wording edit counts, clean false flags, seeded detection by edit and length, and timing errors/missing counts with denominators. List voice and seam observations by asset and offset. The research thresholds (all seeded sentence skips/repeats detected, ≥95% single-word edits detected, <5% clean false alerts, p95 onset <200 ms) are pilot targets. The small supplied seed set is a smoke test, insufficient for those rates; use additional held-out controls and report sample sizes before evaluating the targets. Browser seek/highlight lag requires a separate check on the actual playback asset.

## Limits and data handling

The 600/1,200 byte values are experimental passage budgets, excluding the fixed directions. The research snapshot lists 8,192 input and 16,384 output tokens for the candidate Developer API models (~655 s at 25 audio tokens/s). Confirm the exact current route/model limits before the pilot. Record the longest **observed** passing Reading and per-request chunk separately, with repetition count and any failures. An API ceiling is not a Reading length commitment.

Send only the built-in synthetic corpus. The [Gemini API terms](https://ai.google.dev/gemini-api/terms) distinguish paid and unpaid data use: unpaid inputs/outputs can be used for product improvement and reviewed by humans, subject to regional exceptions; paid prompts and responses are excluded from product improvement, with limited logging for safety/legal obligations. Confirm the project's applicable terms and tier at run time; the manifest tier is operator-supplied. This runner uses `generateContent`, so Interactions retention and `store=false` are not claims about this run. Use local ASR/alignment to avoid another audio upload. Keep generated WAVs, manifests and local annotation exports out of commits.
