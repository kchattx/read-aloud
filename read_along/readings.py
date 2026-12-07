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
        db.execute("""
            CREATE TABLE IF NOT EXISTS narrations (
                reading_id INTEGER PRIMARY KEY REFERENCES readings(id),
                status TEXT NOT NULL CHECK (status IN ('pending', 'available', 'failed')),
                audio BLOB
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS playback_progress (
                reading_id INTEGER PRIMARY KEY REFERENCES narrations(reading_id),
                position REAL NOT NULL CHECK (position >= 0)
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


def narration_status(reading_id):
    row = database().execute(
        "SELECT status FROM narrations WHERE reading_id = ?", (reading_id,),
    ).fetchone()
    return row["status"] if row else None


def begin_narration(reading_id):
    db = database()
    with db:
        result = db.execute(
            "INSERT INTO narrations VALUES (?, 'pending', NULL) ON CONFLICT DO NOTHING",
            (reading_id,),
        )
    return result.rowcount == 1


def finish_narration(reading_id, audio):
    db = database()
    with db:
        db.execute(
            "UPDATE narrations SET status = ?, audio = ? WHERE reading_id = ?",
            ("available" if audio is not None else "failed", audio, reading_id),
        )


def playable_audio(reading_id):
    row = database().execute(
        "SELECT audio FROM narrations WHERE reading_id = ? AND status = 'available'",
        (reading_id,),
    ).fetchone()
    return row["audio"] if row else None


def playback_position(reading_id):
    row = database().execute(
        "SELECT position FROM playback_progress WHERE reading_id = ?", (reading_id,),
    ).fetchone()
    return row["position"] if row else 0


def save_playback_position(reading_id, position):
    db = database()
    with db:
        result = db.execute("""
            INSERT INTO playback_progress (reading_id, position)
            SELECT reading_id, ? FROM narrations WHERE reading_id = ? AND status = 'available'
            ON CONFLICT (reading_id) DO UPDATE SET position = excluded.position
        """, (position, reading_id))
    return result.rowcount == 1
