"""The memory loop, tested without a camera or a vision model."""

from datetime import date, datetime, time

import pytest

from laptop import memory, seed_demo


def test_brief_first_exercise_answers_last_seen():
    """08:00 coffee table -> 08:05 Dad's hand -> 08:10 kitchen counter."""
    object_id = seed_demo.seed(day=date(2026, 3, 4))

    answer = memory.last_seen(object_id)

    assert answer["location"] == "kitchen counter"
    assert answer["observed_at"].startswith("2026-03-04T") or \
           answer["observed_at"].startswith("2026-03-03T")  # UTC may shift day
    assert answer["confidence"] == pytest.approx(0.88)
    assert answer["detail"] == "beside the kettle"


def test_seed_is_idempotent():
    first = seed_demo.seed(day=date(2026, 3, 4))
    seed_demo.seed(day=date(2026, 3, 4))

    assert len(memory.timeline(first)) == 3


def test_timeline_is_oldest_first_and_holds_the_person_hop():
    object_id = seed_demo.seed(day=date(2026, 3, 4))

    locations = [item["location"] for item in memory.timeline(object_id)]

    assert locations == ["coffee table", "with Dad", "kitchen counter"]


def test_spans_collapse_repeated_sightings():
    memory.register_place("kitchen")
    object_id = memory.register_object("kettle")

    for minute in (0, 1, 2):
        memory.record_observation(
            object_id=object_id, place="kitchen", source="test",
            observed_at=datetime(2026, 3, 4, 9, minute),
        )
    memory.record_observation(
        object_id=object_id, place=None, person=None, source="test",
        observed_at=datetime(2026, 3, 4, 9, 3),
    )

    spans = memory.spans(memory.timeline(object_id))

    assert [s["location"] for s in spans] == ["kitchen", "unknown"]
    assert spans[0]["observation_count"] == 3
    assert spans[0]["since"] < spans[0]["until"]


def test_unregistered_object_is_refused():
    with pytest.raises(memory.UnknownName):
        memory.record_observation(obj="a thing nobody registered")


def test_unregistered_place_is_kept_as_text_not_invented():
    object_id = memory.register_object("keys")

    memory.record_observation(obj="keys", place="the shed", source="test")

    assert memory.list_places() == []
    observation = memory.last_seen(object_id)
    assert observation["place"] is None
    assert "the shed" in observation["detail"]


def test_aliases_resolve_to_the_registered_object():
    memory.register_object("Dad's watch", aliases=["watch", "wristwatch"])

    assert memory.resolve_object("WRISTWATCH") == memory.resolve_object("Dad's watch")
    assert memory.resolve_object("Dad's Watch") is not None
    assert memory.resolve_object("hat") is None


def test_timestamps_are_normalised_to_utc_so_ordering_holds():
    memory.register_place("hallway")
    memory.register_place("porch")
    object_id = memory.register_object("cane")

    # Same instant, written two ways; then a later one in a different offset.
    memory.record_observation(obj="cane", place="hallway", source="test",
                              observed_at="2026-03-04T10:00:00+08:00")
    memory.record_observation(obj="cane", place="porch", source="test",
                              observed_at="2026-03-04T03:30:00+00:00")

    assert memory.last_seen(object_id)["place"] == "porch"


def test_a_bad_timestamp_is_rejected_rather_than_stored():
    memory.register_object("mug")

    with pytest.raises(ValueError):
        memory.record_observation(obj="mug", observed_at="yesterday morning")


def test_objects_in_place_uses_only_the_latest_position():
    memory.register_place("kitchen")
    memory.register_place("bedroom")
    kitchen_id = memory.resolve_place("kitchen")
    memory.register_object("glasses")

    memory.record_observation(obj="glasses", place="kitchen", source="test",
                              observed_at=datetime(2026, 3, 4, 9, 0))
    memory.record_observation(obj="glasses", place="bedroom", source="test",
                              observed_at=datetime(2026, 3, 4, 9, 5))

    assert memory.objects_in_place(kitchen_id) == []


def test_evidence_is_linked_to_the_observation():
    memory.register_object("watch")
    evidence_id = memory.record_evidence("frame.jpg", size_bytes=1234,
                                         camera="esp32cam-1")

    memory.record_observation(obj="watch", source="test",
                              evidence_id=evidence_id)

    assert memory.last_seen(memory.resolve_object("watch"))["evidence"] == "frame.jpg"


def test_location_phrase_prefers_place_then_person():
    assert memory.describe_location({"place": "kitchen", "person": "Dad"}) == "kitchen"
    assert memory.describe_location({"place": None, "person": "Dad"}) == "with Dad"
    assert memory.describe_location({"place": None, "person": None}) == "unknown"


def test_registering_the_same_name_twice_updates_rather_than_duplicates():
    first = memory.register_object("watch")
    second = memory.register_object("Watch", owner="Dad")

    assert first == second
    assert memory.get_object(first)["owner"] == "Dad"


def test_time_of_day_survives_the_round_trip():
    memory.register_object("watch")
    memory.register_place("porch")
    memory.record_observation(obj="watch", place="porch", source="test",
                              observed_at=datetime.combine(date(2026, 3, 4),
                                                           time(8, 10)))

    stored = memory.last_seen(memory.resolve_object("watch"))["observed_at"]
    local = datetime.fromisoformat(stored).astimezone()

    assert (local.hour, local.minute) == (8, 10)
