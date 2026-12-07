"""Capture the production streaming route on synthetic Readings and score annotations."""

import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from time import monotonic

from evaluation.corpus import CONTROLS, READINGS, REFERENCE
from evaluation.provider import timing, wording
from read_along.speechify import BYTE_LIMIT, ENDPOINT, MODEL, RATE, VOICE, Speechify, request_stream
from read_along.verification import WORD, check_wording

STREAM_READINGS = dict(READINGS, distinct=(*READINGS['voice'],
    'The keeper turned the brass key over in her palm. The teeth were worn smooth on one side, '
    'and a thread of green wool was caught in the bow. She carried it down to the landing, where '
    'a boy was trying to fold a letter against the wind. He had drawn a little boat in the margin.',
    'Across the water, lamps were appearing in the windows of the mill. The ferryman tied his boat '
    'with two loops of rope, then waited while the passengers found their bags. One woman carried '
    'a plant wrapped in newspaper. Every time the boat rocked, she steadied the pot with her elbow.',
    'When the keeper returned, the boy was gone. On the stair lay the folded letter, weighted with '
    'a stone. It did not say whose key it was. It said only that the drawer would open in the morning, '
    'after the room had warmed, and that there was no need to force it.',
))


def capture(args):
    if not (key := os.getenv('SPEECHIFY_API_KEY')):
        raise ValueError('SPEECHIFY_API_KEY is unavailable')
    control = args.reading.removeprefix('control-')
    if args.reading in STREAM_READINGS:
        source = reference = '\n\n'.join(STREAM_READINGS[args.reading])
    else:
        source, reference = CONTROLS[control], REFERENCE
    args.out.mkdir(parents=True, exist_ok=False)
    manifest = dict(endpoint=ENDPOINT, model=MODEL, voice=VOICE, sample_rate=RATE,
                    reading=args.reading, source=source, reference=reference,
                    started_at_utc=datetime.now(timezone.utc).isoformat(),
                    byte_limit=args.bytes, chunks=[], complete=False)

    def save():
        (args.out / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')

    started = monotonic()

    def observe(start, chunk, offset, frames, marks, duration_ms, mapped):
        manifest['chunks'].append(dict(start=start, end=start + len(chunk), sample_offset=offset,
                                       frames=frames, provider_duration_ms=duration_ms,
                                       word_count=len(WORD.findall(chunk)), raw_marks=marks,
                                       intervals_ms=None if mapped is None else
                                       [[a * 1000, b * 1000] for a, b in mapped]))
        save()

    save()
    try:
        result = Speechify(partial(request_stream, key), byte_limit=args.bytes, observe=observe)(source)
        (args.out / 'reading.wav').write_bytes(result.audio)
        manifest.update(complete=True, usable_track=result.intervals is not None,
                        wav_sha256=hashlib.sha256(result.audio).hexdigest())
    except (ValueError, OSError) as exc:
        manifest['failure'] = str(exc)
        raise
    finally:
        manifest['elapsed_seconds'] = monotonic() - started
        save()


def score(manifest_path, transcript_path, manual_path):
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if not manifest['complete']:
        raise ValueError('Cannot score an incomplete run')
    transcript = transcript_path.read_text(encoding='utf-8')
    reference = manifest['reference']
    predicted = {}
    word_count = 0
    for index, chunk in enumerate(manifest['chunks']):
        word_count += chunk['word_count']
        for word_index, span in enumerate(chunk['intervals_ms'] or []):
            predicted[f'{index}:{word_index}'] = span
    result = dict(wording_status=check_wording(reference, transcript),
                  wording=wording(reference, transcript), display_words=word_count,
                  accepted_marks=len(predicted), missing_or_rejected=word_count - len(predicted),
                  usable_track=manifest['usable_track'])
    if manual_path:
        result['timing'] = timing(json.loads(manual_path.read_text(encoding='utf-8')), predicted)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    run = commands.add_parser('live')
    run.add_argument('--reading', choices=[*STREAM_READINGS, *(f'control-{name}' for name in CONTROLS)], required=True)
    run.add_argument('--bytes', type=int, default=BYTE_LIMIT)
    run.add_argument('--out', type=Path, required=True)
    scorer = commands.add_parser('score')
    scorer.add_argument('manifest', type=Path)
    scorer.add_argument('transcript', type=Path)
    scorer.add_argument('--manual', type=Path)
    args = parser.parse_args()
    try:
        if args.command == 'live':
            capture(args)
        else:
            print(json.dumps(score(args.manifest, args.transcript, args.manual), indent=2))
    except (ValueError, OSError) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
