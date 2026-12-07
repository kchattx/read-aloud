from pathlib import Path
from threading import Event

import pytest
from playwright.sync_api import expect

from test_library import browser_context_args, running_library, sign_in, synthetic_wav


FIRST_SENTENCE = "Mr. Lee paid $12 and $20."
ORIGINAL = FIRST_SENTENCE + "\n\n  Then left."
TRANSCRIPT = "Mister Lee paid twelve dollars and twenty dollars. Then left."
TIMINGS = [(0.5, 1), (1, 1.5), (1.5, 2), (2, 3), (3, 3.5), (3.5, 4), (4, 5), (5, 6)]


def open_narrated_reading(page, url):
    sign_in(page, url)
    page.get_by_label("Reading text").fill(ORIGINAL)
    page.get_by_role("button", name="Save Reading").click()
    page.get_by_role("button", name="Request narration").click()


def synthesis(_text):
    return synthetic_wav("A Reading to narrate.")


def save_upload(page, url, name, text):
    sign_in(page, url)
    page.get_by_label("Document").set_input_files({
        "name": name, "mimeType": "text/plain", "buffer": text.encode("utf-8"),
    })
    page.get_by_role("button", name="Preview document").click()
    page.get_by_role("button", name="Save document").click()


def test_verified_markdown_preserves_formatting_while_highlighting_and_seeking(page, running_library):
    destination = "https://example.com/" + "x" * 10_000

    def narrate(text):
        assert text == "A bold word.\nThen leave.\n"
        return synthesis(text)

    with running_library(NARRATION_SYNTHESIZER=narrate,
                         NARRATION_TRANSCRIBER=lambda _: "A bold word. Then leave.",
                         NARRATION_ALIGNER=lambda *_: [(i, i + 1) for i in range(5)]) as url:
        save_upload(page, url, "reading.md", f"## A **bold** word.\n\nThen [leave]({destination}).")
        page.get_by_role("button", name="Request narration").click()
        page.wait_for_function("async () => (await fetch(location.pathname + '/audio.wav')).status === 200", timeout=5000)
        page.reload()
        expect(page.get_by_text("Verified read-along is available.")).to_be_visible()
        heading = page.get_by_role("heading", name="A bold word.")
        expect(heading.locator("strong")).to_have_text("bold")
        expect(page.get_by_role("link", name="leave")).to_have_attribute("href", destination)
        audio = page.get_by_label("Playable audio")
        audio.evaluate("audio => audio.currentTime = 1.5")
        expect(heading.get_by_text("bold", exact=True)).to_have_attribute("aria-current", "true")
        page.get_by_role("button", name="Then leave.", exact=True).tap()
        expect(page.get_by_text("Then", exact=True)).to_have_attribute("aria-current", "true")
        assert 3 <= audio.evaluate("audio => audio.currentTime") < 4


@pytest.mark.parametrize("size", [10_000, 10_001])
def test_narration_limit_counts_unicode_and_whitespace(page, running_library, size):
    text = "𐐀 " * 4_999 + "𐐀" + " " * (size - 9_999)
    calls = []

    def narrate(spoken):
        calls.append(spoken)
        return synthesis(spoken)

    with running_library(NARRATION_SYNTHESIZER=narrate) as url:
        save_upload(page, url, "reading.txt", text)
        assert page.locator("article").text_content() == text
        button = page.get_by_role("button", name="Request narration")
        if size == 10_000:
            button.click()
            page.wait_for_function("async () => (await fetch(location.pathname + '/audio.wav')).status === 200")
            assert calls == [text]
        else:
            token = page.locator('input[name="csrf_token"]').last.input_value()
            response = page.request.post(f"{page.url}/narration", form={"csrf_token": token}, max_redirects=0)
            assert response.status == 422
            assert "10,000" in response.text()
            expect(page.get_by_text("Narration unavailable", exact=False)).to_contain_text("10,000")
            expect(button).to_have_count(0)
            assert page.request.get(f"{page.url}/audio.wav").status == 404
            assert calls == []


