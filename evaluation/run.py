"""Opt-in Gemini pilot and offline scoring command (Python standard library)."""

import argparse
import base64
import hashlib
import io
import json
import os
import re
import time
import wave
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from evaluation.corpus import CONTROLS, READINGS, REFERENCE
from evaluation.provider import chunks, timing, wording

SURFACE = 'https://generativelanguage.googleapis.com/v1beta/models'
DIRECTION = 'Read only the passage below, verbatim, as one steady audiobook narrator. Do not speak this instruction.'


def synthesize(model, voice, text, key):
    body = dict(
        contents=[{'parts': [{'text': f'{DIRECTION}\n\n{text}'}]}],
        generationConfig={'responseModalities': ['AUDIO'], 'speechConfig': {
            'voiceConfig': {'prebuiltVoiceConfig': {'voiceName': voice}},
        }},
    )
    request = Request(f'{SURFACE}/{model}:generateContent', data=json.dumps(body).encode(),
                      headers={'Content-Type': 'application/json', 'x-goog-api-key': key})
    try:
        with urlopen(request, timeout=180) as response:
            payload = json.load(response)
    except HTTPError as exc:
        raise ValueError(f'Gemini HTTP {exc.code}') from None
    except (URLError, TimeoutError):
        raise ValueError('Gemini connection failed or timed out') from None
    candidates = payload.get('candidates', [])
    if len(candidates) != 1 or candidates[0].get('finishReason') != 'STOP':
        raise ValueError('Gemini did not return one completed candidate')
    parts = candidates[0].get('content', {}).get('parts', [])
    if len(parts) != 1 or 'inlineData' not in parts[0]:
        raise ValueError('Gemini did not return one inline audio part')
    audio = parts[0]['inlineData']
    data = base64.b64decode(audio['data'], validate=True)
    mime = audio.get('mimeType', '').lower()
    if mime in ('audio/wav', 'audio/x-wav'):
        with wave.open(io.BytesIO(data), 'rb') as wav:
            params = (wav.getnchannels(), wav.getsampwidth(), wav.getframerate())
            data = wav.readframes(wav.getnframes())
    elif mime.split(';')[0] in ('audio/l16', 'audio/pcm') and re.search(r';\s*rate=24000(?:;|$)', mime):
        # Gemini generateContent's documented raw PCM is signed little-endian.
        params = (1, 2, 24000)
    else:
        raise ValueError('Unsupported Gemini audio format')
    if params != (1, 2, 24000) or not data or len(data) % 2:
        raise ValueError('Expected nonempty mono 24 kHz 16-bit audio')
    return data, payload.get('modelVersion'), payload.get('usageMetadata')


def write_wav(path, pcm):
    with wave.open(str(path), 'wb') as wav:
        wav.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))
        wav.writeframes(pcm)


def live(args):
    key = os.environ.get('GEMINI_API_KEY')
    if not key:
        raise ValueError('GEMINI_API_KEY is unavailable')
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]*', args.model):
        raise ValueError('Supply a bare Gemini model ID')
    if args.reading in READINGS:
        reference = '\n\n'.join(READINGS[args.reading])
        plan = chunks(READINGS[args.reading], args.bytes)
    else:
        reference = REFERENCE
        plan = chunks((CONTROLS[args.reading.removeprefix('control-')],), args.bytes)
    args.out.mkdir(parents=True, exist_ok=False)
    manifest = dict(surface='Gemini Developer API generateContent', model=args.model, voice=args.voice,
                    service_tier=args.tier,
                    reading=args.reading, chunk_byte_budget=args.bytes, direction=DIRECTION,
                    reference=reference, sample_rate=24000, chunks=plan, complete=False)
    manifest_path = args.out / 'manifest.json'

    def save():
        manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding='utf-8')

    assembled = bytearray()
    save()
    for index, chunk in enumerate(plan):
        start = time.monotonic()
        try:
            pcm, model_version, usage = synthesize(args.model, args.voice, chunk['text'], key)
        except (ValueError, EOFError, wave.Error) as exc:
            chunk['error'] = str(exc)
            chunk['latency_seconds'] = time.monotonic() - start
            save()
            raise
        filename = f'chunk-{index:03}.wav'
        write_wav(args.out / filename, pcm)
        chunk.update(audio=filename, sample_offset=len(assembled) // 2, frames=len(pcm) // 2,
                     pcm_sha256=hashlib.sha256(pcm).hexdigest(), model_version=model_version,
                     usage=usage, latency_seconds=time.monotonic() - start)
        assembled.extend(pcm)
        save()
    write_wav(args.out / 'reading.wav', assembled)
    manifest.update(complete=True, duration_seconds=len(assembled) / 48000,
                    pcm_sha256=hashlib.sha256(assembled).hexdigest())
    save()


def score(path):
    sample = json.loads(path.read_text(encoding='utf-8'))
    result = dict(wording=wording(sample['reference'], sample['transcript']))
    if 'manual_ms' in sample:
        result['timing'] = {method: timing(sample['manual_ms'], predicted)
                            for method, predicted in sample['predicted_ms'].items()}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    actions.add_parser('controls')
    scorer = actions.add_parser('score')
    scorer.add_argument('input', type=Path)
    runner = actions.add_parser('live')
    runner.add_argument('--model', required=True)
    runner.add_argument('--voice', default='Kore')
    runner.add_argument('--tier', choices=('paid', 'unpaid'), required=True)
    runner.add_argument('--reading', choices=[*READINGS, *('control-' + name for name in CONTROLS)], required=True)
    runner.add_argument('--bytes', type=int, default=1200)
    runner.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.action == 'live':
            live(args)
        else:
            result = (score(args.input) if args.action == 'score' else
                      {name: wording(REFERENCE, text) for name, text in CONTROLS.items()})
            print(json.dumps(result, indent=2, ensure_ascii=False))
    except (ValueError, KeyError, OSError, EOFError, wave.Error) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
