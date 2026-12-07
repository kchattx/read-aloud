from contextlib import contextmanager
from io import BytesIO
from subprocess import PIPE, Popen
import sys
from threading import Event, Thread, current_thread
from urllib.parse import parse_qs, urlsplit
import wave

import pytest
from playwright.sync_api import expect
from werkzeug.security import generate_password_hash
from werkzeug.serving import make_server


@pytest.fixture
def browser_context_args(playwright):
    return playwright.devices["Pixel 7"]


@pytest.fixture
def running_library(tmp_path):
    @contextmanager
    def serve(**config):
        from read_along import create_app

        app = create_app({
            "DATABASE": tmp_path / "library.sqlite3",
            "SECRET_KEY": "test-only-signing-key",
            "OWNER_PASSWORD_HASH": generate_password_hash("owner-test-password"),
            "SESSION_COOKIE_SECURE": False,
            **config,
        })
        server = make_server("127.0.0.1", 0, app)
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()
            server.server_close()

    return serve


def sign_in(page, url):
    page.goto(f"{url}/login")
    page.get_by_label("Password").fill("owner-test-password")
    page.get_by_role("button", name="Sign in").click()


def synthetic_wav(text):
    assert text == "A Reading to narrate."
    buffer = BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        audio.writeframes(b"\0\0" * 80000)
    return buffer.getvalue()


def check_narration_outcome(page, message):
    for _ in range(10):
        check = page.get_by_role("link", name="Check narration status")
        if not check.count():
            break
        check.click()
    expect(page.get_by_role("status")).to_have_text(message)


def test_owner_can_restore_playable_reading_from_trash(page, running_library):
    now = 1_800_000_000
    config = {"TRASH_CLOCK": lambda: now}
    with running_library(
        NARRATION_SYNTHESIZER=synthetic_wav,
        NARRATION_TRANSCRIBER=lambda _: "A Reading to narrate.",
        NARRATION_ALIGNER=lambda *_: [(0, 1), (1, 2), (2, 3), (3, 4)],
        **config,
    ) as url:
        sign_in(page, url)
        page.get_by_label("Reading text").fill("A Reading to narrate.")
        page.get_by_role("button", name="Save Reading").click()
        path = urlsplit(page.url).path
        page.get_by_role("button", name="Request narration").click()
        check_narration_outcome(page, "Narration available.")
        audio = page.get_by_label("Playable audio")
        expect(audio).to_have_js_property("duration", 10)
        with page.expect_response(lambda response: response.request.method == "POST") as saved:
            audio.evaluate("audio => audio.currentTime = 6")
        assert saved.value.ok
        progress_form = {k: v[0] for k, v in parse_qs(saved.value.request.post_data).items()}
        expect(page.get_by_role("button", name="A Reading to narrate.", exact=True)).to_be_visible()
        timings = page.request.get(f"{url}{path}/timings").json()
        assert timings["status"] == "verified"
        page.get_by_role("button", name="Move to Trash").click()
        expect(page.get_by_role("link", name="A Reading to narrate.")).to_have_count(0)
        page.get_by_role("link", name="Trash", exact=True).click()
        expect(page.get_by_text("A Reading to narrate.")).to_be_visible()
        for suffix in ("", "/audio.wav", "/timings"):
            assert page.request.get(f"{url}{path}{suffix}").status == 404
        assert page.request.post(f"{url}{path}/progress", form={**progress_form, "sequence": "2", "position": "3"}).status == 404
        for action in ("trash", "restore"):
            assert page.request.post(f"{url}{path}/{action}").status == 400
        assert page.request.post(f"{url}{path}/narration", form=progress_form).status == 404

    page.context.clear_cookies()
    with running_library(**config) as url:
        for action in ("trash", "restore"):
            assert page.request.post(f"{url}{path}/{action}").status == 403
        assert page.request.get(f"{url}/trash", max_redirects=0).status == 302
        sign_in(page, url)
        page.get_by_role("link", name="Trash", exact=True).click()
        page.get_by_role("button", name="Restore").click()
        assert page.url == f"{url}{path}"
        expect(page.get_by_text("A Reading to narrate.")).to_be_visible()
        expect(page.get_by_label("Playable audio")).to_have_js_property("currentTime", 6)
        assert page.request.get(f"{url}{path}/audio.wav").body() == synthetic_wav("A Reading to narrate.")
        assert page.request.get(f"{url}{path}/timings").json() == timings
        now += 29 * 86400
        page.get_by_role("button", name="Move to Trash").click()
        now += 86400  # The original window has expired; the second is still open.
        page.get_by_role("link", name="Trash", exact=True).click()
        page.get_by_role("button", name="Restore").click()
        assert page.url == f"{url}{path}"


