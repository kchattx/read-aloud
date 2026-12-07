import math
import os
import secrets
from datetime import datetime, timezone
from functools import partial, wraps
from io import BytesIO
from pathlib import Path
from threading import Event, Lock, Thread
from time import time
from urllib.parse import quote
from weakref import finalize, ref

from flask import Flask, Response, abort, jsonify, redirect, render_template, request, send_file, session, stream_with_context, url_for
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.security import check_password_hash
from werkzeug.utils import secure_filename

from . import documents, readings, speechify, verification
from .narration import LIMIT_MESSAGE, MAX_SPOKEN_CODE_POINTS, spoken_text


def owner_required(view):
    @wraps(view)
    def protected_view(*args, **kwargs):
        if not session.get("owner"):
            if request.method in {"GET", "HEAD"}:
                return redirect(url_for("login"))
            abort(403)
        return view(*args, **kwargs)

    return protected_view


def csrf_token():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


def require_csrf():
    expected = session.get("csrf_token")
    submitted = request.form.get("csrf_token", "").encode()
    if not expected or not secrets.compare_digest(expected.encode(), submitted):
        abort(400)


def sweep_trash(app_ref, stop, interval):
    while not stop.wait(interval):
        app = app_ref()
        if app is None:
            return
        try:
            with app.app_context():
                readings.expire_trash(int(app.config["TRASH_CLOCK"]()))
        except Exception:
            app.logger.exception("Trash cleanup failed")
        finally:
            del app  # Do not keep an abandoned app alive between sweeps.


