import fcntl
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from flask import current_app, g


TRASH_RECOVERY_SECONDS = 30 * 24 * 60 * 60


NARRATION_COLUMNS = """(
    reading_id INTEGER PRIMARY KEY REFERENCES readings(id),
    status TEXT NOT NULL CHECK (status IN ('pending', 'available', 'failed', 'interrupted')),
    audio BLOB,
    attempt_id TEXT
)"""


def attempt_lock_path(database_path, attempt_id):
    path = Path(database_path).resolve()
    return path.with_name(f"{path.name}.narration-{attempt_id}.lock")


class NarrationAttempt:
    def __init__(self, database_path):
        self.id = uuid4().hex
        self.path = attempt_lock_path(database_path, self.id)
        self.lock = self.path.open("xb")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            self.close()
            raise

    def close(self):
        try:
            self.path.unlink(missing_ok=True)
        finally:
            self.lock.close()


def recover_pending_narrations(db, database_path):
    for reading_id, attempt_id in db.execute("SELECT reading_id, attempt_id FROM narrations WHERE status = 'pending'"):
        if attempt_id is not None:
            path = attempt_lock_path(database_path, attempt_id)
            try:
                with path.open("rb") as lock:
                    # flock locks the open file description, so a separate open in this process also conflicts.
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    path.unlink(missing_ok=True)
            except FileNotFoundError:
                pass  # Legacy row or an attempt that exited without publishing a result.
            except BlockingIOError:
                continue
        db.execute("UPDATE narrations SET status = 'interrupted' WHERE reading_id = ?", (reading_id,))


@dataclass(frozen=True)
class ProgressUpdate:
    position: float
    player: str
    action: int
    sequence: int

    @property
    def is_claim(self):
        return self.action == self.sequence