def test_owner_can_download_unverified_playable_audio(page, running_library):
    with running_library(NARRATION_SYNTHESIZER=synthesis) as url:
        open_narrated_reading(page, url)
        page.wait_for_function("async () => (await fetch(location.pathname + '/audio.wav')).ok")
        page.reload()
        expect(page.get_by_text("Verification is incomplete.", exact=True)).to_be_visible()
        playback_url = page.get_by_label("Playable audio").evaluate("audio => audio.src")
        playback = page.request.get(playback_url)
        assert playback.ok

        with page.expect_download() as download_info:
            page.get_by_role("link", name="Download Playable audio").click()
        download = download_info.value
        assert download.suggested_filename.endswith(".wav")
        assert Path(download.path()).read_bytes() == playback.body() == synthesis(ORIGINAL)

        page.get_by_role("link", name="Back to Library").click()
        page.get_by_role("button", name="Sign out").click()
        response = page.request.get(download.url, max_redirects=0)
        assert response.status == 302
        assert response.headers["location"] == "/login"


def test_sentence_tap_takes_over_resume_position(page, new_context, running_library):
    with running_library(NARRATION_SYNTHESIZER=synthesis,
                         NARRATION_TRANSCRIBER=lambda _: TRANSCRIPT,
                         NARRATION_ALIGNER=lambda *_: TIMINGS) as url:
        open_narrated_reading(page, url)
        reading_url = page.url
        progress_url = f"{reading_url}/progress"
        page.wait_for_function("async () => (await fetch(location.pathname + '/audio.wav')).ok")
        page.reload()
        first = page.get_by_label("Playable audio")
        expect(first).to_have_js_property("duration", 10)
        other = new_context().new_page()
        sign_in(other, url)
        with page.expect_response(progress_url):
            first.evaluate("audio => audio.currentTime = 6")
        with page.expect_response(progress_url):
            first.evaluate("audio => audio.play()")

        other.goto(reading_url)
        second = other.get_by_label("Playable audio")
        expect(second).to_have_js_property("duration", 10)
        assert 6 <= second.evaluate("audio => audio.currentTime") < 7

        # The passive restore must leave the first player's saves in control.
        with page.expect_response(progress_url, timeout=3000):
            first.evaluate("audio => audio.pause()")
        position = first.evaluate("audio => audio.currentTime")
        other.reload()
        expect(second).to_have_js_property("currentTime", position)
        with page.expect_response(progress_url):
            first.evaluate("audio => audio.play()")

        with other.expect_response(progress_url):
            other.get_by_role("button", name="Then left.").tap()
        assert not second.evaluate("audio => audio.paused")
        assert not first.evaluate("audio => audio.paused")
        with other.expect_response(progress_url, timeout=3000):
            second.evaluate("audio => audio.pause()")
        with page.expect_response(progress_url, timeout=3000):
            first.evaluate("audio => audio.pause()")
        other.reload()
        expect(second).to_have_js_property("duration", 10)
        assert 4 <= second.evaluate("audio => audio.currentTime") < 5


