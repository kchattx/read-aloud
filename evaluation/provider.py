"""Synthetic narration evaluation; no application or CI provider dependency."""

import re
import unicodedata
from math import ceil, isfinite
from statistics import median


def chunks(paragraphs, byte_limit):
    source = '\n\n'.join(paragraphs)
    result = []
    start = end = 0
    for paragraph in paragraphs:
        if not paragraph.strip() or len(paragraph.encode('utf-8')) > byte_limit:
            raise ValueError('Empty paragraph or paragraph exceeds chunk budget')
        next_start = end + 2 if end else 0
        next_end = next_start + len(paragraph)
        if len(source[start:next_end].encode('utf-8')) > byte_limit:
            text = source[start:end]
            result.append(dict(start=start, end=end, text=text, utf8_bytes=len(text.encode('utf-8'))))
            start = next_start
        end = next_end
    if end:
        text = source[start:end]
        result.append(dict(start=start, end=end, text=text, utf8_bytes=len(text.encode('utf-8'))))
    return result


def spoken_words(text):
    """Version 1: conservative, corpus-specific approved spoken forms."""
    text = unicodedata.normalize('NFC', text).lower().replace('’', "'")
    for pattern, expansion in [(r'\bdr\.', 'doctor'), (r'\$12(?![\w.,]\d|\w)', 'twelve dollars')]:
        text = re.sub(pattern, expansion, text)
    return re.findall(r"[^\W_]+(?:'[^\W_]+)*", text)


def wording(reference, transcript):
    expected, heard = map(spoken_words, (reference, transcript))
    if not expected:
        raise ValueError('Reference must contain words')
    # Levenshtein distance followed by a deterministic monotonic backtrace.
    costs = [list(range(len(heard) + 1))]
    for i, word in enumerate(expected, 1):
        row = [i]
        for j, other in enumerate(heard, 1):
            row.append(min(costs[-1][j] + 1, row[-1] + 1,
                           costs[-1][j - 1] + (word != other)))
        costs.append(row)
    i, j = len(expected), len(heard)
    counts = dict(omission=0, insertion=0, substitution=0)
    edits = []
    while i or j:
        if i and j and costs[i][j] == costs[i - 1][j - 1] + (expected[i - 1] != heard[j - 1]):
            if expected[i - 1] != heard[j - 1]:
                edits.append(dict(kind='substitution', reference_index=i - 1, heard_index=j - 1))
            i, j = i - 1, j - 1
        elif i and costs[i][j] == costs[i - 1][j] + 1:
            edits.append(dict(kind='omission', reference_index=i - 1, heard_index=None))
            i -= 1
        else:
            edits.append(dict(kind='insertion', reference_index=i, heard_index=j - 1))
            j -= 1
    for edit in edits:
        counts[edit['kind']] += 1
    return dict(counts, wer=len(edits) / len(expected), expected=expected, heard=heard,
                edits=list(reversed(edits)))


def timing(manual, predicted):
    def valid(span):
        return (isinstance(span, (list, tuple)) and len(span) == 2
                and all(isinstance(value, (int, float)) and isfinite(value) for value in span)
                and 0 <= span[0] < span[1])

    def p95(values):
        return sorted(values)[ceil(.95 * len(values)) - 1] if values else None

    missing, starts, ends = [], {}, []
    for anchor, gold in manual.items():
        if not valid(gold):
            raise ValueError(f'Invalid manual interval for {anchor}')
        estimate = predicted.get(anchor)
        if not valid(estimate):
            missing.append(anchor)
            continue
        starts[anchor] = estimate[0] - gold[0]
        ends.append(abs(estimate[1] - gold[1]))
    start_errors = list(map(abs, starts.values()))
    return dict(sampled=len(manual), matched=len(starts), missing=missing,
                start_median_ms=median(start_errors) if starts else None,
                start_p95_ms=p95(start_errors), end_median_ms=median(ends) if ends else None,
                end_p95_ms=p95(ends), start_delta_ms=starts)
