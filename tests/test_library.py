from contextlib import closing, contextmanager
from io import BytesIO
import sqlite3
from subprocess import PIPE, Popen
import sys
from threading import Event, Thread, current_thread
from time import monotonic, sleep
from urllib.parse import parse_qs, urlsplit
import wave
from zipfile import ZipFile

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


def save_text_document(page, text, *, name="reading.txt"):
    page.get_by_label("Document").set_input_files({
        "name": name, "mimeType": "text/plain", "buffer": text.encode("utf-8"),
    })
    page.get_by_role("button", name="Preview document").click()
    page.get_by_role("button", name="Save document").click()


def test_owner_previews_and_saves_markdown_on_mobile(page, running_library):
    original = b"# A document\n\nAn **important** word.\n\n<script>not executable</script>\n"
    with running_library(NARRATION_SYNTHESIZER=synthetic_wav) as url:
        sign_in(page, url)
        page.get_by_label("Document").set_input_files({
            "name": "notes.md", "mimeType": "text/markdown", "buffer": original,
        })
        page.get_by_role("button", name="Preview document").click()
        article = page.locator("article")
        expect(article.get_by_role("heading", name="A document")).to_be_visible()
        expect(article.locator("strong")).to_have_text("important")
        expect(article.locator("script")).to_have_count(0)
        preview = article.inner_html()
        preview_url = page.url
        page.get_by_role("button", name="Save document").click()
        saved_url = page.url
        expect(page.get_by_role("button", name="Request narration")).to_be_visible()
        expect(page.get_by_label("Playable audio")).to_have_count(0)
        assert article.inner_html() == preview
        page.goto(preview_url)
        assert page.url == saved_url
        page.get_by_role("link", name="Back to Library").click()
        page.get_by_role("link", name="# A document", exact=False).click()
        assert article.inner_html() == preview
        with page.expect_download() as download:
            page.get_by_role("link", name="Download original").click()
        assert download.value.suggested_filename == "notes.md"
        assert download.value.path().read_bytes() == original
        page.get_by_role("link", name="Back to Library").click()
        page.get_by_role("button", name="Sign out").click()
        assert page.request.get(download.value.url, max_redirects=0).status == 302


def docx_bytes(body, *, content_types=True, relationship_target="word/document.xml", **parts):
    namespace = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        if content_types:
            archive.writestr("[Content_Types].xml", '''
                <Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
                  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
                  <Default Extension="xml" ContentType="application/xml"/>
                  <Default Extension="bin" ContentType="application/octet-stream"/>
                  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
                </Types>''')
        if relationship_target is not None:
            archive.writestr("_rels/.rels", f'''
                <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
                  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="{relationship_target}"/>
                </Relationships>''')
        archive.writestr("word/document.xml", f'<w:document xmlns:w="{namespace}"><w:body>{body}</w:body></w:document>')
        for name, xml in parts.items():
            archive.writestr(f"word/{name}.xml", xml.replace("WORD_NAMESPACE", namespace))
    return buffer.getvalue()


