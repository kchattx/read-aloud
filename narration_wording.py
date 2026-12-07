"""Shared comparison rules; these tokens never replace the Reading's display words."""

import re
import unicodedata


WORD = re.compile(r"[$€£]?\d+(?:[.,]\d+)*(?!\w)|\w+(?:['’]\w+)*")
COMPARISON_WORD = re.compile(r"(?:[+−-][$€£]|[$€£][+−-])\d+(?:[.,]\d+)*(?!\w)|" + WORD.pattern)
TITLES = {"dr": "doctor", "mr": "mister", "mrs": "missus", "ms": "miz"}
TITLE = re.compile(r"\b(" + "|".join(TITLES) + r")\.(?!\w)")
# Accept plain digits or conventional comma grouping, up through billions.
WHOLE_DOLLARS = re.compile(
    r"(?<![\w$€£+\-−])\$([0-9]{1,12}|[0-9]{1,3}(?:,[0-9]{3}){1,3})(?!\w|[.,]\d)"
)
SMALL = ("zero one two three four five six seven eight nine ten eleven twelve "
         "thirteen fourteen fifteen sixteen seventeen eighteen nineteen").split()
TENS = "zero ten twenty thirty forty fifty sixty seventy eighty ninety".split()


def _integer_words(value):
    if value < 20:
        return SMALL[value]
    if value < 100:
        tens, units = divmod(value, 10)
        return TENS[tens] + (" " + SMALL[units] if units else "")
    for scale, label in ((10**9, "billion"), (10**6, "million"),
                         (1000, "thousand"), (100, "hundred")):
        if value >= scale:
            count, remainder = divmod(value, scale)
            return f"{_integer_words(count)} {label}" + (
                " " + _integer_words(remainder) if remainder else ""
            )


def _dollars(match):
    amount = int(match[1].replace(",", ""))
    unit = "dollar" if amount == 1 else "dollars"
    return f"{_integer_words(amount)} {unit}"


def spoken_words(text):
    text = unicodedata.normalize("NFC", text).casefold().replace("’", "'")
    text = TITLE.sub(lambda match: TITLES[match[1]], text)
    return COMPARISON_WORD.findall(WHOLE_DOLLARS.sub(_dollars, text.replace('−', '-')))
