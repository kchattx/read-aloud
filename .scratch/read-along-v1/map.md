# Read Along v1 — Build-ready specification

Label: `wayfinder:map`

## Destination

A build-ready specification for a single-owner, mobile-web read-along app. The owner can save original text with an optional source link, request verbatim audiobook-style narration separately, and resume with word highlighting and sentence tap-to-seek.

## Notes

- Planning effort. Use grilling and domain-modeling for product decisions.
- Accept pasted text and text submitted through a small authenticated API. The homelab agent can add readings only; it cannot browse the library or start narration.
- The private library retains original text, optional source link, generated audio, word timings, and playback position. Evaluate Gemini TTS first, with a separate alignment step.

## Decisions so far

<!-- Index of resolved child tickets. -->

- [Can Gemini TTS and separate alignment support verbatim read-along?](issues/04-narration-alignment-research.md): Evaluate bounded synthesis chunks and check wording independently of timing; supported lengths remain open.
- [What counts as verbatim and ready to play?](issues/05-verbatim-contract.md): Generated audio plays immediately; synchronized controls require successful wording and timing checks.

## Not yet specified

- Supported input lengths and any chunking implications, pending provider and alignment findings.
- Generation and alignment failure handling and retry behavior, once failure modes and the library lifecycle are understood.
- Background playback expectations once the mobile player behavior is established.

## Out of scope

- Fetching text from a source URL and uploading documents. Source links are references only.
- Multi-user libraries and native apps.
- Implementing the app in this planning effort.
