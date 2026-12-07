"""Speechify timestamped synthesis, with an injectable SSE transport."""

import base64
from contextlib import closing, nullcontext
import json
import math
import re
import wave
from bisect import bisect_right
from dataclasses import dataclass
from io import BytesIO
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .verification import WORD


ENDPOINT = 'https://api.speechify.ai/v1/audio/stream/with-timestamps'
MODEL = 'simba-3.5'
VOICE = 'geffen_32'
RATE = 24000
BYTE_LIMIT = 1200  # Provisional request budget, not a supported Reading length.


@dataclass
class Synthesis:
    audio: bytes
    intervals: list[tuple[float, float]] | None


def request_stream(key, text):
    request = Request(ENDPOINT, data=json.dumps(dict(
        input=text, model=MODEL, voice_id=VOICE, output_format='pcm_24000',
    )).encode(), headers={'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'})
    try:
        with urlopen(request, timeout=90) as response:
            if response.headers.get_content_type() != 'text/event-stream':
                raise ValueError('Expected a Speechify event stream')
            yield from response
    except HTTPError as exc:
        raise ValueError(f'Speechify HTTP {exc.code}') from None


def events(lines):
    data = []
    name = None
    for raw in lines:
        line = raw.decode('utf-8').rstrip('\r\n')
        if not line:
            if data:
                if name is None or name in {'message', 'speech.chunk', 'speech.done', 'speech.error'}:
                    payload = json.loads('\n'.join(data))
                    yield payload.get('type') if name in (None, 'message') else name, payload
                data.clear()
            name = None
        elif line.startswith('event:'):
            name = line[6:].removeprefix(' ')
        elif line.startswith('data:'):
            data.append(line[5:].removeprefix(' '))


def collect(lines):
    pcm = bytearray()
    marks = []
    for kind, event in events(lines):
        if kind == 'speech.chunk':
            if 'audio' in event:
                pcm.extend(base64.b64decode(event['audio'], validate=True))
            if 'speech_marks' in event and marks is not None:
                if isinstance(event['speech_marks'], list):
                    marks.extend(event['speech_marks'])
                else:
                    marks = None
        elif kind == 'speech.error':
            detail = event.get('error')
            code = detail.get('code', '') if isinstance(detail, dict) else ''
            if isinstance(code, str) and re.fullmatch(r'[a-z0-9_]{1,80}', code):
                raise ValueError(f'Speechify stream error: {code}')
            raise ValueError('Speechify stream error')
        elif kind == 'speech.done':
            if not pcm or len(pcm) % 2:
                raise ValueError('Expected nonempty 16-bit PCM')
            return pcm, marks, event.get('audio_duration_ms')
    raise ValueError('Speechify stream ended before speech.done')


class _Cancelled(Exception):
    pass


def _interruptible_lines(lines, cancelled):
    # A blocking transport read must return before this worker can close it.
    while not cancelled():
        line = next(lines, None)
        if cancelled():
            break
        if line is None:
            return
        yield line
    raise _Cancelled


def iter_request_chunks(text, budget):
    """Pack unchanged slices, preferring paragraphs then sentence ends."""
    paragraph_ends = {m.start() for m in re.finditer(r'\n\s*\n', text)}
    start = end = size = 0
    preferred = None
    for token in re.finditer(r'\S+', text):
        word_size = len(token[0].encode('utf-8'))
        if word_size > budget:
            raise ValueError('An input token exceeds the Speechify request budget')
        if not size:
            start = token.start()
        gap_size = len(text[end:token.start()].encode('utf-8')) if size else 0
        if size and size + gap_size + word_size > budget:
            if preferred and len(text[preferred[1]:token.end()].encode('utf-8')) <= budget:
                boundary, next_start = preferred
                yield start, text[start:boundary]
                start = next_start
            else:
                yield start, text[start:end]
                start = token.start()
            size = len(text[start:token.end()].encode('utf-8'))
            preferred = None
        else:
            if size:
                gap = text[end:token.start()]
                paragraph = end in paragraph_ends or '\n\n' in gap
                if paragraph or (text[end-1] in '.!?' and preferred is None):
                    preferred = end, token.start()
            size += gap_size + word_size
        end = token.end()
    if size:
        yield start, text[start:end]


def map_marks(text, marks, frames, sample_offset):
    words = list(WORD.finditer(text))
    ends = [word.end() for word in words]
    intervals = []
    last_index = -1
    previous_end = 0
    previous_span = (0, 0)
    if marks is None:
        return None
    for mark in marks:
        if not isinstance(mark, dict):
            return None
        if mark.get('type') != 'word':
            continue
        start, end = mark.get('start'), mark.get('end')
        onset, offset = mark.get('start_time'), mark.get('end_time')
        if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text)
                or start < previous_span[0] or end < previous_span[1]
                or not all(type(ms) in (int, float) and math.isfinite(ms) for ms in (onset, offset))
                or not previous_end <= onset < offset <= frames * 1000 / RATE):
            return None
        index = bisect_right(ends, start)
        if (index >= len(words) or words[index].start() < start or words[index].end() > end
                or (index + 1 < len(words) and words[index + 1].start() < end)
                or index not in (last_index, last_index + 1)):
            return None
        interval = ((sample_offset + onset * RATE / 1000) / RATE,
                    (sample_offset + offset * RATE / 1000) / RATE)
        if index == last_index:
            intervals[-1] = intervals[-1][0], interval[1]
        else:
            intervals.append(interval)
        last_index = index
        previous_end = offset
        previous_span = start, end
    return intervals if intervals and len(intervals) == len(words) else None


class Speechify:
    def __init__(self, stream, *, byte_limit=BYTE_LIMIT, observe=None):
        if not 0 < byte_limit <= 20000:
            raise ValueError('Speechify request budget must be between 1 and 20000 bytes')
        self.stream = stream
        self.byte_limit = byte_limit
        self.observe = observe

    def __call__(self, text, *, cancelled=None):
        assembled = bytearray()
        intervals = []
        for start, chunk in iter_request_chunks(text, self.byte_limit):
            if cancelled is not None and cancelled():
                return None
            sample_offset = len(assembled) // 2
            lines = iter(self.stream(chunk))
            try:
                with closing(lines) if hasattr(lines, 'close') else nullcontext():
                    pcm, marks, reported_ms = collect(
                        _interruptible_lines(lines, cancelled) if cancelled is not None else lines
                    )
            except _Cancelled:
                return None
            frames = len(pcm) // 2
            mapped = map_marks(chunk, marks, frames, sample_offset)
            if self.observe is not None:
                self.observe(start, chunk, sample_offset, frames, marks, reported_ms, mapped)
            if mapped is None:
                intervals = None
            elif intervals is not None:
                intervals.extend(mapped)
            assembled.extend(pcm)
        if not assembled:
            raise ValueError('Expected input text')
        output = BytesIO()
        with wave.open(output, 'wb') as wav:
            wav.setparams((1, 2, RATE, 0, 'NONE', 'not compressed'))
            wav.writeframes(assembled)
        return Synthesis(output.getvalue(), intervals)
