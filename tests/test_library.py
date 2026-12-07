from contextlib import contextmanager
from threading import Thread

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
    def serve():
        from read_along import create_app

        app = create_app({
            "DATABASE": tmp_path / "library.sqlite3",
            "SECRET_KEY": "test-only-signing-key",
            "OWNER_PASSWORD_HASH": generate_password_hash("owner-test-password"),
            "SESSION_COOKIE_SECURE": False,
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
