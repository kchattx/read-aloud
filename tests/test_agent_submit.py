import re
from hashlib import sha256
from http.client import HTTPConnection
from threading import Thread
import wave
from io import BytesIO
from zipfile import ZipFile
from time import monotonic, sleep

import pytest
from werkzeug.security import generate_password_hash
from werkzeug.serving import make_server

from read_along import create_app
from test_library import docx_bytes


AGENT = {"Authorization": "Bearer agent-test-token"}
SUBMIT = "/api/readings"


@pytest.fixture
def configured_app(tmp_path):
    def start(token="agent-test-token", **config):
        return create_app({
            "DATABASE": tmp_path / "library.sqlite3",
            "SECRET_KEY": "test-only-signing-key",
            "OWNER_PASSWORD_HASH": generate_password_hash("owner-password"),
            "SESSION_COOKIE_SECURE": False,
            "AGENT_TOKEN": token,
            **config,
        })
    return start


def sign_in(app):
    owner = app.test_client()
    login = owner.get("/login").get_data(as_text=True)
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', login)[1]
    assert owner.post("/login", data={"password": "owner-password", "csrf_token": csrf}).status_code == 303
    return owner


def test_retired_agent_endpoint_cannot_create_a_reading(configured_app):
    app = configured_app()
    owner = sign_in(app)
    payload = {"original_text": "Rejected", "source_url": "https://example.invalid/"}
    for client, headers in ((app.test_client(), AGENT), (owner, {})):
        assert client.post(SUBMIT, headers=headers, json=payload).status_code == 404
    assert "No saved Readings yet." in owner.get("/").get_data(as_text=True)


def test_owner_can_only_add_readings_by_upload(configured_app):
    owner = sign_in(configured_app())
    library = owner.get("/").get_data(as_text=True)
    assert 'name="document"' in library
    assert 'name="original_text"' not in library
    assert 'name="source_url"' not in library
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', library)[1]
    assert owner.post("/", data={"csrf_token": csrf, "original_text": "Rejected"}).status_code == 405
    assert "No saved Readings yet." in owner.get("/").get_data(as_text=True)


def upload_reading(owner, text):
    library = owner.get("/").get_data(as_text=True)
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', library)[1]
    preview = owner.post("/documents", data={
        "csrf_token": csrf, "document": (BytesIO(text.encode()), "reading.txt"),
    })
    assert preview.status_code == 303
    saved = owner.post(preview.headers["Location"], data={"csrf_token": csrf, "action": "save"})
    assert saved.status_code == 303
    return saved.headers["Location"]


def test_real_upload_byte_boundary(configured_app, tmp_path):
    app = configured_app()
    owner = sign_in(app)
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', owner.get("/").text)[1]
    cookie = owner.get_cookie(app.config["SESSION_COOKIE_NAME"])
    path = tmp_path / "limit.docx"
    path.write_bytes(docx_bytes('<w:p><w:r><w:t>Boundary text.</w:t></w:r></w:p>'))
    # A valid OPC package with a stored, ignored binary part. A stored entry
    # adds a 30-byte local and 46-byte central header, each with the filename.
    part_name = "word/media/padding.bin"
    block = bytes(1024 * 1024)
    remaining = 1_000_000_000 - path.stat().st_size - 76 - 2 * len(part_name)
    with ZipFile(path, "a") as archive, archive.open(part_name, "w") as part:
        while remaining:
            chunk = block[:min(remaining, len(block))]
            part.write(chunk)
            remaining -= len(chunk)
    assert path.stat().st_size == 1_000_000_000

    prefix = (f'--boundary\r\nContent-Disposition: form-data; name="csrf_token"\r\n\r\n{csrf}\r\n'
              '--boundary\r\nContent-Disposition: form-data; name="document"; filename="limit.docx"\r\n\r\n').encode()
    suffix = b'\r\n--boundary--\r\n'

    def multipart():
        yield prefix
        with path.open("rb") as file:
            yield from iter(lambda: file.read(len(block)), b"")
        yield suffix

    server = make_server("127.0.0.1", 0, app)
    thread = Thread(target=server.serve_forever)
    thread.start()
    try:
        for size, status in [(1_000_000_000, 303), (1_000_000_001, 400)]:
            assert path.stat().st_size == size
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=120)
            try:
                connection.request("POST", "/documents", body=multipart(), headers={
                    "Cookie": f"{cookie.key}={cookie.value}",
                    "Content-Type": "multipart/form-data; boundary=boundary",
                    "Content-Length": str(len(prefix) + size + len(suffix)),
                })
                response = connection.getresponse()
                assert response.status == status
                if status == 400:
                    assert b"at most 1 GB" in response.read()
                    assert re.findall(r'<a href="(/readings/\d+)">', owner.get("/").text) == [saved.location]
                    continue
                preview = response.getheader("Location")
                assert "Boundary text." in owner.get(preview).text
                saved = owner.post(preview, data={"csrf_token": csrf, "action": "save"})
                assert saved.status_code == 303
                assert "Boundary text." in owner.get(saved.location).text
                with path.open("rb") as file:
                    expected = sha256()
                    for chunk in iter(lambda: file.read(len(block)), b""):
                        expected.update(chunk)
                with owner.get(saved.location + "/original", buffered=False) as original:
                    assert original.content_length == size
                    actual = sha256()
                    for chunk in original.response:
                        actual.update(chunk)
                    assert actual.digest() == expected.digest()
                with ZipFile(path, "a") as archive:
                    archive.comment = b"+"
            finally:
                connection.close()
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
        path.unlink()
        (tmp_path / "library.sqlite3").unlink()


def test_agent_credential_cannot_read_or_use_owner_library(configured_app):
    app = configured_app()
    agent = app.test_client()
    text = "Private Reading contents"
    detail_url = upload_reading(sign_in(app), text)
    for url in ("/", detail_url):
        response = agent.get(url, headers=AGENT)
        assert response.status_code == 302
        assert response.headers["Location"] == "/login"
        assert text not in response.get_data(as_text=True)
    assert agent.post("/documents", headers=AGENT, data={
        "document": (BytesIO(text.encode()), "reading.txt"),
    }).status_code == 403


def test_agent_credential_cannot_request_narration_or_fetch_playable_audio(configured_app):
    buffer = BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        audio.writeframes(b"\0\0" * 8000)
    wav = buffer.getvalue()
    app = configured_app(NARRATION_SYNTHESIZER=lambda _text: wav)
    agent = app.test_client()
    owner = sign_in(app)
    detail_url = upload_reading(owner, "Narrate this Reading.")
    detail = owner.get(detail_url).get_data(as_text=True)
    narration_url = re.search(r'action="([^"]+/narration)"', detail)[1]
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', detail)[1]
    form = {"csrf_token": csrf}
    assert agent.post(narration_url, headers=AGENT, data=form).status_code == 403

    assert owner.post(narration_url, data=form).status_code == 303
    deadline = monotonic() + 5
    while True:
        detail = owner.get(detail_url).get_data(as_text=True)
        assert "Narration failed" not in detail
        media = re.search(r'src="([^"]+/audio\.wav)"', detail)
        if media:
            break
        assert monotonic() < deadline, "Owner narration did not become available"
        sleep(0.02)

    media_url = media[1]
    response = owner.get(media_url)
    assert response.status_code == 200
    assert response.data == wav

    for headers in (AGENT, {**AGENT, "Range": "bytes=0-15"}):
        response = agent.get(media_url, headers=headers)
        assert response.status_code == 302
        assert response.headers["Location"] == "/login"
        assert response.mimetype != "audio/wav"