def test_verified_read_along_unlocks_only_after_both_checks(page, running_library):
    transcribe = Event()
    align = Event()
    aligning = Event()

    def independent_transcript(audio):
        assert audio == synthesis(None)
        assert transcribe.wait(10)
        return TRANSCRIPT

    def alignment(audio, original):
        assert audio == synthesis(None) and original == ORIGINAL
        aligning.set()
        assert align.wait(10)
        return TIMINGS

    with running_library(NARRATION_SYNTHESIZER=synthesis,
                         NARRATION_TRANSCRIBER=independent_transcript,
                         NARRATION_ALIGNER=alignment, AGENT_TOKEN="agent-test") as url:
        try:
            open_narrated_reading(page, url)
            page.wait_for_function("async () => (await fetch(location.pathname + '/audio.wav')).ok")
            page.reload()
            expect(page.get_by_text("Verification is incomplete.")).to_be_visible()
            expect(page.get_by_role("button", name="Then left.")).to_have_count(0)
            transcribe.set()
            assert aligning.wait(5)
            page.reload()
            expect(page.get_by_role("button", name="Then left.")).to_have_count(0)
            audio = page.get_by_label("Playable audio")
            audio.evaluate("audio => audio.play()")
            align.set()
            expect(page.get_by_role("button", name="Then left.")).to_be_visible()
            expect(page.get_by_role("button", name=FIRST_SENTENCE, exact=True)).to_be_visible()
            assert page.get_by_role("article").text_content() == ORIGINAL
            audio.evaluate("audio => audio.pause()")
            audio.evaluate("""audio => audio.addEventListener('deliberate-seek', () => {
                audio.seekObservation = [audio.currentTime, audio.paused];
            }, { once: true })""")
            page.get_by_role("button", name="Then left.").tap()
            assert audio.evaluate("audio => audio.seekObservation") == [4, True]
            assert not audio.evaluate("audio => audio.paused")
            expect(page.get_by_text("Then", exact=True)).to_have_attribute("aria-current", "true")
            audio.evaluate("audio => audio.currentTime = 2.5")
            expect(page.get_by_text("$12", exact=True)).to_have_attribute("aria-current", "true")
            expect(page.get_by_role("button", name="Follow current sentence")).to_be_hidden()
            page.mouse.wheel(0, 100)
            follow = page.get_by_role("button", name="Follow current sentence")
            expect(follow).to_be_visible()
            page.get_by_role("button", name=FIRST_SENTENCE, exact=True).tap()
            expect(follow).to_be_hidden()
            expect(page.get_by_text("Mr", exact=True)).to_have_attribute("aria-current", "true")
            page.mouse.wheel(0, 100)
            expect(follow).to_be_visible()
            follow.tap()
            expect(follow).to_be_hidden()
            timing_url = f"{page.url}/timings"
            assert page.request.get(timing_url).ok
            page.get_by_role("link", name="Back to Library").click()
            page.get_by_role("button", name="Sign out").click()
            for headers in ({}, {"Authorization": "Bearer agent-test"}):
                assert page.request.get(timing_url, headers=headers, max_redirects=0).status == 302
        finally:
            transcribe.set()
            align.set()


@pytest.mark.parametrize(("outcome", "message"), [
    ("incomplete", "Verification is incomplete."),
    ("discrepancy", "Possible wording discrepancy."),
    ("missing", "Word timings are unusable."),
    ("overlap", "Word timings are unusable."),
    ("outside", "Word timings are unusable."),
])
def test_failed_checks_leave_basic_playback(page, running_library, outcome, message):
    def transcribe(_audio):
        if outcome == "incomplete":
            raise RuntimeError("recognizer unavailable")
        if outcome == "discrepancy":
            return TRANSCRIPT.replace("twenty", "thirty")
        return TRANSCRIPT

    def align(_audio, _original):
        return {
            "missing": TIMINGS[:-1],
            "overlap": [(0.5, 1.25), *TIMINGS[1:]],
            "outside": [*TIMINGS[:-1], (5, 11)],
        }[outcome]

    with running_library(NARRATION_SYNTHESIZER=synthesis, NARRATION_TRANSCRIBER=transcribe,
                         NARRATION_ALIGNER=align) as url:
        open_narrated_reading(page, url)
        page.wait_for_function("""async () => {
            const response = await fetch(location.pathname + '/timings');
            return response.ok && !(await response.json()).checking;
        }""")
        page.reload()
        expect(page.get_by_text(message, exact=False)).to_be_visible()
        expect(page.get_by_role("button", name="Then left.")).to_have_count(0)
        assert page.get_by_role("article").text_content() == ORIGINAL
        audio = page.get_by_label("Playable audio")
        audio.evaluate("audio => audio.play()")
        assert not audio.evaluate("audio => audio.paused")
