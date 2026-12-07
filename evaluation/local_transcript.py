"""Transcribe Speechify captures locally with a cached faster-whisper model."""

import argparse
import hashlib
import json
from pathlib import Path

import av
import numpy as np
from faster_whisper import WhisperModel


def samples(wav):
    # Pass samples directly: faster-whisper 1.2.1's decoder passes a keyword
    # that av 19.0.2 does not accept.
    with av.open(str(wav)) as container:
        resampler = av.AudioResampler(format='s16', layout='mono', rate=16000)
        frames = [frame.to_ndarray().ravel() for raw in container.decode(audio=0)
                  for frame in resampler.resample(raw)]
        frames.extend(frame.to_ndarray().ravel() for frame in resampler.resample(None))
    return np.concatenate(frames).astype(np.float32) / 32768


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('model', type=Path, help='Path to a local CTranslate2 model snapshot')
    parser.add_argument('runs', type=Path, nargs='+', help='Capture directories')
    args = parser.parse_args()
    model = WhisperModel(str(args.model.resolve()), device='cpu', compute_type='int8',
                         cpu_threads=4, local_files_only=True)
    for run in args.runs:
        wav = run / 'reading.wav'
        manifest = json.loads((run / 'manifest.json').read_text(encoding='utf-8'))
        if not manifest['complete']:
            parser.error(f'Incomplete capture: {run}')
        if hashlib.sha256(wav.read_bytes()).hexdigest() != manifest['wav_sha256']:
            parser.error(f'WAV hash mismatch: {run}')
        segments, _ = model.transcribe(samples(wav), language='en', task='transcribe', beam_size=5,
                                       temperature=0, condition_on_previous_text=False,
                                       vad_filter=False, word_timestamps=True)
        segments = list(segments)
        (run / 'asr.txt').write_text(''.join(s.text for s in segments).strip() + '\n', encoding='utf-8')
        words = [dict(text=w.word, start=w.start, end=w.end, probability=w.probability)
                 for segment in segments for w in segment.words]
        (run / 'asr-words.json').write_text(json.dumps(words, indent=2) + '\n', encoding='utf-8')
        print(run, flush=True)


if __name__ == '__main__':
    main()
