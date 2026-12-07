import base64
import json
import wave
from io import BytesIO

import pytest
from playwright.sync_api import expect

from read_along.speechify import Speechify
from test_library import browser_context_args, check_narration_outcome, running_library, save_text_document, sign_in


def event(kind, **payload):
    return [f'event: speech.{kind}\r\n'.encode(),
            f'data: {json.dumps(payload)}\r\n'.encode(), b'\r\n']


def audio(frames):
    return base64.b64encode(b'\x01\x00' * frames).decode()


def word(start, end, begin_ms, end_ms):
    return dict(type='word', start=start, end=end, start_time=begin_ms, end_time=end_ms)


def test_completed_stream_uses_late_marks_and_actual_pcm_duration():
    def stream(text):
        if text == '$12.':
            return [*event('chunk', audio=audio(2400)),
                    *event('chunk', speech_marks=[word(0, 3, 0, 40), word(0, 3, 45, 90)]),
                    *event('done', audio_duration_ms=110)]
        assert text == 'Then.'
        return [*event('chunk', audio=audio(2400), speech_marks=[word(0, 4, 10, 90)]),
                *event('done', audio_duration_ms=100)]

    result = Speechify(stream, byte_limit=5)('$12. Then.')
    with wave.open(BytesIO(result.audio)) as wav:
        assert wav.getframerate() == 24000
        assert wav.readframes(4800) == b'\x01\x00' * 4800
    assert result.intervals == [(0, .09), (.11, .19)]


@pytest.mark.parametrize('outcome', ['verified', 'missing', 'outside', 'overlap', 'error', 'eof'])
def test_owner_narration_with_streamed_marks(page, running_library, outcome):
    original = 'Élodie paid $12. Then left.'
    marks = [word(0, 6, 0, 100), word(7, 11, 100, 200), word(12, 15, 200, 500),
             word(17, 21, 600, 750), word(22, 26, 800, 950)]
    if outcome == 'missing':
        del marks[1]
    elif outcome == 'outside':
        marks[-1]['end_time'] = 1001
    elif outcome == 'overlap':
        marks[-1]['start_time'] = 700

    def stream(text):
        assert text == original
        yield from event('chunk', audio=audio(24000), speech_marks=marks[:-1])
        yield from event('chunk', speech_marks=marks[-1:])
        if outcome == 'error':
            yield from event('error', error={'code': 'upstream_failure'})
        elif outcome != 'eof':
            yield from event('done', audio_duration_ms=1000)

    def transcribe(_audio):
        return 'Élodie paid twelve dollars. Then left.'

    with running_library(NARRATION_SYNTHESIZER=Speechify(stream),
                         NARRATION_TRANSCRIBER=transcribe) as url:
        sign_in(page, url)
        save_text_document(page, original)
        page.get_by_role('button', name='Request narration').click()
        if outcome in ('error', 'eof'):
            check_narration_outcome(page, 'Narration failed. Retry is unavailable.')
            assert page.request.get(f'{page.url}/audio.wav').status == 404
        else:
            check_narration_outcome(page, 'Narration available.')
            expect(page.get_by_label('Playable audio')).to_be_visible()
            if outcome == 'verified':
                expect(page.get_by_role('button', name='Then left.')).to_be_visible()
                player = page.get_by_label('Playable audio')
                player.evaluate("""audio => audio.addEventListener('seeking', () => {
                    audio.dataset.seekTime = audio.currentTime;
                }, {once: true})""")
                page.get_by_role('button', name='Then left.').tap()
                expect(player).to_have_attribute('data-seek-time', '0.6')
            else:
                expect(page.get_by_text('Word timings are unusable.', exact=False)).to_be_visible()
                expect(page.get_by_role('button', name='Then left.')).to_have_count(0)
        assert page.get_by_role('article').text_content() == original
def test_cancellation_closes_open_stream_without_reading_remaining_events():
    cancelled = False
    closed = False

    def stream(_text):
        nonlocal cancelled, closed
        try:
            yield b': heartbeat\n'
            cancelled = True
            yield b': heartbeat\n'
            pytest.fail('Read another line after cancellation')
        finally:
            closed = True

    assert Speechify(stream)('Read this.', cancelled=lambda: cancelled) is None
    assert closed
