"""End-to-end: HTTP in, memory out - including a fake camera frame."""

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from laptop import memory
from laptop.app import app


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


def jpeg(color=(120, 140, 160)):
    buffer = io.BytesIO()
    Image.new("RGB", (640, 480), color).save(buffer, format="JPEG")
    return buffer.getvalue()


def test_register_then_observe_then_ask(client):
    client.post("/objects", json={"name": "Dad's watch", "owner": "Dad",
                                  "aliases": ["watch"]})
    client.post("/places", json={"name": "kitchen counter", "kind": "landmark"})

    created = client.post("/observations", json={
        "object": "watch",
        "place": "kitchen counter",
        "confidence": 0.9,
        "source": "manual",
        "observed_at": "2026-03-04T08:10:00",
    })
    assert created.status_code == 201

    object_id = created.json()["object_id"]
    answer = client.get("/objects/{}/last-seen".format(object_id)).json()

    assert answer["found"] is True
    assert "kitchen counter" in answer["answer"]
    assert answer["observation"]["confidence"] == 0.9


def test_query_by_name_and_by_alias(client):
    client.post("/objects", json={"name": "Dad's watch", "aliases": ["watch"]})
    client.post("/places", json={"name": "coffee table", "kind": "landmark"})
    client.post("/observations", json={"object": "Dad's watch",
                                       "place": "coffee table"})

    by_name = client.get("/query/last-seen", params={"object": "Dad's watch"})
    by_alias = client.get("/query/last-seen", params={"object": "watch"})

    assert by_name.status_code == by_alias.status_code == 200
    assert by_name.json()["answer"] == by_alias.json()["answer"]


def test_asking_about_an_unknown_object_is_a_clear_404(client):
    response = client.get("/query/last-seen", params={"object": "spaceship"})

    assert response.status_code == 404
    assert "spaceship" in response.json()["detail"]


def test_object_never_seen_reports_that_plainly(client):
    created = client.post("/objects", json={"name": "hearing aid"})
    object_id = created.json()["id"]

    answer = client.get("/objects/{}/last-seen".format(object_id)).json()

    assert answer["found"] is False
    assert "not been seen" in answer["answer"]


def test_observation_for_unregistered_object_is_refused(client):
    response = client.post("/observations", json={"object": "unicorn"})

    assert response.status_code == 404


def test_bad_timestamp_is_a_400(client):
    client.post("/objects", json={"name": "mug"})

    response = client.post("/observations",
                           json={"object": "mug", "observed_at": "this morning"})

    assert response.status_code == 400


def test_camera_frame_stores_evidence_and_remembers(client):
    client.post("/objects", json={"name": "Dad's watch"})
    client.post("/places", json={"name": "kitchen", "kind": "room"})

    response = client.post("/camera/frame?camera=esp32cam-1", content=jpeg(),
                           headers={"Content-Type": "image/jpeg"})

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["observations"] == 1

    # The snapshot is retrievable, and memory points at it.
    snapshot = client.get("/captures/" + body["evidence"])
    assert snapshot.status_code == 200
    assert snapshot.headers["content-type"] == "image/jpeg"

    observation = memory.last_seen(memory.resolve_object("Dad's watch"))
    assert observation["evidence"] == body["evidence"]
    assert observation["camera"] == "esp32cam-1"
    assert observation["source"] == "vlm"


def test_camera_frame_with_no_registry_still_keeps_the_frame(client):
    response = client.post("/camera/frame", content=jpeg(),
                           headers={"Content-Type": "image/jpeg"})

    assert response.status_code == 200
    assert response.json()["observations"] == 0
    assert memory.stats()["evidence"] == 1


def test_empty_and_corrupt_frames_are_rejected(client):
    assert client.post("/camera/frame", content=b"").status_code == 400
    assert client.post("/camera/frame", content=b"not a jpeg").status_code == 400


def test_capture_path_traversal_is_blocked(client):
    response = client.get("/captures/..%2F..%2Fmemory.py")

    assert response.status_code == 404


def test_timeline_returns_observations_and_spans(client):
    client.post("/objects", json={"name": "watch"})
    client.post("/places", json={"name": "kitchen"})
    for minute in ("00", "05"):
        client.post("/observations", json={
            "object": "watch", "place": "kitchen",
            "observed_at": "2026-03-04T09:{}:00".format(minute),
        })

    object_id = memory.resolve_object("watch")
    body = client.get("/objects/{}/timeline".format(object_id)).json()

    assert len(body["observations"]) == 2
    assert len(body["spans"]) == 1
    assert body["spans"][0]["observation_count"] == 2


def test_status_reports_the_live_frame(client):
    client.post("/objects", json={"name": "watch"})
    client.post("/camera/frame", content=jpeg(),
                headers={"Content-Type": "image/jpeg"})

    status = client.get("/api/status").json()

    assert status["provider"] == "mock"
    assert status["latest"]["filename"]
    assert status["stats"]["observations"] == 1


def test_dashboard_is_served(client):
    response = client.get("/")

    assert response.status_code == 200
    assert "Visual Memory" in response.text
