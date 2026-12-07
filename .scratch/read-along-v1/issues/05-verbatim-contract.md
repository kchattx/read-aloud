# What counts as verbatim and ready to play?

Type: grilling
Label: `wayfinder:grilling`
Status: resolved
Blocked by: 04

Depends on [Can Gemini TTS and separate alignment support verbatim read-along?](04-narration-alignment-research.md).

## Question

Which spoken expansions are compatible with verbatim narration, and when should missing, repeated, inserted or poorly aligned words prevent audio from being marked ready? Agree on acceptance examples for numbers, abbreviations and punctuation, and decide what the owner sees when the app cannot verify a playable result.

## Answer

- **Saved text:** Preserve and display the original text unchanged. Verbatim narration allows ordinary spoken forms that preserve the wording and meaning: `Dr.` can be read as “Doctor” and `$12` as “twelve dollars.” Punctuation can guide pausing and emphasis. Paraphrases, omissions, repetitions, insertions, and substitutions do not qualify.
- **Playable audio:** Generated audio is available immediately with play, pause, scrubbing, and resume. The saved text remains available throughout.
- **Verified read-along:** Enable word highlighting and sentence tap-to-seek only when an independent transcription check passes and alignment provides usable timings. If wording appears to differ, verification cannot complete, or timings are unusable, retain basic playback and explain why synchronized features are unavailable. A transcript discrepancy indicates a possible mismatch; a failed check does not establish a wording error.
