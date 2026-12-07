from contextlib import closing
from html.parser import HTMLParser
from pathlib import PurePosixPath
import re
from secrets import token_urlsafe

from markdown_it import MarkdownIt
from markupsafe import Markup
from werkzeug.utils import escape

from .readings import database
from .docx import read_docx, InvalidDocx

MAX_UPLOAD_BYTES = 1_000_000_000
UPLOAD_LIMIT_MESSAGE = "An import may contain at most 1 GB (1,000,000,000 bytes)."
PLAIN_TEXT = "plain"
CHUNK_BYTES = 1024 * 1024
MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable("table")


class InvalidDocument(ValueError):
    pass


def parse_document(filename, stream):
    """Return (source text, display format) from a seekable uploaded original."""
    extension = PurePosixPath(filename).suffix.lower()
    if extension == ".docx":
        try:
            text = read_docx(stream)
        except InvalidDocx as error:
            raise InvalidDocument(str(error)) from error
        if not text:
            raise InvalidDocument("The document is empty.")
        return text, "markdown"
    if extension not in {".txt", ".md", ".markdown"}:
        raise InvalidDocument("Choose a Markdown, TXT, or DOCX document.")
    try:
        text = stream.read().decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise InvalidDocument("The document must contain valid UTF-8 text.") from error
    if "\0" in text:
        raise InvalidDocument("The document contains invalid text.")
    if re.search(r"\S", text) is None:
        raise InvalidDocument("The document is empty.")
    text_format = PLAIN_TEXT if extension == ".txt" else "markdown"
    if text_format == "markdown":
        env = {}
        tokens = MARKDOWN.parse(text, env)
        if any(token.type == "table_open" for token in tokens):
            raise InvalidDocument("Markdown tables are not supported.")
        if not markdown_text(MARKDOWN.renderer.render(tokens, MARKDOWN.options, env)).strip():
            raise InvalidDocument("The document is empty.")
    return text, text_format


def render_text(text, text_format=PLAIN_TEXT):
    """Render immutable Reading text using the same rules in each view."""
    if text_format == "markdown":
        # Keep the article's text nodes identical to the narration input.
        # The renderer terminates the final block with a formatting newline.
        return Markup(MARKDOWN.render(text).removesuffix("\n"))
    return escape(text)


def display_format(document):
    return document["text_format"] if document is not None else PLAIN_TEXT


class _RenderedWords(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def markdown_text(html):
    parser = _RenderedWords()
    parser.feed(str(html))
    parser.close()
    return "".join(parser.parts)


def init_database(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS documents (
            token TEXT PRIMARY KEY,
            filename TEXT NOT NULL,
            text_format TEXT NOT NULL,
            byte_count INTEGER NOT NULL,
            library_preview TEXT NOT NULL,
            reading_id INTEGER UNIQUE REFERENCES readings(id)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS document_chunks (
            token TEXT NOT NULL REFERENCES documents(token),
            kind TEXT NOT NULL,
            ordinal INTEGER NOT NULL,
            data BLOB NOT NULL,
            PRIMARY KEY (token, kind, ordinal)
        )
    """)
    # Readings are deleted by Trash expiry. The legacy connection does not
    # enforce foreign keys, so make the cleanup part of the DELETE itself.
    db.execute("""
        CREATE TRIGGER IF NOT EXISTS delete_reading_document AFTER DELETE ON readings
        BEGIN
            DELETE FROM document_chunks WHERE token = (
                SELECT token FROM documents WHERE reading_id = OLD.id
            );
            DELETE FROM documents WHERE reading_id = OLD.id;
        END
    """)


def stage_document(filename, stream):
    stream.seek(0, 2)
    size = stream.tell()
    if size > MAX_UPLOAD_BYTES:
        raise InvalidDocument(UPLOAD_LIMIT_MESSAGE)
    stream.seek(0)
    text, text_format = parse_document(filename, stream)
    offset = re.search(r"\S", text).start()
    stream.seek(0)
    token = token_urlsafe(32)
    db = database()
    with db:
        db.execute(
            """INSERT INTO documents (token, filename, text_format, byte_count, library_preview)
               VALUES (?, ?, ?, ?, ?)""",
            (token, filename, text_format, size, text[offset:offset + 100]),
        )
        _store_chunks(db, token, "original", iter(lambda: stream.read(CHUNK_BYTES), b""))
        # Neither the original nor its text needs to fit SQLite's single-value size limit.
        _store_chunks(db, token, "text", (
            text[start:start + CHUNK_BYTES].encode("utf-8")
            for start in range(0, len(text), CHUNK_BYTES)
        ))
    return token


def _store_chunks(db, token, kind, chunks):
    db.executemany("INSERT INTO document_chunks VALUES (?, ?, ?, ?)", (
        (token, kind, ordinal, chunk) for ordinal, chunk in enumerate(chunks)
    ))


def _chunks(token, kind):
    with closing(database().execute("""
        SELECT data FROM document_chunks WHERE token = ? AND kind = ? ORDER BY ordinal
    """, (token, kind))) as rows:
        for row in rows:
            yield row[0]


def document_text(document):
    return b"".join(_chunks(document["token"], "text")).decode("utf-8")


def original_chunks(document):
    return _chunks(document["token"], "original")


def preview(token):
    return database().execute("SELECT * FROM documents WHERE token = ?", (token,)).fetchone()


def for_reading(reading_id):
    return database().execute("SELECT * FROM documents WHERE reading_id = ?", (reading_id,)).fetchone()


def save_document(token):
    db = database()
    with db:
        db.execute("BEGIN IMMEDIATE")
        document = preview(token)
        if document is None or document["reading_id"] is not None:
            return None if document is None else document["reading_id"]
        # original_text stores legacy pasted text. Uploaded text and the library
        # excerpt have separate storage so neither can be mistaken for the other.
        reading_id = db.execute("INSERT INTO readings (original_text) VALUES ('')").lastrowid
        db.execute("UPDATE documents SET reading_id = ? WHERE token = ?", (reading_id, token))
        return reading_id


def delete_document(db, token):
    """Delete a document and all its stored data inside the caller's transaction."""
    db.execute("DELETE FROM document_chunks WHERE token = ?", (token,))
    db.execute("DELETE FROM documents WHERE token = ?", (token,))


def cancel_document(token):
    db = database()
    with db:
        db.execute("BEGIN IMMEDIATE")
        document = preview(token)
        if document is not None and document["reading_id"] is None:
            delete_document(db, token)