def test_owner_imports_docx_in_body_order_and_downloads_original(page, running_library):
    original = docx_bytes('''
        <w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>Chapter</w:t></w:r></w:p>
        <w:p><w:r><w:t xml:space="preserve">A *literal* </w:t></w:r>
          <w:r><w:rPr><w:b/></w:rPr><w:t>bold</w:t></w:r>
          <w:r><w:t xml:space="preserve"> and </w:t></w:r>
          <w:r><w:rPr><w:i/></w:rPr><w:t>italic</w:t></w:r>
          <w:r><w:drawing><w:txbxContent><w:p><w:r><w:t>Image text</w:t></w:r></w:p></w:txbxContent></w:drawing></w:r>
        </w:p>
        <w:p><w:pPr><w:numPr><w:numId w:val="1"/></w:numPr></w:pPr><w:r><w:t>First</w:t></w:r></w:p>
        <w:p><w:pPr><w:numPr><w:numId w:val="1"/></w:numPr></w:pPr><w:r><w:t>Second</w:t></w:r></w:p>
        <w:p><w:r><w:t>Last paragraph.</w:t></w:r></w:p>''',
        numbering='''<w:numbering xmlns:w="WORD_NAMESPACE">
          <w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:start w:val="3"/><w:numFmt w:val="decimal"/></w:lvl></w:abstractNum>
          <w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>''',
        header1='<w:hdr xmlns:w="WORD_NAMESPACE"><w:p><w:r><w:t>Header text</w:t></w:r></w:p></w:hdr>',
        footer1='<w:ftr xmlns:w="WORD_NAMESPACE"><w:p><w:r><w:t>Footer text</w:t></w:r></w:p></w:ftr>',
        comments='<w:comments xmlns:w="WORD_NAMESPACE"><w:comment><w:p><w:r><w:t>Comment text</w:t></w:r></w:p></w:comment></w:comments>',
    )
    with running_library() as url:
        sign_in(page, url)
        chooser = page.get_by_label("Document")
        assert ".docx" in chooser.get_attribute("accept").split(",")
        chooser.set_input_files({"name": "chapter.DOCX", "mimeType": "application/octet-stream", "buffer": original})
        page.get_by_role("button", name="Preview document").click()
        article = page.locator("article")
        expect(article.locator("h2")).to_have_text("Chapter")
        expect(article.locator("strong")).to_have_text("bold")
        expect(article.locator("em")).to_have_text("italic")
        expect(article.locator("ol")).to_have_attribute("start", "3")
        expect(article.locator("ol > li")).to_have_text(["First", "Second"])
        expect(article).to_have_text("Chapter A *literal* bold and italic First Second Last paragraph.")
        preview = article.inner_html()
        page.get_by_role("button", name="Save document").click()
        page.get_by_role("link", name="Back to Library").click()
        page.get_by_role("link", name="Chapter", exact=False).click()
        assert article.inner_html() == preview
        with page.expect_download() as download:
            page.get_by_role("link", name="Download original").click()
        assert download.value.suggested_filename == "chapter.DOCX"
        assert download.value.path().read_bytes() == original


def test_owner_can_cancel_and_deliberately_reimport_literal_text(page, running_library):
    original = b"  # Literal\n\n**not bold**\n"
    with running_library() as url:
        sign_in(page, url)

        def preview():
            page.get_by_label("Document").set_input_files({
                "name": "notes.txt", "mimeType": "text/plain", "buffer": original,
            })
            page.get_by_role("button", name="Preview document").click()
            assert page.locator("article").text_content() == original.decode()

        preview()
        cancelled = page.url
        page.get_by_role("button", name="Cancel", exact=True).click()
        expect(page.get_by_text("No saved Readings yet.")).to_be_visible()
        assert page.request.get(cancelled).status == 404

        preview()
        csrf = page.locator('input[name="csrf_token"]').last.input_value()
        preview_url = page.url
        page.get_by_role("button", name="Save document").click()
        first = page.url
        replay = page.request.post(preview_url, form={"action": "save", "csrf_token": csrf})
        assert replay.url == first
        page.get_by_role("link", name="Back to Library").click()
        expect(page.get_by_role("link", name="# Literal", exact=False)).to_have_count(1)
        preview()
        page.get_by_role("button", name="Save document").click()
        assert page.url != first
        page.get_by_role("link", name="Back to Library").click()
        expect(page.get_by_role("link", name="# Literal", exact=False)).to_have_count(2)


@pytest.mark.parametrize(("name", "content", "error"), [
    ("table.md", b"a | b\n-- | --\nc | d", "Markdown tables are not supported."),
    ("broken.txt", b"\xff", "The document must contain valid UTF-8 text."),
    ("blank.txt", b" \n", "The document is empty."),
    ("blank.md", b"---\n\n[reference]: https://example.com\n", "The document is empty."),
    *(("invalid-package.docx", docx_bytes('<w:p><w:r><w:t>Text</w:t></w:r></w:p>', **options),
       "The DOCX file is invalid or unreadable.") for options in (
        {"content_types": False}, {"relationship_target": None}, {"relationship_target": "word/missing.xml"},
    )),
    ("table.docx", docx_bytes('<w:p><w:r><w:t>Some text</w:t></w:r></w:p><w:tbl/>'),
     "DOCX tables are not supported."),
    ("broken.docx", b"not a zip", "The DOCX file is invalid or unreadable."),
    ("broken-xml.docx", docx_bytes('<w:p>'), "The DOCX file is invalid or unreadable."),
    ("blank.docx", docx_bytes('<w:p><w:r><w:t> </w:t></w:r></w:p>'), "The document is empty."),
    ("unsupported.pdf", b"text", "Choose a Markdown, TXT, or DOCX document."),
])
def test_invalid_uploads_create_no_reading(page, running_library, name, content, error):
    with running_library() as url:
        sign_in(page, url)
        page.get_by_label("Document").set_input_files({
            "name": name, "mimeType": "application/octet-stream", "buffer": content,
        })
        page.get_by_role("button", name="Preview document").click()
        expect(page.get_by_role("alert")).to_have_text(error)
        expect(page.get_by_text("No saved Readings yet.")).to_be_visible()