def create_app(config=None):
    app = Flask(__name__)
    app.config.from_mapping(
        DATABASE=Path(app.instance_path) / "library.sqlite3",
        SECRET_KEY=os.getenv("READ_ALONG_SECRET_KEY"),
        OWNER_PASSWORD_HASH=os.getenv("READ_ALONG_OWNER_PASSWORD_HASH"),
        SESSION_COOKIE_SECURE=True,
        SESSION_COOKIE_SAMESITE="Lax",
        NARRATION_SYNTHESIZER=None,
        NARRATION_TRANSCRIBER=None,
        NARRATION_ALIGNER=None,
        TRASH_CLOCK=time,
        TRASH_SWEEP_INTERVAL=60,
    )
    app.config.from_prefixed_env(prefix="READ_ALONG")
    if config is not None:
        app.config.update(config)
    if app.config['NARRATION_SYNTHESIZER'] is None and (key := os.getenv('SPEECHIFY_API_KEY')):
        app.config['NARRATION_SYNTHESIZER'] = speechify.Speechify(partial(speechify.request_stream, key))
    if not app.secret_key or not app.config["OWNER_PASSWORD_HASH"]:
        raise RuntimeError("Configure READ_ALONG_SECRET_KEY and READ_ALONG_OWNER_PASSWORD_HASH.")
    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)
    readings.init_database(app.config["DATABASE"])
    app.teardown_appcontext(readings.close_database)
    with app.app_context():
        with readings.database() as db:
            documents.init_database(db)
        readings.expire_trash(int(app.config["TRASH_CLOCK"]()))
    app.jinja_env.globals["csrf_token"] = csrf_token

    interval = float(app.config["TRASH_SWEEP_INTERVAL"])
    if not math.isfinite(interval) or interval <= 0:
        raise ValueError("TRASH_SWEEP_INTERVAL must be positive and finite.")
    sweep_lock = Lock()
    sweep_pid = None

    def start_trash_sweeper():
        nonlocal sweep_pid
        if sweep_pid != os.getpid():
            with sweep_lock:
                if sweep_pid != os.getpid():
                    stop = Event()
                    finalize(app, stop.set)
                    Thread(target=sweep_trash, args=(ref(app), stop, interval),
                           name="trash-cleanup", daemon=True).start()
                    sweep_pid = os.getpid()

    start_trash_sweeper()

    @app.before_request
    def expire_trash():
        # Threads do not survive a preloaded WSGI app being forked into workers.
        start_trash_sweeper()
        if session.get("owner") and request.endpoint != "static":
            readings.expire_trash(int(app.config["TRASH_CLOCK"]()))

    @app.after_request
    def protect_response(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
        )
        return response

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            require_csrf()
            password = request.form.get("password", "")
            if not check_password_hash(app.config["OWNER_PASSWORD_HASH"], password):
                return render_template("login.html", error="Incorrect password."), 401
            session.clear()
            session["owner"] = True
            return redirect(url_for("library"), code=303)
        return render_template("login.html")

    @app.post("/logout")
    @owner_required
    def logout():
        require_csrf()
        session.clear()
        return redirect(url_for("login"), code=303)

    @app.get("/")
    @owner_required
    def library():
        return render_template("library.html", readings=readings.list_readings())

    @app.get("/readings/<int:reading_id>")
    @owner_required
    def reading(reading_id):
        saved = readings.get_reading(reading_id)
        if saved is None:
            abort(404)
        document = documents.for_reading(reading_id)
        text_format = documents.display_format(document)
        narration = readings.narration_status(reading_id)
        source = saved["original_text"]
        rendered = documents.render_text(source, text_format)
        too_long = narration != "available" and len(
            spoken_text(source, text_format, rendered=rendered)
        ) > MAX_SPOKEN_CODE_POINTS
        return render_template(
            "reading.html", reading=saved, narration=narration,
            document=document,
            rendered_text=rendered,
            playback_position=readings.playback_position(reading_id) if narration == "available" else 0,
            narration_enabled=app.config["NARRATION_SYNTHESIZER"] is not None,
            narration_limit_message=LIMIT_MESSAGE if too_long else None,
        )

    @app.post("/documents")
    @owner_required
    def upload_document():
        # Allow for the multipart envelope in addition to the exact file-byte limit.
        request.max_content_length = documents.MAX_UPLOAD_BYTES + 1024 * 1024
        try:
            require_csrf()
            files = list(request.files.items(multi=True))
            if len(files) != 1 or files[0][0] != "document" or not files[0][1].filename:
                raise documents.InvalidDocument("Choose exactly one document.")
            upload = files[0][1]
            filename = upload.filename.replace("\\", "/").rsplit("/", 1)[-1]
            if any(ord(character) < 32 or ord(character) == 127 for character in filename):
                raise documents.InvalidDocument("The document filename contains invalid characters.")
            token = documents.stage_document(filename, upload.stream)
        except (RequestEntityTooLarge, documents.InvalidDocument) as error:
            oversized = isinstance(error, RequestEntityTooLarge)
            message = documents.UPLOAD_LIMIT_MESSAGE if oversized else str(error)
            return render_template("library.html", readings=readings.list_readings(), error=message), 413 if oversized else 400
        return redirect(url_for("preview_document", token=token), code=303)

    @app.route("/documents/<token>", methods=["GET", "POST"])
    @owner_required
    def preview_document(token):
        if request.method == "POST":
            require_csrf()
            if request.form.get("action") == "cancel":
                documents.cancel_document(token)
                return redirect(url_for("library"), code=303)
            if request.form.get("action") != "save":
                abort(400)
            reading_id = documents.save_document(token)
            if reading_id is None:
                abort(404)
            return redirect(url_for("reading", reading_id=reading_id), code=303)
        document = documents.preview(token)
        if document is None:
            abort(404)
        if document["reading_id"] is not None:
            return redirect(url_for("reading", reading_id=document["reading_id"]), code=303)
        return render_template("document-preview.html", document=document,
                               rendered_text=documents.render_text(documents.document_text(document), document["text_format"]))

    @app.get("/readings/<int:reading_id>/original")
    @owner_required
    def reading_original(reading_id):
        if readings.get_reading(reading_id, include_text=False) is None:
            abort(404)
        document = documents.for_reading(reading_id)
        if document is None:
            abort(404)
        response = Response(stream_with_context(documents.original_chunks(document)), mimetype="application/octet-stream")
        filename = document["filename"]
        if filename.isascii():
            response.headers.set("Content-Disposition", "attachment", filename=filename)
        else:
            response.headers.set("Content-Disposition", "attachment", filename=secure_filename(filename) or "document",
                                 **{"filename*": "UTF-8''" + quote(filename, safe="")})
        response.content_length = document["byte_count"]
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/trash")
    @owner_required
    def trash():
        return render_template(
            "trash.html", readings=readings.list_trash(int(app.config["TRASH_CLOCK"]())),
            recovery_date=lambda timestamp: datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        )

    @app.post("/readings/<int:reading_id>/trash")
    @owner_required
    def trash_reading(reading_id):
        require_csrf()
        if not readings.move_to_trash(reading_id, int(app.config["TRASH_CLOCK"]())):
            abort(404)
        return redirect(url_for("library"), code=303)

    @app.post("/readings/<int:reading_id>/restore")
    @owner_required
    def restore_reading(reading_id):
        require_csrf()
        if not readings.restore_reading(reading_id, int(app.config["TRASH_CLOCK"]())):
            abort(404)
        return redirect(url_for("reading", reading_id=reading_id), code=303)

    @app.post("/readings/<int:reading_id>/progress")
    @owner_required
    def update_progress(reading_id):
        require_csrf()
        player = request.form.get("player", "")
        try:
            position = float(request.form.get("position", ""))
            action = int(request.form.get("action", ""))
            sequence = int(request.form.get("sequence", ""))
        except ValueError:
            abort(400)
        if (not math.isfinite(position) or position < 0
                or not 0 < action <= sequence < 2**63 or not 0 < len(player) <= 64):
            abort(400)
        if not readings.save_playback_position(reading_id, readings.ProgressUpdate(position, player, action, sequence)):
            abort(404)
        return "", 204

    def synthesize(reading_id, text, provider, attempt):
        with app.app_context():
            streamed = None
            try:
                if not readings.narration_is_pending(reading_id, attempt.id):
                    return
                if isinstance(provider, speechify.Speechify):
                    result = provider(text, cancelled=lambda: not readings.narration_is_pending(reading_id, attempt.id))
                    if result is None:
                        return
                else:
                    result = provider(text)
                if isinstance(result, speechify.Synthesis):
                    streamed = result
                    audio = result.audio
                else:
                    audio = result
                if not isinstance(audio, bytes) or not audio:
                    raise ValueError("Expected nonempty WAV bytes")
            except Exception:
                app.logger.warning("Narration synthesis failed for Reading %s", reading_id)
                audio = None
            checking = audio is not None and app.config["NARRATION_TRANSCRIBER"] is not None
            published = readings.finish_narration(reading_id, attempt.id, audio, checking=checking)
            if published and checking:
                verify_narration(reading_id, attempt.id, text, audio, streamed)

    def verify_narration(reading_id, attempt_id, text, audio, streamed=None):
        transcribe = app.config["NARRATION_TRANSCRIBER"]
        align = app.config["NARRATION_ALIGNER"]
        track = None
        status = "incomplete"
        try:
            if transcribe is not None:
                status = verification.check_wording(text, transcribe(audio))
        except Exception:
            app.logger.warning("Transcription failed for Reading %s", reading_id)
        if status == "passed":
            status = "incomplete"
            if streamed is not None or align is not None:
                try:
                    intervals = streamed.intervals if streamed is not None else align(audio, text)
                    if intervals is None:
                        raise ValueError('Missing or unusable streamed intervals')
                    track = verification.build_track(audio, text, intervals)
                    status = "verified"
                except Exception:
                    status = "unusable"
                    app.logger.warning("Alignment unavailable or unusable for Reading %s", reading_id)
        readings.finish_verification(reading_id, attempt_id, status, track)

    @app.post("/readings/<int:reading_id>/narration")
    @owner_required
    def request_narration(reading_id):
        require_csrf()
        saved = readings.get_reading(reading_id)
        if saved is None:
            abort(404)
        document = documents.for_reading(reading_id)
        text = spoken_text(saved["original_text"], documents.display_format(document))
        if len(text) > MAX_SPOKEN_CODE_POINTS:
            abort(422, description=LIMIT_MESSAGE)
        provider = app.config["NARRATION_SYNTHESIZER"]
        if provider is None:
            abort(503)
        attempt = readings.NarrationAttempt(app.config["DATABASE"])

        def run_attempt():
            try:
                synthesize(reading_id, text, provider, attempt)
            finally:
                attempt.close()

        started = False
        try:
            if readings.begin_narration(reading_id, attempt.id, retry=request.form.get("retry") == "1"):
                try:
                    Thread(target=run_attempt, daemon=True).start()
                    started = True
                except RuntimeError:
                    readings.finish_narration(reading_id, attempt.id, None)
        finally:
            if not started:
                attempt.close()
        return redirect(url_for("reading", reading_id=reading_id), code=303)

    @app.get("/readings/<int:reading_id>/audio.wav")
    @owner_required
    def reading_audio(reading_id):
        audio = readings.playable_audio(reading_id)
        if audio is None:
            abort(404)
        return send_file(
            BytesIO(audio), mimetype="audio/wav", conditional=True,
            as_attachment=request.args.get("download") == "1",
            download_name=f"reading-{reading_id}.wav",
        )

    @app.get("/readings/<int:reading_id>/timings")
    @owner_required
    def reading_timings(reading_id):
        result = readings.verification_result(reading_id)
        if result is None:
            abort(404)
        return jsonify(result)

    return app
