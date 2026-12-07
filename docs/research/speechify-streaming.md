# Speechify streaming evaluation (#8)

The app uses the [timestamped SSE route](https://docs.speechify.ai/build/api-reference/v1/audio/stream/with-timestamps), Simba 3.5 (`simba-3.5`), voice `geffen_32`, and `pcm_24000`. Audio is assembled as mono 16-bit WAV. Timing checks currently require ordered, nonoverlapping, finite intervals within the actual sample duration and coverage of every display word. These are structural checks; no empirical timing tolerance or supported Reading length has been established. The integration assumes the documented character offsets refer to the plain input (no SSML) and treats unprojectable marks as unusable. Check Unicode, punctuation, and expansions in the live samples.

## Capture

Run from the repo root. Supply `SPEECHIFY_API_KEY` via the environment using a Speechify Build workspace allowed to synthesize. No transcription key is needed with a local recognizer. Use new output directories each time.

```sh
for fixture in expansions distinct medium long control-clean control-omission control-insertion control-repetition control-substitution; do
  uv run python -m evaluation.speechify_stream live --reading "$fixture" --bytes 1200 --out "evaluation-results/speechify-$fixture" || exit
done
```

The scripts only send invented evaluation text. The application sends each Reading's source text to Speechify when the owner requests narration with the provider configured. Review the workspace's [data retention settings](https://docs.speechify.ai/build/guides/concepts/data-retention) and applicable terms before enabling it for private Readings; the runner cannot establish the account's retention mode. Run transcription locally if you want to avoid uploading the WAV to a second provider.

## Review and score

1. Transcribe each `reading.wav` with a recognizer independent of the narrator. Use the same model and options throughout, without prompting with the source text. Save its raw words in `asr.txt`. Record model/version, settings, and the WAV hash from the manifest. Listen to each control and record what was actually spoken before interpreting ASR results; requesting a seeded edit does not prove the audio contains it. Record clean false flags and which seeded edits the wording gate caught.
2. In a waveform editor, annotate audible word starts **and** ends without looking at provider marks. Cover the opening, middle and end, `Dr.` and `$12`, and the last and first words on either side of each sampled join. Use the assembled WAV timeline, in milliseconds. Write `manual.json` as an object whose keys are zero-based `chunk_index:display_word_index`, e.g. `{"0:0": [120, 410], "1:0": [3250, 3500]}`. For an expansion annotate the whole spoken interval for scoring and keep component boundaries in listening notes. Read source slices from the manifest to identify display indices. Never guess missing boundaries.
3. Run:

   ```sh
   run=evaluation-results/speechify-distinct
   uv run python -m evaluation.speechify_stream score "$run/manifest.json" "$run/asr.txt" --manual "$run/manual.json"
   ```

4. Record run date/tier, source size, per-request size, produced duration, latency, successful and failed requests, voice consistency, and audible join failures. Score reports accepted coverage, sampled missing anchors, and start/end errors. A rejected chunk counts all its words as unusable in that report; inspect `raw_marks` to distinguish missing marks from structurally rejected marks. Retain failed manifests. Keep generated audio and transcripts out of commits.

The [provider ceiling](https://docs.speechify.ai/build/api-reference/v1/audio/stream/with-timestamps) is 20,000 spoken characters per request and 32,000 with markup. The 1,200-byte request budget is provisional and separate from the launch Reading length. Routine tests use fabricated PCM, SSE and transcripts.

## Live evidence — 2026-12-07

Reviewed the existing successful capture batch in `/tmp/opencode/read-along-reliable/live` (date from manifest file timestamps; workspace tier and retention mode not recorded). All nine WAV hashes match their manifests. All 28 recorded requests completed, with no failures in these captures; these captures cannot establish a failure rate. Elapsed times below are end-to-end capture wall times, including local work, not per-request latency or time to first audio.

| Fixture | Source bytes | Request bytes × count | WAV seconds | Capture seconds | Accepted display words |
| --- | ---: | --- | ---: | ---: | ---: |
| Expansions | 40 | 40 × 1 | 3.735 | 0.37 | 8/8 |
| Distinct | 1,599 | 1,056 × 1; 541 × 1 | 83.597 | 2.24 | 309/309 |
| Medium | 4,684 | 1,178 × 2; 1,161 × 2 | 257.988 | 6.45 | 900/900 |
| Long | 18,742 | 1,178 × 8; 1,161 × 8 | 1,031.952 | 26.13 | 3,600/3,600 |
| Clean control | 54 | 54 × 1 | 3.905 | 0.62 | 9/9 |
| Insertion control | 61 | 61 × 1 | 4.076 | 0.44 | 10/10 |
| Omission control | 47 | 47 × 1 | 3.735 | 0.45 | 8/8 |
| Repetition control | 76 | 76 × 1 | 5.100 | 0.44 | 13/13 |
| Substitution control | 56 | 56 × 1 | 3.905 | 0.45 | 9/9 |

Reprojected the raw marks and built tracks against the actual WAVs: 4,866/4,866 source display words accepted structurally, zero missing or rejected. The mark values matched their Python character slices, including after curly quotes and `Élodie`; literal `Dr.` and `$12.` each had one word mark. WAVs are mono 16-bit at 24 kHz and their frame counts and request offsets agree with the manifests. Medium and long each contain only two unique PCM chunks, also identical across those two fixtures, so they exercise assembly length with repeated material rather than proving sustained distinct-prose performance or voice consistency. The absolute differences between adjacent PCM samples at joins were 122 (distinct), and 2 or 34 (medium/long), on a signed 16-bit scale. This measurement cannot detect audible prosody resets, gaps, or clipped words.

### Independent local transcription

Used `faster-whisper==1.2.1`, `ctranslate2==4.9.2`, `av==19.0.2`, and `numpy==2.5.5`, with `Systran/faster-whisper-base` snapshot `ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66`. The [local evaluation runner](../../evaluation/local_transcript.py) decodes WAV to mono 16 kHz before recognition and avoids an incompatible keyword in faster-whisper's PyAV decoder. It takes a cached model directory and the capture directories, checks each WAV hash against its manifest, and writes `asr.txt` and `asr-words.json` beside the WAV. It uses CPU int8, English, beam 5, temperature 0, no previous-text conditioning, no VAD, and no prompt or source text. No audio was uploaded for transcription.

```sh
uv venv /tmp/opencode/speechify-asr
uv pip install --python /tmp/opencode/speechify-asr/bin/python \
  faster-whisper==1.2.1 ctranslate2==4.9.2 av==19.0.2 numpy==2.5.5
# Set MODEL to the locally cached model snapshot directory.
/tmp/opencode/speechify-asr/bin/python -m evaluation.local_transcript \
  "$MODEL" /tmp/opencode/read-along-reliable/live/speechify-*
```

The clean control and expansion sample passed the exact normalized wording gate. All four seeded edit controls were flagged: `really` was inserted, `stayed` was omitted (with `opened` transcribed for `open`), the repeated four-word sentence was transcribed twice, and `closed` replaced `open`. These are comparisons to the clean reference, and the control labels describe the text submitted for synthesis. This run did not include human listening, so the results do not establish a control detection rate against human-confirmed spoken edits or a clean false-flag rate.

Distinct prose failed the gate with 10 edits in 309 normalized words (1 omission, 2 insertions, 7 substitutions; 3.24% word error rate against source). Examples include `Mira` → `Mirra`, `Élodie` → `Ellity`, and `Across` → `A cross` at the join (55.627 s). Some differences could be recognition or spelling errors; the audio has not been adjudicated. A reported discrepancy should leave Playable audio available without Verified read-along. These observations do not justify adding fuzzy matches to the wording gate.

Medium and long also failed the wording gate. Medium had 13 edits in 900 normalized words (0 omissions, 1 insertion, 12 substitutions; 1.44% word error rate against source). Long had 73 edits in 3,600 normalized words (0 omissions, 7 insertions, 66 substitutions; 2.03%). These scores compare the recognizer output with the source; they do not measure the narrator's error rate. Local `score.json` files accompany the nine captures.

### Timing and launch decision

No human listening or blind waveform annotation was performed here, so no audible word timing errors, join failures, consistency judgments, or launch limits can be established from this run. As a diagnostic only, for the expansion sample the provider's `$12.` ends at 2,284 ms while Whisper's formatted `$12.` ends at 1,280 ms. The same WAV has very low RMS from 1,800–2,300 ms (all five 100-ms windows below 40 on the 16-bit scale). This gives a concrete interval to review for pause allocation or timestamp error; neither the waveform energy nor Whisper's formatted token boundaries establish the audible end of “dollars.” Do not use ASR timestamps as manual anchors. The 18,742-byte success is an assembly stress observation, not a supported Reading limit. Human listening and blind start/end annotation are still required before choosing timing acceptance criteria and a supported launch length.