def test_late_narration_cannot_publish_after_restore(page, running_library):
    started = Event()
    release = Event()
    attempts = []

    def delayed_synthesis(text):
        attempts.append(current_thread())
        if len(attempts) == 1:
            started.set()
            assert release.wait(15)
        return synthetic_wav(text)

    with running_library(NARRATION_SYNTHESIZER=delayed_synthesis) as url:
        sign_in(page, url)
        page.get_by_label("Reading text").fill("A Reading to narrate.")
        page.get_by_role("button", name="Save Reading").click()
        page.get_by_role("button", name="Request narration").click()
        assert started.wait(5)
        try:
            expect(page.get_by_role("status")).to_have_text("Narration pending.")
            page.get_by_role("button", name="Move to Trash").click(timeout=5000)
            page.get_by_role("link", name="Trash", exact=True).click()
            page.get_by_role("button", name="Restore").click()
            expect(page.get_by_role("status")).to_have_text("Narration interrupted.")
        finally:
            release.set()
            attempts[0].join(5)
        assert not attempts[0].is_alive()
        page.reload()
        expect(page.get_by_role("status")).to_have_text("Narration interrupted.")
        assert page.request.get(f"{page.url}/audio.wav").status == 404
        page.get_by_role("button", name="Try again").click()
        check_narration_outcome(page, "Narration available.")
        assert len(attempts) == 2


def test_owner_can_play_and_seek_playable_audio(page, running_library):
    with running_library(NARRATION_SYNTHESIZER=synthetic_wav) as url:
        sign_in(page, url)
        page.get_by_label("Reading text").fill("A Reading to narrate.")
        page.get_by_role("button", name="Save Reading").click()
        expect(page.get_by_label("Playable audio")).to_have_count(0)
        page.get_by_role("button", name="Request narration").click()
        check_narration_outcome(page, "Narration available.")
        audio = page.get_by_label("Playable audio")
        assert audio.evaluate("audio => audio.controls")
        audio.evaluate("audio => audio.play()")
        assert not audio.evaluate("audio => audio.paused")
        audio.evaluate("audio => audio.pause()")
        assert audio.evaluate("audio => audio.paused")
        audio.evaluate("audio => audio.currentTime = 6")
        expect(audio).to_have_js_property("seeking", False)
        assert audio.evaluate("audio => audio.currentTime") == 6
        media_url = audio.evaluate("audio => audio.src")
        response = page.request.get(media_url, headers={"Range": "bytes=0-15"})
        assert response.status == 206
        assert response.body().startswith(b"RIFF")

    with running_library() as url:
        sign_in(page, url)
        page.get_by_role("link", name="A Reading to narrate.").click()
        expect(page.get_by_role("status")).to_have_text("Narration available.")
        media_url = page.get_by_label("Playable audio").evaluate("audio => audio.src")
        assert page.request.get(media_url).ok
        narration_url = f"{page.url}/narration"
        page.get_by_role("link", name="Back to Library").click()
        page.get_by_role("button", name="Sign out").click()
        assert page.request.get(media_url, max_redirects=0).status == 302
        assert page.request.post(narration_url).status == 403


def test_resume_position_survives_restart(page, running_library):
    with running_library(NARRATION_SYNTHESIZER=synthetic_wav) as url:
        sign_in(page, url)
        page.get_by_label("Reading text").fill("A Reading to narrate.")
        page.get_by_role("button", name="Save Reading").click()
        page.get_by_role("button", name="Request narration").click()
        check_narration_outcome(page, "Narration available.")
        audio = page.get_by_label("Playable audio")
        expect(audio).to_have_js_property("duration", 10)
        with page.expect_response(lambda response: response.request.method == "POST", timeout=3000) as saved:
            audio.evaluate("audio => audio.currentTime = 6")
        assert saved.value.ok
        progress_path = urlsplit(saved.value.url).path
        form = {key: values[0] for key, values in parse_qs(saved.value.request.post_data).items()}
        assert page.request.post(saved.value.url, form={"position": "2"}).status == 400
        page.get_by_role("link", name="Back to Library").click()
        page.get_by_role("button", name="Sign out").click()

    with running_library(AGENT_TOKEN="test-agent-token") as url:
        for headers in ({}, {"Authorization": "Bearer test-agent-token"}):
            reading_response = page.request.get(
                f"{url}{progress_path.removesuffix('/progress')}", headers=headers, max_redirects=0,
            )
            assert reading_response.status == 302
            assert reading_response.headers["location"] == "/login"
            assert page.request.post(
                f"{url}{progress_path}", headers=headers, form={**form, "position": "2"},
            ).status == 403
        sign_in(page, url)
        page.get_by_role("link", name="A Reading to narrate.").click()
        audio = page.get_by_label("Playable audio")
        expect(audio).to_have_js_property("currentTime", 6)
        assert audio.evaluate("audio => audio.paused")
        audio.evaluate("audio => audio.play()")
        assert 6 <= audio.evaluate("audio => audio.currentTime") < 10


