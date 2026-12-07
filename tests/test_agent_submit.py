import re
import wave
from io import BytesIO
from time import monotonic, sleep

import pytest
from werkzeug.security import generate_password_hash

from read_along import create_app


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


def test_agent_can_save_original_text_and_source_for_owner(configured_app):
    text = "  A café.\n\nOriginal spacing.  "
    source = "https://example.invalid/original"
    response = configured_app().test_client().post(
        SUBMIT, headers=AGENT, json={"original_text": text, "source_url": source}
    )
    assert response.status_code == 201
    assert response.json == {"status": "saved"}
    assert "Location" not in response.headers
    assert "Set-Cookie" not in response.headers

    owner = sign_in(configured_app())
    library = owner.get("/").get_data(as_text=True)
    detail_url = re.search(r'href="(/readings/\d+)"', library)[1]
    detail = owner.get(detail_url).get_data(as_text=True)
    assert text in detail
    assert f'href="{source}"' in detail


def test_agent_credential_cannot_read_or_use_owner_library(configured_app):
    app = configured_app()
    agent = app.test_client()
    text = "Private Reading contents"
    assert agent.post(SUBMIT, headers=AGENT, json={"original_text": text}).status_code == 201
    library = sign_in(app).get("/").get_data(as_text=True)
    detail_url = re.search(r'href="(/readings/\d+)"', library)[1]
    for url in ("/", detail_url):
        response = agent.get(url, headers=AGENT)
        assert response.status_code == 302
        assert response.headers["Location"] == "/login"
        assert text not in response.get_data(as_text=True)
    assert agent.post("/", headers=AGENT, data={"original_text": text}).status_code == 403
    assert agent.get(SUBMIT, headers=AGENT).status_code == 405


def test_agent_credential_cannot_request_narration_or_fetch_playable_audio(configured_app):
    buffer = BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        audio.writeframes(b"\0\0" * 8000)
    wav = buffer.getvalue()
    app = configured_app(NARRATION_SYNTHESIZER=lambda _text: wav)
    agent = app.test_client()
    assert agent.post(SUBMIT, headers=AGENT, json={"original_text": "Narrate this Reading."}).status_code == 201

    owner = sign_in(app)
    library = owner.get("/").get_data(as_text=True)
    detail_url = re.search(r'href="(/readings/\d+)"', library)[1]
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


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"},
                                     {"Authorization": "Basic YWdlbnQ6YWdlbnQtdGVzdC10b2tlbg=="}])
def test_unauthenticated_requests_do_not_save(configured_app, headers):
    app = configured_app()
    response = app.test_client().post(SUBMIT, headers=headers, json={"original_text": "Rejected"})
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json["error"]
    assert '/readings/' not in sign_in(app).get("/").get_data(as_text=True)


def test_removing_or_replacing_token_revokes_old_access(configured_app):
    for token in ("", "replacement-token"):
        app = configured_app(token)
        response = app.test_client().post(SUBMIT, headers=AGENT, json={"original_text": "Rejected"})
        assert response.status_code == 401
        assert '/readings/' not in sign_in(app).get("/").get_data(as_text=True)


@pytest.mark.parametrize("body", [
    "not JSON", "[]", "{}", '{"original_text": 5}', '{"original_text": "  "}',
    '{"original_text": "Text", "source_url": "javascript:alert(1)"}',
    '{"original_text": "Text", "source_url": "https://not a host"}',
    '{"original_text": "Text", "source_url": 5}',
    '{"original_text": "Text", "start_narration": true}',
    r'{"original_text": "\ud800"}',
])
def test_invalid_submissions_do_not_save(configured_app, body):
    app = configured_app()
    response = app.test_client().post(SUBMIT, headers=AGENT, data=body, content_type="application/json")
    assert response.status_code == 400
    assert response.json["error"]
    assert '/readings/' not in sign_in(app).get("/").get_data(as_text=True)


def test_identical_submissions_create_separate_readings(configured_app):
    app = configured_app()
    agent = app.test_client()
    for _ in range(2):
        assert agent.post(SUBMIT, headers=AGENT, json={"original_text": "Same text"}).status_code == 201
    library = sign_in(app).get("/").get_data(as_text=True)
    assert len(set(re.findall(r'href="(/readings/\d+)"', library))) == 2
