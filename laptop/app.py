"""FastAPI application.

Three responsibilities, kept apart on purpose:

  * ingestion  - accept a frame from a camera, store it as evidence
  * perception - ask a vision model what is in that frame (perception.py)
  * memory     - store observations and answer questions (memory.py)

The ingest endpoint is a *client* of the memory service, exactly like the
dashboard is. Nothing about remembering depends on which model produced the
observation.
"""

import os
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import memory, perception

BASE = Path(__file__).resolve().parent
load_dotenv(BASE / ".env")

CAPTURE_DIR = Path(os.getenv("CAPTURE_DIR") or (BASE / "captures"))
STATIC_DIR = BASE / "static"
DEFAULT_CAMERA = os.getenv("DEFAULT_CAMERA_NAME", "esp32cam-1")
# 0 keeps every snapshot. Anything else caps the number of files on disk.
CAPTURE_RETENTION = int(os.getenv("CAPTURE_RETENTION", "0"))


@asynccontextmanager
async def lifespan(_app):
    CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
    memory.init_db()
    yield


app = FastAPI(title="Visual Memory Engine - ESP32-CAM prototype",
              lifespan=lifespan)


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# --------------------------------------------------------------------------
# Request bodies
# --------------------------------------------------------------------------

class ObjectIn(BaseModel):
    name: str
    owner: Optional[str] = None
    description: Optional[str] = None
    aliases: List[str] = []


class PlaceIn(BaseModel):
    name: str
    kind: str = "room"
    aliases: List[str] = []


class PersonIn(BaseModel):
    name: str
    aliases: List[str] = []


class CameraIn(BaseModel):
    name: str
    place: Optional[str] = None


class ObservationIn(BaseModel):
    object: Optional[str] = None
    object_id: Optional[int] = None
    place: Optional[str] = None
    person: Optional[str] = None
    camera: Optional[str] = None
    confidence: Optional[float] = None
    detail: Optional[str] = None
    source: str = "manual"
    observed_at: Optional[str] = None
    evidence_id: Optional[int] = None


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def _human_time(iso):
    if not iso:
        return "unknown time"
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%a %d %b, %H:%M")
    except ValueError:
        return iso


def _phrase(observation):
    """Turn one observation into the sentence a caregiver actually wants."""
    where = observation["location"]
    if observation.get("place"):
        article = "" if where.lower().startswith("the ") else "the "
        where = "at " + article + where
    return "{} was last seen {} on {}.".format(
        observation["object"], where, _human_time(observation["observed_at"])
    )


