import sqlite3
from contextlib import closing

from flask import current_app, g


def init_database(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS readings (
                id INTEGER PRIMARY KEY,
                original_text TEXT NOT NULL,
                source_url TEXT
            )
        """)


def database():
    if "readings_db" not in g:
        g.readings_db = sqlite3.connect(current_app.config["DATABASE"])
        g.readings_db.row_factory = sqlite3.Row
    return g.readings_db


def close_database(_error):
    db = g.pop("readings_db", None)
    if db is not None:
        db.close()


def save_reading(original_text, source_url=None):
    db = database()
    with db:
        result = db.execute(
            "INSERT INTO readings (original_text, source_url) VALUES (?, ?)",
            (original_text, source_url),
        )
    return result.lastrowid


def list_readings():
    return database().execute("""
        SELECT id, substr(ltrim(original_text, char(9, 10, 13, 32)), 1, 100) AS preview
        FROM readings ORDER BY id DESC
    """).fetchall()


def get_reading(reading_id):
    return database().execute(
        "SELECT id, original_text, source_url FROM readings WHERE id = ?",
        (reading_id,),
    ).fetchone()