def test_upload_limit_counts_file_bytes_not_multipart_envelope(page, running_library, monkeypatch):
    from read_along import documents

    assert documents.MAX_UPLOAD_BYTES == 1_000_000_000
    monkeypatch.setattr(documents, "MAX_UPLOAD_BYTES", 10)
    with running_library() as url:
        sign_in(page, url)
        for content, message in [(b"12345678901", "An import may contain at most 1 GB"),
                                 (b"1234567890", "Document preview")]:
            page.get_by_label("Document").set_input_files({
                "name": "limit.txt", "mimeType": "text/plain", "buffer": content,
            })
            page.get_by_role("button", name="Preview document").click()
            expect(page.get_by_text(message, exact=False)).to_be_visible()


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
        save_text_document(page, "A Reading to narrate.")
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


@pytest.mark.parametrize("restart_at_deadline", [False, True])
def test_uploaded_reading_and_assets_expire_at_the_new_deadline(
    page, running_library, tmp_path, restart_at_deadline,
):
    now = 1_800_000_000
    day = 86400
    original = b"A Reading to narrate."
    config = {"TRASH_CLOCK": lambda: now, "TRASH_SWEEP_INTERVAL": 0.05}

    def assert_storage_empty():
        # HTTP 404s alone cannot distinguish byte cleanup from access restrictions.
        with closing(sqlite3.connect(tmp_path / "library.sqlite3")) as db:
            for table in ("readings", "documents", "document_chunks", "narrations"):
                assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table

    with running_library(NARRATION_SYNTHESIZER=synthetic_wav, **config) as url:
        sign_in(page, url)
        page.get_by_label("Document").set_input_files({
            "name": "notes.txt", "mimeType": "text/plain", "buffer": original,
        })
        page.get_by_role("button", name="Preview document").click()
        preview_path = urlsplit(page.url).path
        page.get_by_role("button", name="Save document").click()
        path = urlsplit(page.url).path
        page.get_by_role("button", name="Request narration").click()
        check_narration_outcome(page, "Narration available.")
        page.get_by_role("button", name="Move to Trash").click()

    now += 30 * day - 1
    with running_library(**config) as url:
        sign_in(page, url)
        page.goto(f"{url}/trash")
        page.get_by_role("button", name="Restore").click()
        assert page.request.get(f"{url}{path}/original").body() == original
        assert page.request.get(f"{url}{path}/audio.wav").body() == synthetic_wav(original.decode())
        page.get_by_role("button", name="Move to Trash").click()

    now += 1  # The first deadline has passed; the second window is open.
    with running_library(**config) as url:
        sign_in(page, url)
        page.goto(f"{url}/trash")
        expect(page.get_by_role("button", name="Restore")).to_be_visible()
        csrf = page.locator('input[name="csrf_token"]').last.input_value()
        assert page.request.get(f"{url}{preview_path}", max_redirects=0).status == 303

        if not restart_at_deadline:
            now += 30 * day - 1  # Exactly the second deadline while the server is running.
            deadline = monotonic() + 2
            while True:
                try:
                    assert_storage_empty()
                    break
                except AssertionError:
                    if monotonic() >= deadline:
                        raise
                    sleep(0.02)
            assert page.request.post(f"{url}{path}/restore", form={"csrf_token": csrf}).status == 404
            assert_storage_empty()

    if restart_at_deadline:
        now += 30 * day - 1

    with running_library(**config) as url:
        assert_storage_empty()  # Startup cleanup requires no HTTP request.
        sign_in(page, url)
        csrf = page.locator('input[name="csrf_token"]').first.input_value()
        assert page.request.post(f"{url}{path}/restore", form={"csrf_token": csrf}).status == 404
        page.goto(f"{url}/trash")
        expect(page.get_by_text("Trash is empty.")).to_be_visible()
        for suffix in ("", "/original", "/audio.wav", "/timings"):
            assert page.request.get(f"{url}{path}{suffix}").status == 404
        # An expired upload's original preview token no longer resolves either.
        assert page.request.get(f"{url}{preview_path}", max_redirects=0).status == 404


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
        save_text_document(page, "A Reading to narrate.")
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
        save_text_document(page, "A Reading to narrate.")
        expect(page.get_by_label("Playable audio")).to_have_count(0)
        page.get_by_role("button", name="Request narration").click()
        check_narration_outcome(page, "Narration available.")
        audio = page.get_by_label("Playable audio")
        expect(page.locator("#audio-waveform")).to_be_visible()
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
        expect(page.locator("#audio-waveform")).to_be_visible()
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
        save_text_document(page, "A Reading to narrate.")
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
        save_text_document(page, "A Reading to narrate.")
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
        save_text_document(page, "A Reading to narrate.")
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
        save_text_document(page, original)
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
        save_text_document(page, text)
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
            save_text_document(page, original)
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


