"""Memory service.

Deliberately boring: it stores observations, keeps their evidence, and answers
deterministic questions about them. It never calls a vision model. Perception
is a client of this module, not part of it.

History is append-only. Current state (last-seen) and spans (compressed
location periods) are derived at read time.
"""

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent
DEFAULT_DB = BASE / "data" / "memory.db"

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS people (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS places (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,
    kind        TEXT NOT NULL DEFAULT 'room',
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS objects (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,
    owner_id    INTEGER REFERENCES people(id),
    description TEXT,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cameras (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,
    place_id    INTEGER REFERENCES places(id),
    created_at  TEXT NOT NULL
);

-- Alternative names a human or a VLM might use for the same thing.
CREATE TABLE IF NOT EXISTS aliases (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    kind    TEXT NOT NULL CHECK (kind IN ('object', 'place', 'person')),
    ref_id  INTEGER NOT NULL,
    alias   TEXT NOT NULL,
    UNIQUE (kind, alias)
);

-- One row per stored snapshot. Several observations can share one snapshot.
CREATE TABLE IF NOT EXISTS evidence (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    filename    TEXT NOT NULL,
    media_type  TEXT NOT NULL DEFAULT 'image/jpeg',
    size_bytes  INTEGER,
    camera_id   INTEGER REFERENCES cameras(id),
    captured_at TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

-- Raw perception output, kept for provenance and separate from what we believe.
CREATE TABLE IF NOT EXISTS perceptions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    evidence_id INTEGER REFERENCES evidence(id),
    provider    TEXT,
    model       TEXT,
    summary     TEXT,
    raw_text    TEXT,
    error       TEXT,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS observations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    object_id   INTEGER NOT NULL REFERENCES objects(id),
    place_id    INTEGER REFERENCES places(id),
    person_id   INTEGER REFERENCES people(id),
    camera_id   INTEGER REFERENCES cameras(id),
    evidence_id INTEGER REFERENCES evidence(id),
    confidence  REAL,
    source      TEXT NOT NULL DEFAULT 'vlm',
    detail      TEXT,
    observed_at TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_observations_object_time
    ON observations (object_id, observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_observations_place_time
    ON observations (place_id, observed_at DESC);
"""


class UnknownName(LookupError):
    """A name was used that is not in the registry."""


def db_path() -> Path:
    """Read the path on every call so tests can point at a temp database."""
    return Path(os.getenv("MEMORY_DB") or DEFAULT_DB)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def to_utc_iso(value):
    """Normalise any timestamp to UTC ISO-8601.

    Every stored timestamp goes through here. Ordering in SQLite is a string
    comparison, so mixing offsets would quietly corrupt every timeline.
    A naive timestamp is read as local time, which is what a human typing
    "08:00" means.
    """
    if value is None or value == "":
        return now()

    if isinstance(value, datetime):
        moment = value
    else:
        text = str(value).strip().replace("Z", "+00:00")
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            raise ValueError("Not an ISO-8601 timestamp: {!r}".format(value))

    if moment.tzinfo is None:
        moment = moment.astimezone()

    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def connect():
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        conn.execute("PRAGMA journal_mode = WAL")


# --------------------------------------------------------------------------
# Registry
# --------------------------------------------------------------------------

def _add_aliases(conn, alias_kind, ref_id, aliases):
    for alias in aliases or []:
        alias = (alias or "").strip().lower()
        if not alias:
            continue
        conn.execute(
            "INSERT OR IGNORE INTO aliases (kind, ref_id, alias) VALUES (?, ?, ?)",
            (alias_kind, ref_id, alias),
        )


def _register(conn, table, alias_kind, name, aliases=None, **columns):
    """Insert or update one registry row by name. Returns its id."""
    name = (name or "").strip()
    if not name:
        raise ValueError("name is required")

    row = conn.execute(
        "SELECT id FROM {} WHERE name = ? COLLATE NOCASE".format(table), (name,)
    ).fetchone()

    if row:
        ref_id = row["id"]
        if columns:
            sets = ", ".join("{0} = COALESCE(?, {0})".format(c) for c in columns)
            conn.execute(
                "UPDATE {} SET {} WHERE id = ?".format(table, sets),
                (*columns.values(), ref_id),
            )
    else:
        cols = ["name", "created_at", *columns]
        values = [name, now(), *columns.values()]
        placeholders = ", ".join("?" for _ in cols)
        cur = conn.execute(
            "INSERT INTO {} ({}) VALUES ({})".format(
                table, ", ".join(cols), placeholders
            ),
            values,
        )
        ref_id = cur.lastrowid

    _add_aliases(conn, alias_kind, ref_id, aliases)
    return ref_id


def register_person(name, aliases=None):
    with connect() as conn:
        return _register(conn, "people", "person", name, aliases)


def register_place(name, kind="room", aliases=None):
    with connect() as conn:
        return _register(conn, "places", "place", name, aliases, kind=kind)


def register_object(name, owner=None, description=None, aliases=None):
    with connect() as conn:
        owner_id = _register(conn, "people", "person", owner) if owner else None
        return _register(conn, "objects", "object", name, aliases,
                         owner_id=owner_id, description=description)


def register_camera(name, place=None):
    with connect() as conn:
        place_id = _register(conn, "places", "place", place) if place else None
        return _register(conn, "cameras", "camera", name, None, place_id=place_id)


def _resolve(conn, table, alias_kind, name):
    """Registry lookup by name, then by alias. Returns an id or None."""
    name = (name or "").strip()
    if not name:
        return None

    row = conn.execute(
        "SELECT id FROM {} WHERE name = ? COLLATE NOCASE".format(table), (name,)
    ).fetchone()
    if row:
        return row["id"]

    row = conn.execute(
        "SELECT ref_id FROM aliases WHERE kind = ? AND alias = ?",
        (alias_kind, name.lower()),
    ).fetchone()
    return row["ref_id"] if row else None


def resolve_object(name):
    with connect() as conn:
        return _resolve(conn, "objects", "object", name)


def resolve_place(name):
    with connect() as conn:
        return _resolve(conn, "places", "place", name)


def list_objects():
    with connect() as conn:
        rows = conn.execute("""
            SELECT o.id, o.name, o.description, p.name AS owner,
                   (SELECT COUNT(*) FROM observations x WHERE x.object_id = o.id)
                       AS observation_count
            FROM objects o
            LEFT JOIN people p ON p.id = o.owner_id
            ORDER BY o.name COLLATE NOCASE
        """).fetchall()
        return [dict(r) for r in rows]


def list_places():
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, name, kind FROM places ORDER BY name COLLATE NOCASE"
        ).fetchall()
        return [dict(r) for r in rows]


def list_people():
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, name FROM people ORDER BY name COLLATE NOCASE"
        ).fetchall()
        return [dict(r) for r in rows]


def list_cameras():
    with connect() as conn:
        rows = conn.execute("""
            SELECT c.id, c.name, p.name AS place
            FROM cameras c
            LEFT JOIN places p ON p.id = c.place_id
            ORDER BY c.name COLLATE NOCASE
        """).fetchall()
        return [dict(r) for r in rows]


def get_object(object_id):
    with connect() as conn:
        row = conn.execute("""
            SELECT o.id, o.name, o.description, p.name AS owner
            FROM objects o
            LEFT JOIN people p ON p.id = o.owner_id
            WHERE o.id = ?
        """, (object_id,)).fetchone()
        return dict(row) if row else None


def registry_summary():
    """Everything perception needs in order to report useful names."""
    return {
        "objects": list_objects(),
        "places": list_places(),
        "people": list_people(),
        "cameras": list_cameras(),
    }


# --------------------------------------------------------------------------
# Writing memory
# --------------------------------------------------------------------------

def record_evidence(filename, size_bytes=None, camera=None, captured_at=None):
    with connect() as conn:
        camera_id = None
        if camera:
            camera_id = _resolve(conn, "cameras", "camera", camera)
            if camera_id is None:
                camera_id = _register(conn, "cameras", "camera", camera)
        cur = conn.execute("""
            INSERT INTO evidence
                (filename, size_bytes, camera_id, captured_at, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (filename, size_bytes, camera_id, to_utc_iso(captured_at), now()))
        return cur.lastrowid


def record_perception(evidence_id, provider=None, model=None, summary=None,
                      raw_text=None, error=None):
    with connect() as conn:
        cur = conn.execute("""
            INSERT INTO perceptions
                (evidence_id, provider, model, summary, raw_text, error, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (evidence_id, provider, model, summary, raw_text, error, now()))
        return cur.lastrowid


def record_observation(obj=None, place=None, person=None, camera=None,
                       confidence=None, source="vlm", detail=None,
                       observed_at=None, evidence_id=None, object_id=None,
                       strict_place=False):
    """Append one observation and return it.

    The object must be registered: the system only remembers things it was
    asked to watch. An unregistered place is preserved as free text in
    `detail` rather than silently invented, unless strict_place is set.
    """
    observed_at = to_utc_iso(observed_at)

    with connect() as conn:
        if object_id is None:
            object_id = _resolve(conn, "objects", "object", obj)
        if object_id is None:
            raise UnknownName("Object not registered: {!r}".format(obj))

        place_id = _resolve(conn, "places", "place", place) if place else None
        if place and place_id is None:
            if strict_place:
                raise UnknownName("Place not registered: {!r}".format(place))
            reported = "reported location: {}".format(place)
            detail = "{} | {}".format(reported, detail) if detail else reported

        person_id = _resolve(conn, "people", "person", person) if person else None
        camera_id = _resolve(conn, "cameras", "camera", camera) if camera else None

        cur = conn.execute("""
            INSERT INTO observations
                (object_id, place_id, person_id, camera_id, evidence_id,
                 confidence, source, detail, observed_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (object_id, place_id, person_id, camera_id, evidence_id,
              confidence, source, detail, observed_at, now()))
        observation_id = cur.lastrowid

    return read_observation(observation_id)


# --------------------------------------------------------------------------
# Reading memory
# --------------------------------------------------------------------------

_SELECT = """
    SELECT obs.id, obs.observed_at, obs.confidence, obs.source, obs.detail,
           obs.object_id, o.name  AS object,
           obs.place_id,  pl.name AS place, pl.kind AS place_kind,
           obs.person_id, pe.name AS person,
           obs.camera_id, c.name  AS camera,
           obs.evidence_id, e.filename AS evidence
    FROM observations obs
    JOIN objects  o  ON o.id  = obs.object_id
    LEFT JOIN places  pl ON pl.id = obs.place_id
    LEFT JOIN people  pe ON pe.id = obs.person_id
    LEFT JOIN cameras c  ON c.id  = obs.camera_id
    LEFT JOIN evidence e ON e.id  = obs.evidence_id
"""


def describe_location(row):
    """The human-readable answer to 'where is it?'."""
    if row.get("place"):
        return row["place"]
    if row.get("person"):
        return "with {}".format(row["person"])
    return "unknown"


def _decorate(row):
    item = dict(row)
    item["location"] = describe_location(item)
    return item


def read_observation(observation_id):
    with connect() as conn:
        row = conn.execute(
            _SELECT + " WHERE obs.id = ?", (observation_id,)
        ).fetchone()
        return _decorate(row) if row else None


def last_seen(object_id):
    """Most recent observation of an object, with its evidence."""
    with connect() as conn:
        row = conn.execute(_SELECT + """
            WHERE obs.object_id = ?
            ORDER BY obs.observed_at DESC, obs.id DESC
            LIMIT 1
        """, (object_id,)).fetchone()
        return _decorate(row) if row else None


def timeline(object_id, limit=100):
    """The most recent `limit` observations for one object, oldest first."""
    with connect() as conn:
        rows = conn.execute(_SELECT + """
            WHERE obs.object_id = ?
            ORDER BY obs.observed_at DESC, obs.id DESC
            LIMIT ?
        """, (object_id, limit)).fetchall()
    return [_decorate(r) for r in reversed(rows)]


def spans(observations):
    """Collapse consecutive observations at one location into periods.

    The read-side form of event compression: a new span starts only when the
    reported location actually changes.
    """
    result = []
    for item in observations:
        key = (item.get("place_id"), item.get("person_id"), item["location"])

        if result and result[-1]["_key"] == key:
            span = result[-1]
            span["until"] = item["observed_at"]
            span["observation_count"] += 1
            span["last_observation_id"] = item["id"]
            span["evidence"] = item.get("evidence") or span["evidence"]
            if item.get("confidence") is not None:
                span["max_confidence"] = max(
                    span["max_confidence"] or 0.0, item["confidence"]
                )
            continue

        result.append({
            "_key": key,
            "location": item["location"],
            "place": item.get("place"),
            "person": item.get("person"),
            "since": item["observed_at"],
            "until": item["observed_at"],
            "observation_count": 1,
            "first_observation_id": item["id"],
            "last_observation_id": item["id"],
            "evidence": item.get("evidence"),
            "max_confidence": item.get("confidence"),
        })

    for span in result:
        span.pop("_key")
    return result


def objects_in_place(place_id):
    """Objects whose most recent observation puts them in this place."""
    with connect() as conn:
        rows = conn.execute("""
            SELECT o.id AS object_id, o.name AS object, latest.observed_at,
                   latest.confidence, e.filename AS evidence
            FROM objects o
            JOIN observations latest ON latest.id = (
                SELECT id FROM observations
                WHERE object_id = o.id
                ORDER BY observed_at DESC, id DESC
                LIMIT 1
            )
            LEFT JOIN evidence e ON e.id = latest.evidence_id
            WHERE latest.place_id = ?
            ORDER BY latest.observed_at DESC
        """, (place_id,)).fetchall()
        return [dict(r) for r in rows]


def recent_observations(limit=20):
    with connect() as conn:
        rows = conn.execute(
            _SELECT + " ORDER BY obs.observed_at DESC, obs.id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [_decorate(r) for r in rows]


def latest_perception():
    """The most recent frame interpretation, for the live dashboard panel."""
    with connect() as conn:
        row = conn.execute("""
            SELECT p.summary, p.raw_text, p.error, p.provider, p.model,
                   e.filename, e.size_bytes, e.captured_at, c.name AS camera
            FROM perceptions p
            LEFT JOIN evidence e ON e.id = p.evidence_id
            LEFT JOIN cameras  c ON c.id = e.camera_id
            ORDER BY p.id DESC LIMIT 1
        """).fetchone()
        return dict(row) if row else None


def stats():
    with connect() as conn:
        row = conn.execute("""
            SELECT (SELECT COUNT(*) FROM objects)      AS objects,
                   (SELECT COUNT(*) FROM places)       AS places,
                   (SELECT COUNT(*) FROM observations) AS observations,
                   (SELECT COUNT(*) FROM evidence)     AS evidence
        """).fetchone()
        return dict(row)