def test_delayed_same_player_claim_cannot_undo_backward_seek(page, running_library):
    with running_library(NARRATION_SYNTHESIZER=synthetic_wav) as url:
        sign_in(page, url)
        page.get_by_label("Reading text").fill("A Reading to narrate.")
        page.get_by_role("button", name="Save Reading").click()
        page.get_by_role("button", name="Request narration").click()
        check_narration_outcome(page, "Narration available.")
        audio = page.get_by_label("Playable audio")
        expect(audio).to_have_js_property("duration", 10)
        progress_url = f"{page.url}/progress"
        delayed = []
        page.route(progress_url, lambda route: delayed.append(route))
        with page.expect_request(progress_url):
            audio.evaluate("audio => audio.currentTime = 8")
        expect(audio).to_have_js_property("seeking", False)
        with page.expect_response(progress_url):
            page.route(progress_url, lambda route: route.continue_())
            audio.evaluate("audio => audio.currentTime = 2")
        with page.expect_response(progress_url):
            delayed[0].continue_()
        page.reload()
        expect(audio).to_have_js_property("currentTime", 2)


def test_resume_position_orders_devices_by_server_arrival_despite_clock_skew(page, new_context, running_library):
    with running_library(NARRATION_SYNTHESIZER=synthetic_wav) as url:
        sign_in(page, url)
        page.get_by_label("Reading text").fill("A Reading to narrate.")
        page.get_by_role("button", name="Save Reading").click()
        page.get_by_role("button", name="Request narration").click()
        check_narration_outcome(page, "Narration available.")
        reading_url = page.url
        other_context = new_context()
        other_context.add_init_script("Object.defineProperty(performance, 'timeOrigin', { value: 1 })")
        other = other_context.new_page()
        sign_in(other, url)

        for device, position in ((page, 8), (other, 2)):
            device.goto(reading_url)
            audio = device.get_by_label("Playable audio")
            expect(audio).to_have_js_property("duration", 10)
            with device.expect_response(f"{reading_url}/progress"):
                audio.evaluate("(audio, position) => audio.currentTime = position", position)

        page.reload()
        expect(page.get_by_label("Playable audio")).to_have_js_property("currentTime", 2)


def test_pending_narration_can_fail_without_losing_original_reading(page, running_library):
    release = Event()

    def fail(_text):
        release.wait(10)
        raise RuntimeError("synthesis unavailable")

    with running_library(NARRATION_SYNTHESIZER=fail) as url:
        sign_in(page, url)
        original = "Original café text.\n\nKeep this paragraph."
        page.get_by_label("Reading text").fill(original)
        page.get_by_role("button", name="Save Reading").click()
        assert page.request.post(f"{page.url}/narration").status == 400
        try:
            page.get_by_role("button", name="Request narration").click()
            expect(page.get_by_role("status")).to_have_text("Narration pending.")
            assert page.request.get(f"{page.url}/audio.wav").status == 404
        finally:
            release.set()
        check_narration_outcome(page, "Narration failed. Retry is unavailable.")
        assert page.get_by_role("article").text_content() == original
        expect(page.get_by_label("Playable audio")).to_have_count(0)
        expect(page.get_by_role("button", name="Request narration")).to_have_count(0)


def test_owner_can_reopen_original_text_after_restart(page, running_library):
    text = "\n  A café costs $12.\n\n<Keep this wording> & spacing.  \n"
    with running_library() as url:
        sign_in(page, url)
        page.get_by_label("Reading text").fill(text)
        page.get_by_role("button", name="Save Reading").click()
        expect(page.get_by_role("article")).to_be_visible()

    with running_library() as url:
        sign_in(page, url)
        page.get_by_role("link", name="A café costs $12.", exact=False).click()
        reading = page.get_by_role("article")
        expect(reading).to_be_visible()
        expect(page.get_by_role("link", name="Source page")).to_have_count(0)
        assert reading.text_content() == text