def test_owner_can_reopen_migrated_reading_with_playback(page, running_library, tmp_path):
    original = "  A café.\n"
    wav = synthetic_wav("A Reading to narrate.")
    with closing(sqlite3.connect(tmp_path / "library.sqlite3")) as db, db:
        db.executescript(r"""
            CREATE TABLE readings (id INTEGER PRIMARY KEY, original_text TEXT NOT NULL, source_url TEXT);
            CREATE TABLE narrations (reading_id INTEGER PRIMARY KEY REFERENCES readings(id),
                status TEXT NOT NULL, audio BLOB, attempt_id TEXT);
            CREATE TABLE playback_progress (reading_id INTEGER PRIMARY KEY REFERENCES narrations(reading_id),
                position REAL NOT NULL);
            CREATE TABLE verifications (reading_id INTEGER PRIMARY KEY REFERENCES narrations(reading_id),
                status TEXT NOT NULL, track TEXT);
            INSERT INTO playback_progress VALUES (42, 3);
            INSERT INTO verifications VALUES (42, 'verified',
                '[["  ", {"text":"A","start":0,"end":1}, " ", {"text":"café","start":1,"end":2}, ".\n"]]');
        """)
        db.execute("INSERT INTO readings VALUES (42, ?, ?)", (original, "https://example.invalid/source"))
        db.execute("INSERT INTO narrations VALUES (42, 'available', ?, NULL)", (wav,))

    with running_library() as url:
        sign_in(page, url)
        page.get_by_role("link", name="A café.").click()
        assert page.url == f"{url}/readings/42"
        expect(page.get_by_role("link", name="Source page")).to_have_count(0)
        expect(page.get_by_role("link", name="Download original")).to_have_count(0)
        assert page.request.get(f"{page.url}/original").status == 404
        expect(page.get_by_text("Verified read-along is available.")).to_be_visible()
        assert page.get_by_role("article").text_content() == original
        expect(page.get_by_label("Playable audio")).to_have_js_property("currentTime", 3)
        assert page.request.get(f"{page.url}/audio.wav?download=1").body() == wav


def test_anonymous_requests_cannot_access_private_readings(page, running_library):
    with running_library() as url:
        sign_in(page, url)
        text = "Private Reading contents"
        save_text_document(page, text)
        expect(page.get_by_role("article")).to_have_text(text)
        reading_url = page.url
        page.get_by_role("link", name="Back to Library").click()
        page.get_by_role("button", name="Sign out").click()
        for private_url in (f"{url}/", reading_url):
            response = page.request.get(private_url, max_redirects=0)
            assert response.status == 302
            assert response.headers["location"] == "/login"
            assert text not in response.text()
