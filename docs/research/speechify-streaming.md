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

The [provider ceiling](https://docs.speechify.ai/build/api-reference/v1/audio/stream/with-timestamps) is 20,000 spoken characters per request and 32,000 with markup. The 1,200-byte request budget is provisional and separate from the launch Reading length. Use the observed lengths and independently scored errors to choose launch criteria. **Live results: pending credentials and listening/annotation.** Routine tests use fabricated PCM, SSE and transcripts.