def test_restart_marks_stranded_narration_interrupted_without_retry(page, running_library, tmp_path):
    finish_retry = Event()
    finish_verification = Event()
    retry_started = Event()
    verification_started = Event()
    original = "A Reading to narrate."
    source = "https://example.invalid/original"

    requests = []

    def synthesize(text):
        requests.append(text)
        retry_started.set()
        finish_retry.wait(20)
        return synthetic_wav(text)

    def transcribe(_audio):
        verification_started.set()
        finish_verification.wait(20)
        return original

    # A real process exit strands the pending row without running worker cleanup.
    with Popen([sys.executable, '-u', '-c', '''
from threading import Event
import sys
from werkzeug.security import generate_password_hash
from werkzeug.serving import make_server
from read_along import create_app

def synthesize(text):
    Event().wait()

app = create_app({"DATABASE": sys.argv[1], "SECRET_KEY": "test-only-signing-key",
                  "OWNER_PASSWORD_HASH": generate_password_hash("owner-test-password"),
                  "SESSION_COOKIE_SECURE": False, "NARRATION_SYNTHESIZER": synthesize})
server = make_server("127.0.0.1", 0, app)
print(server.server_port)
server.serve_forever()
''', str(tmp_path / 'library.sqlite3')], stdout=PIPE, text=True) as worker:
        try:
            url = f"http://127.0.0.1:{int(worker.stdout.readline())}"
            sign_in(page, url)
            page.get_by_label("Reading text").fill(original)
            page.get_by_label("Source link").fill(source)
            page.get_by_role("button", name="Save Reading").click()
            reading_path = urlsplit(page.url).path
            page.get_by_role("button", name="Request narration").click()
            expect(page.get_by_role("status")).to_have_text("Narration pending.")
            with running_library() as concurrent_url:
                page.goto(f"{concurrent_url}{reading_path}")
                expect(page.get_by_role("status")).to_have_text("Narration pending.")
            page.context.clear_cookies()
        finally:
            worker.kill()
            worker.wait(timeout=5)

    try:
        with running_library(NARRATION_SYNTHESIZER=synthesize, NARRATION_TRANSCRIBER=transcribe,
                             AGENT_TOKEN="test-agent-token") as url:
            for headers in ({}, {"Authorization": "Bearer test-agent-token"}):
                assert page.request.post(f"{url}{reading_path}/narration", headers=headers,
                                         form={"retry": "1"}).status == 403
            sign_in(page, url)
            page.get_by_role("link", name=original).click()
            expect(page.get_by_role("status")).to_have_text("Narration interrupted.")
            expect(page.get_by_role("article")).to_have_text(original)
            expect(page.get_by_role("link", name="Source page")).to_have_attribute("href", source)
            expect(page.get_by_role("button", name="Try again")).to_be_visible()
            assert requests == []
            endpoint = f"{page.url}/narration"
            assert page.request.post(endpoint, form={"retry": "1"}).status == 400
            with page.expect_request(lambda request: request.url == endpoint) as submitted:
                page.get_by_role("button", name="Try again").click()
            assert retry_started.wait(3)
            form = {key: values[0] for key, values in parse_qs(submitted.value.post_data).items()}
            assert page.request.post(endpoint, form=form, max_redirects=0).status == 303
            with running_library() as concurrent_url:
                page.goto(f"{concurrent_url}{reading_path}")
                expect(page.get_by_role("status")).to_have_text("Narration pending.")
            page.goto(endpoint.removesuffix('/narration'))
            page.get_by_role("link", name="Check narration status").click()
            expect(page.get_by_role("status")).to_have_text("Narration pending.")
            finish_retry.set()
            assert verification_started.wait(3)
            check_narration_outcome(page, "Narration available.")
            audio = page.get_by_label("Playable audio")
            expect(audio).to_have_js_property("duration", 10)
            expect(page.get_by_text("Verification is incomplete.")).to_be_visible()
            assert requests == [original]
    finally:
        finish_retry.set()
        finish_verification.set()


def test_owner_can_save_a_source_link_as_a_reference(page, running_library):
    with running_library() as url:
        sign_in(page, url)
        source = "https://example.invalid/original?chapter=1&section=2"
        requests = []
        page.on("request", lambda request: requests.append(request.url))
        page.get_by_label("Reading text").fill("An excerpt from chapter one.")
        page.get_by_label("Source link").fill(source)
        page.get_by_role("button", name="Save Reading").click()
        page.get_by_role("link", name="Back to Library").click()
        page.get_by_role("link", name="An excerpt from chapter one.").click()
        expect(page.get_by_role("link", name="Source page")).to_have_attribute("href", source)
        expect(page.get_by_role("article")).to_have_text("An excerpt from chapter one.")
        assert all(request.startswith(f"{url}/") for request in requests)


def test_anonymous_requests_cannot_access_private_readings(page, running_library):
    with running_library() as url:
        sign_in(page, url)
        text = "Private Reading contents"
        page.get_by_label("Reading text").fill(text)
        page.get_by_role("button", name="Save Reading").click()
        expect(page.get_by_role("article")).to_have_text(text)
        reading_url = page.url
        page.get_by_role("link", name="Back to Library").click()
        page.get_by_role("button", name="Sign out").click()
        for private_url in (f"{url}/", reading_url):
            response = page.request.get(private_url, max_redirects=0)
            assert response.status == 302
            assert response.headers["location"] == "/login"
            assert text not in response.text()
        assert page.request.post(f"{url}/", form={"original_text": text}).status == 403
