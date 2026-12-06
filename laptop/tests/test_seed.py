"""The demo seed must not file sightings in the future."""

from datetime import date, datetime, timedelta

from laptop import memory, seed_demo


def test_seeded_observations_are_always_in_the_past():
    object_id = seed_demo.seed()

    latest = memory.last_seen(object_id)["observed_at"]

    assert datetime.fromisoformat(latest) <= datetime.now().astimezone()


def test_last_morning_falls_back_to_yesterday_before_breakfast():
    today = date.today()
    chosen = seed_demo.last_morning()

    if datetime.now() >= datetime.combine(today, seed_demo.SCRIPT[-1][0]):
        assert chosen == today
    else:
        assert chosen == today - timedelta(days=1)