def _require_object(object_id):
    obj = memory.get_object(object_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Object not registered")
    return obj


def _prune_captures():
    if CAPTURE_RETENTION <= 0:
        return
    files = sorted(CAPTURE_DIR.glob("*.jpg"), key=lambda p: p.stat().st_mtime)
    for path in files[:-CAPTURE_RETENTION]:
        path.unlink(missing_ok=True)


# --------------------------------------------------------------------------
# Dashboard and evidence
# --------------------------------------------------------------------------

@app.get("/")
def dashboard():
    index = STATIC_DIR / "index.html"
    if not index.exists():
        return JSONResponse({"error": "dashboard not installed"}, status_code=500)
    return FileResponse(index, media_type="text/html")


@app.get("/health")
def health():
    return {"ok": True, "provider": os.getenv("VLM_PROVIDER", "mock")}


@app.get("/captures/{filename}")
def capture(filename: str):
    path = (CAPTURE_DIR / Path(filename).name).resolve()
    if path.parent != CAPTURE_DIR.resolve() or not path.exists():
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return FileResponse(path, media_type="image/jpeg")


@app.get("/api/status")
def status():
    return {
        "provider": os.getenv("VLM_PROVIDER", "mock"),
        "model": os.getenv("VLM_MODEL") or None,
        "stats": memory.stats(),
        "latest": memory.latest_perception(),
        "recent_observations": memory.recent_observations(limit=12),
    }


# --------------------------------------------------------------------------
# Registry
# --------------------------------------------------------------------------

@app.get("/objects")
def get_objects():
    return memory.list_objects()


@app.post("/objects", status_code=201)
def post_object(body: ObjectIn):
    object_id = memory.register_object(
        body.name, owner=body.owner, description=body.description,
        aliases=body.aliases,
    )
    return memory.get_object(object_id)


@app.get("/places")
def get_places():
    return memory.list_places()


@app.post("/places", status_code=201)
def post_place(body: PlaceIn):
    place_id = memory.register_place(body.name, kind=body.kind,
                                     aliases=body.aliases)
    return {"id": place_id, "name": body.name, "kind": body.kind}


@app.get("/people")
def get_people():
    return memory.list_people()


@app.post("/people", status_code=201)
def post_person(body: PersonIn):
    person_id = memory.register_person(body.name, aliases=body.aliases)
    return {"id": person_id, "name": body.name}


@app.get("/cameras")
def get_cameras():
    return memory.list_cameras()


@app.post("/cameras", status_code=201)
def post_camera(body: CameraIn):
    camera_id = memory.register_camera(body.name, place=body.place)
    return {"id": camera_id, "name": body.name, "place": body.place}


# --------------------------------------------------------------------------
# Memory API
# --------------------------------------------------------------------------

@app.post("/observations", status_code=201)
def post_observation(body: ObservationIn):
    try:
        return memory.record_observation(
            obj=body.object, object_id=body.object_id, place=body.place,
            person=body.person, camera=body.camera, confidence=body.confidence,
            detail=body.detail, source=body.source,
            observed_at=body.observed_at, evidence_id=body.evidence_id,
        )
    except memory.UnknownName as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/objects/{object_id}/last-seen")
def get_last_seen(object_id: int):
    obj = _require_object(object_id)
    observation = memory.last_seen(object_id)

    if not observation:
        return {
            "object": obj,
            "found": False,
            "answer": "{} has not been seen yet.".format(obj["name"]),
            "observation": None,
        }

    return {
        "object": obj,
        "found": True,
        "answer": _phrase(observation),
        "observation": observation,
    }


@app.get("/objects/{object_id}/timeline")
def get_timeline(object_id: int, limit: int = Query(100, ge=1, le=1000)):
    obj = _require_object(object_id)
    observations = memory.timeline(object_id, limit=limit)
    return {
        "object": obj,
        "observations": observations,
        "spans": memory.spans(observations),
    }


@app.get("/places/{place_id}/objects")
def get_place_objects(place_id: int):
    return memory.objects_in_place(place_id)


@app.get("/query/last-seen")
def query_last_seen(object: str = Query(..., min_length=1)):
    """Name-based lookup, for the dashboard's question box."""
    object_id = memory.resolve_object(object)
    if object_id is None:
        raise HTTPException(
            status_code=404,
            detail="I do not know an object called {!r}. Register it first."
                   .format(object),
        )
    return get_last_seen(object_id)


# --------------------------------------------------------------------------
# Camera ingestion
# --------------------------------------------------------------------------

def _process_frame(raw, camera_name):
    """Blocking work for one frame: store evidence, perceive, remember."""
    image_bytes = perception.normalize_image(raw)

    stamp = time.strftime("%Y%m%d_%H%M%S")
    filename = "{}_{:03d}.jpg".format(stamp, int(time.time() * 1000) % 1000)
    (CAPTURE_DIR / filename).write_bytes(image_bytes)
    _prune_captures()

    evidence_id = memory.record_evidence(
        filename, size_bytes=len(image_bytes), camera=camera_name
    )

    registry = memory.registry_summary()
    result = perception.interpret(image_bytes, registry)

    memory.record_perception(
        evidence_id, provider=result["provider"], model=result["model"],
        summary=result["summary"], raw_text=result["raw_text"],
        error=result["error"],
    )

    recorded, skipped = [], []
    for item in result["observations"]:
        try:
            recorded.append(memory.record_observation(
                obj=item["object"], place=item["place"], person=item["person"],
                camera=camera_name, confidence=item["confidence"],
                detail=item["detail"], source="vlm", evidence_id=evidence_id,
            ))
        except memory.UnknownName:
            # The model named something outside the registry. Keep the frame,
            # drop the claim.
            skipped.append(item["object"])

    return {
        "ok": result["error"] is None,
        "evidence": filename,
        "evidence_id": evidence_id,
        "summary": result["summary"],
        "error": result["error"],
        "observations": recorded,
        "unregistered": skipped,
    }


@app.post("/camera/frame")
async def receive_frame(request: Request,
                        camera: Optional[str] = Query(None)):
    raw = await request.body()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty body")

    camera_name = (camera or request.headers.get("X-Camera-Name")
                   or DEFAULT_CAMERA)

    try:
        result = await run_in_threadpool(_process_frame, raw, camera_name)
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail="{}: {}".format(type(exc).__name__, exc),
        )

    # Keep the reply small: the ESP32 prints it to the serial monitor.
    return {
        "ok": result["ok"],
        "evidence": result["evidence"],
        "observations": len(result["observations"]),
        "summary": (result["summary"] or "")[:180],
        "error": result["error"],
    }