def init_database(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""
            CREATE TABLE IF NOT EXISTS readings (
                id INTEGER PRIMARY KEY,
                original_text TEXT NOT NULL
            )
        """)
        reading_columns = {column[1] for column in db.execute("PRAGMA table_info(readings)")}
        if "source_url" in reading_columns:
            db.execute("ALTER TABLE readings DROP COLUMN source_url")
        if "trashed_at" not in reading_columns:
            db.execute("ALTER TABLE readings ADD COLUMN trashed_at INTEGER")
        db.execute(f"CREATE TABLE IF NOT EXISTS narrations {NARRATION_COLUMNS}")
        if "attempt_id" not in {column[1] for column in db.execute("PRAGMA table_info(narrations)")}:
            # Keep dependent progress and verification tables pointing to narrations.
            db.execute(f"CREATE TABLE upgraded_narrations {NARRATION_COLUMNS}")
            db.execute("""
                INSERT INTO upgraded_narrations (reading_id, status, audio)
                SELECT reading_id, status, audio FROM narrations
            """)
            db.execute("DROP TABLE narrations")
            db.execute("ALTER TABLE upgraded_narrations RENAME TO narrations")
        recover_pending_narrations(db, path)
        db.execute("""
            CREATE TABLE IF NOT EXISTS playback_progress (
                reading_id INTEGER PRIMARY KEY REFERENCES narrations(reading_id),
                position REAL NOT NULL CHECK (position >= 0)
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS verifications (
                reading_id INTEGER PRIMARY KEY REFERENCES narrations(reading_id),
                status TEXT NOT NULL,
                track TEXT
            )
        """)
        db.execute("DROP TABLE IF EXISTS playback_control")  # Retire device-clock ownership; keep saved positions.
        db.execute("""
            CREATE TABLE IF NOT EXISTS playback_owner (
                reading_id INTEGER PRIMARY KEY REFERENCES narrations(reading_id),
                player TEXT NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS playback_observations (
                reading_id INTEGER NOT NULL REFERENCES narrations(reading_id),
                player TEXT NOT NULL,
                action INTEGER NOT NULL,
                sequence INTEGER NOT NULL,
                PRIMARY KEY (reading_id, player)
            )
        """)
        db.execute("""
            CREATE TRIGGER IF NOT EXISTS delete_reading_narration AFTER DELETE ON readings
            BEGIN
                DELETE FROM playback_observations WHERE reading_id = OLD.id;
                DELETE FROM playback_owner WHERE reading_id = OLD.id;
                DELETE FROM playback_progress WHERE reading_id = OLD.id;
                DELETE FROM verifications WHERE reading_id = OLD.id;
                DELETE FROM narrations WHERE reading_id = OLD.id;
            END
        """)
        db.execute("CREATE INDEX IF NOT EXISTS readings_trash_deadline ON readings(trashed_at) WHERE trashed_at IS NOT NULL")


def database():
    if "readings_db" not in g:
        g.readings_db = sqlite3.connect(current_app.config["DATABASE"])
        g.readings_db.row_factory = sqlite3.Row
    return g.readings_db


def close_database(_error):
    db = g.pop("readings_db", None)
    if db is not None:
        db.close()


def list_readings():
    return database().execute("""
        SELECT readings.id, coalesce(documents.library_preview,
                   substr(ltrim(original_text, char(9, 10, 13, 32)), 1, 100)) AS preview
        FROM readings LEFT JOIN documents ON documents.reading_id = readings.id
        WHERE trashed_at IS NULL ORDER BY readings.id DESC
    """).fetchall()


def get_reading(reading_id, *, include_text=True):
    saved = database().execute(
        "SELECT id, original_text FROM readings WHERE id = ? AND trashed_at IS NULL",
        (reading_id,),
    ).fetchone()
    if saved is not None and include_text:
        from . import documents

        document = documents.for_reading(reading_id)
        if document is not None:
            return dict(saved, original_text=documents.document_text(document))
    return saved


def list_trash(now):
    return database().execute("""
        SELECT readings.id, coalesce(documents.library_preview,
                   substr(ltrim(original_text, char(9, 10, 13, 32)), 1, 100)) AS preview,
               trashed_at + ? AS recover_until
        FROM readings LEFT JOIN documents ON documents.reading_id = readings.id
        WHERE trashed_at > ? ORDER BY trashed_at DESC, readings.id DESC
    """, (TRASH_RECOVERY_SECONDS, now - TRASH_RECOVERY_SECONDS)).fetchall()


def expire_trash(now):
    db = database()
    cutoff = now - TRASH_RECOVERY_SECONDS
    # Most requests have nothing to expire; avoid taking a write lock in that case.
    if db.execute("SELECT 1 FROM readings WHERE trashed_at <= ? LIMIT 1", (cutoff,)).fetchone():
        with db:
            db.execute("DELETE FROM readings WHERE trashed_at <= ?", (cutoff,))


def move_to_trash(reading_id, now):
    db = database()
    with db:
        updated = db.execute("""
            UPDATE readings SET trashed_at = ? WHERE id = ? AND trashed_at IS NULL
        """, (now, reading_id))
        if not updated.rowcount:
            return False
        db.execute("""
            UPDATE narrations SET attempt_id = NULL,
                status = CASE WHEN status = 'pending' THEN 'interrupted' ELSE status END
            WHERE reading_id = ?
        """, (reading_id,))
        db.execute("""
            UPDATE verifications SET status = 'incomplete'
            WHERE reading_id = ? AND status = 'checking'
        """, (reading_id,))
    return True


def restore_reading(reading_id, now):
    db = database()
    with db:
        updated = db.execute("""
            UPDATE readings SET trashed_at = NULL WHERE id = ? AND trashed_at > ?
        """, (reading_id, now - TRASH_RECOVERY_SECONDS))
    return updated.rowcount == 1


def narration_status(reading_id):
    row = database().execute(
        "SELECT status FROM narrations WHERE reading_id = ?", (reading_id,),
    ).fetchone()
    return row["status"] if row else None


def begin_narration(reading_id, attempt_id, *, retry=False):
    db = database()
    with db:
        if retry:
            result = db.execute("""
                UPDATE narrations SET status = 'pending', attempt_id = ?
                WHERE reading_id = ? AND status = 'interrupted'
                    AND reading_id IN (SELECT id FROM readings WHERE trashed_at IS NULL)
            """, (attempt_id, reading_id))
        else:
            result = db.execute("""
                INSERT INTO narrations (reading_id, status, attempt_id)
                SELECT id, 'pending', ? FROM readings WHERE id = ? AND trashed_at IS NULL
                ON CONFLICT DO NOTHING
            """, (attempt_id, reading_id))
    return result.rowcount == 1


def narration_is_pending(reading_id, attempt_id):
    return database().execute("""
        SELECT 1 FROM narrations WHERE reading_id = ? AND attempt_id = ? AND status = 'pending'
    """, (reading_id, attempt_id)).fetchone() is not None


def finish_narration(reading_id, attempt_id, audio, *, checking=False):
    db = database()
    with db:
        result = db.execute("""
            UPDATE narrations SET status = ?, audio = ?
            WHERE reading_id = ? AND status = 'pending' AND attempt_id = ?
        """, ("available" if audio is not None else "failed", audio, reading_id, attempt_id))
        if result.rowcount != 1:
            return False
        db.execute("DELETE FROM verifications WHERE reading_id = ?", (reading_id,))
        if checking:
            db.execute("INSERT INTO verifications VALUES (?, 'checking', NULL)", (reading_id,))
    return True


def playable_audio(reading_id):
    row = database().execute(
        """SELECT audio FROM narrations JOIN readings ON readings.id = reading_id
           WHERE reading_id = ? AND status = 'available' AND trashed_at IS NULL""",
        (reading_id,),
    ).fetchone()
    return row["audio"] if row else None


def playback_position(reading_id):
    row = database().execute(
        "SELECT position FROM playback_progress WHERE reading_id = ?", (reading_id,),
    ).fetchone()
    return row["position"] if row else 0


def save_playback_position(reading_id, update):
    db = database()
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("""
            SELECT 1 FROM narrations JOIN readings ON readings.id = reading_id
            WHERE reading_id = ? AND status = 'available' AND trashed_at IS NULL
        """, (reading_id,)).fetchone() is None:
            return False
        if update.is_claim:
            # SQLite serializes competing writes; across players the last accepted claim wins.
            result = db.execute("""
                INSERT INTO playback_observations (reading_id, player, action, sequence)
                SELECT reading_id, ?, ?, ? FROM narrations
                WHERE reading_id = ? AND status = 'available'
                ON CONFLICT (reading_id, player) DO UPDATE SET
                    action = excluded.action, sequence = excluded.sequence
                WHERE playback_observations.sequence < excluded.sequence
            """, (update.player, update.action, update.sequence, reading_id))
            if result.rowcount:
                db.execute("""
                    INSERT INTO playback_owner (reading_id, player) VALUES (?, ?)
                    ON CONFLICT (reading_id) DO UPDATE SET player = excluded.player
                """, (reading_id, update.player))
        else:
            result = db.execute("""
                UPDATE playback_observations SET sequence = ?
                WHERE reading_id = ? AND player = ? AND action = ? AND sequence < ?
                    AND player = (SELECT player FROM playback_owner WHERE reading_id = ?)
            """, (update.sequence, reading_id, update.player, update.action, update.sequence, reading_id))
        if result.rowcount:
            db.execute("""
                INSERT INTO playback_progress (reading_id, position) VALUES (?, ?)
                ON CONFLICT (reading_id) DO UPDATE SET position = excluded.position
            """, (reading_id, update.position))
    return True


def finish_verification(reading_id, attempt_id, status, track=None):
    db = database()
    with db:
        db.execute("""
            INSERT INTO verifications (reading_id, status, track)
            SELECT reading_id, ?, ? FROM narrations
            WHERE reading_id = ? AND status = 'available' AND attempt_id = ?
            ON CONFLICT(reading_id) DO UPDATE SET status = excluded.status, track = excluded.track
        """, (status, json.dumps(track) if track is not None else None, reading_id, attempt_id))


def verification_result(reading_id):
    row = database().execute("""
        SELECT v.status, v.track FROM narrations n
        JOIN readings r ON r.id = n.reading_id
        LEFT JOIN verifications v USING (reading_id)
        WHERE n.reading_id = ? AND n.status = 'available' AND r.trashed_at IS NULL
    """, (reading_id,)).fetchone()
    if row is None:
        return None
    return {"status": "incomplete" if row["status"] in (None, "checking") else row["status"],
            "checking": row["status"] == "checking",
            "track": json.loads(row["track"]) if row["track"] is not None else None}
