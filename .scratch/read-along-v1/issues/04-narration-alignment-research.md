# Can Gemini TTS and separate alignment support verbatim read-along?

Type: research
Label: `wayfinder:research`
Status: resolved

Informs [What counts as verbatim and ready to play?](05-verbatim-contract.md).

## Question

What do primary sources establish about Gemini TTS for long-form single-voice reading, its input/output limits, data handling and failure modes, and separate alignment options that map spoken audio back to the original words? Identify ways to detect omissions or insertions rather than assigning them plausible timestamps. Distinguish documented behavior from untested quality and propose a small evaluation corpus and checks for the gaps.

## Answer

[Research artifact](../../../docs/research/narration-alignment.md) — local branch `research/narration-alignment`, commit `44a922798c68b1b4a5eab4ac2769d6b6cfd0f2f8`.

Gemini 3.8 Flash TTS and Flash-Lite TTS document single-speaker audio and Developer API limits of 8,192 input and 16,384 output tokens (about 655 seconds of audio at the documented rate). Those are request ceilings, not a verified safe chunk size or a guarantee of complete recitation. Data terms and storage vary by API surface; the report distinguishes paid/unpaid terms and Interactions storage.

Test chunked synthesis with a fixed voice. Independently transcribe emitted audio and compare it with the expected spoken forms to flag skips, repeats, unexpected words and substitutions before trusting word timings. Forced alignment can assign plausible times even when the word was not spoken. The report proposes synthetic clean and deliberately corrupted audio, manual timing and transcript checks, and mobile seek/highlight checks. No synthesis or browser benchmark was run.

The model, supported lengths, spoken-form rules and readiness/fallback policy remain human decisions; this evidence informs [ticket 05](05-verbatim-contract.md). Publication is blocked until the empty GitHub origin has an intended default branch: pushing the throwaway branch first would make it the public default. The artifact is preserved locally and no PR was created.
