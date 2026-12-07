"""Check independent wording before accepting a track for the published WAV."""

import math
import re
import wave
from io import BytesIO


from narration_wording import WORD, spoken_words


SENTENCE_END = re.compile(r"[.!?…][\s\"'”’)]*$")
TITLE_ABBREVIATIONS = {"mr", "mrs", "ms", "dr", "prof"}
TITLE_GAP = re.compile(r"\.(?:\s+['\"]|\s*[“‘])?\s*")


def check_wording(original, transcript):
    heard = spoken_words(transcript) if isinstance(transcript, str) else []
    if not heard:
        return "incomplete"
    return "passed" if spoken_words(original) == heard else "discrepancy"


def build_track(audio, original, intervals):
    with wave.open(BytesIO(audio)) as wav:
        duration = wav.getnframes() / wav.getframerate()
    words = list(WORD.finditer(original))
    if not words or len(words) != len(intervals):
        raise ValueError("Expected one interval per display word")

    sentences = []
    parts = []
    cursor = 0
    previous_end = 0
    for index, (word, (start, end)) in enumerate(zip(words, intervals)):
        if not all(type(value) in (int, float) and math.isfinite(value) for value in (start, end)):
            raise ValueError("Expected finite timings")
        if not previous_end <= start < end <= duration:
            raise ValueError("Expected ordered timings inside the WAV")
        previous_end = end
        parts.extend([original[cursor:word.start()], {"text": word[0], "start": start, "end": end}])
        cursor = word.end()
        if index + 1 == len(words):
            parts.append(original[cursor:])
            sentences.append(parts)
        else:
            gap = original[cursor:words[index + 1].start()]
            abbreviation = word[0].casefold() in TITLE_ABBREVIATIONS and TITLE_GAP.fullmatch(gap)
            if re.search(r"\n\s*\n", gap) or (not abbreviation and SENTENCE_END.search(gap)):
                boundary = len(gap.rstrip())
                parts.append(gap[:boundary])
                sentences.append(parts)
                parts = []
                cursor += boundary
    return sentences
