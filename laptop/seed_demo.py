"""Seed the memory service with the project brief's first coding exercise.

    08:00 - Dad's watch - coffee table
    08:05 - Dad's watch - Dad's hand
    08:10 - Dad's watch - kitchen counter

Then answer: "Where was Dad's watch last seen?"

Run it before touching a camera. If this works, the core memory loop exists.

    python -m laptop.seed_demo
"""

from datetime import date, datetime, time, timedelta

from . import memory

OBJECT = "Dad's watch"
OWNER = "Dad"

PLACES = [
    ("living room", "room", []),
    ("kitchen", "room", []),
    ("coffee table", "landmark", ["the coffee table", "living room table"]),
    ("kitchen counter", "landmark", ["counter", "kitchen worktop"]),
]

# (time, place, person, confidence, detail)
SCRIPT = [
    (time(8, 0), "coffee table", None, 0.91, "flat, face up, near the remote"),
    (time(8, 5), None, OWNER, 0.78, "on his left wrist"),
    (time(8, 10), "kitchen counter", None, 0.88, "beside the kettle"),
]


def last_morning():
    """The most recent morning this script's 08:00-08:10 window has passed.

    Seeding today would file the sightings in the future if you run this
    before breakfast, and a memory of something that has not happened yet is
    worse than no memory at all.
    """
    today = date.today()
    if datetime.now() >= datetime.combine(today, SCRIPT[-1][0]):
        return today
    return today - timedelta(days=1)


def seed(day=None):
    day = day or last_morning()
    memory.init_db()

    memory.register_person(OWNER)
    for name, kind, aliases in PLACES:
        memory.register_place(name, kind=kind, aliases=aliases)

    memory.register_camera("demo-camera", place="living room")

    object_id = memory.register_object(
        OBJECT, owner=OWNER,
        description="Steel wristwatch with a brown leather strap.",
        aliases=["watch", "wristwatch", "dads watch", "the watch"],
    )

    # Re-running should replay the morning, not stack three copies of it.
    with memory.connect() as conn:
        conn.execute(
            "DELETE FROM observations WHERE object_id = ? AND source = 'demo'",
            (object_id,),
        )

    for clock, place, person, confidence, detail in SCRIPT:
        memory.record_observation(
            object_id=object_id,
            place=place,
            person=person,
            camera="demo-camera",
            confidence=confidence,
            detail=detail,
            source="demo",
            observed_at=datetime.combine(day, clock),
        )

    return object_id


def clock(iso):
    """Stored timestamps are UTC; a human reading the console wants local."""
    return datetime.fromisoformat(iso).astimezone().strftime("%a %H:%M")


def main():
    object_id = seed()

    print("Seeded {} observations for {}.\n".format(len(SCRIPT), OBJECT))

    print("Timeline")
    observations = memory.timeline(object_id)
    for item in observations:
        print("  {}  {:<18} {}".format(
            clock(item["observed_at"]), item["location"], item["detail"] or ""))

    print("\nCompressed into location spans")
    for span in memory.spans(observations):
        count = span["observation_count"]
        print("  {:<18} {} -> {}  ({} observation{})".format(
            span["location"], clock(span["since"]), clock(span["until"]),
            count, "" if count == 1 else "s"))

    answer = memory.last_seen(object_id)
    print("\nQ: Where was {} last seen?".format(OBJECT))
    print("A: {} at {} (confidence {:.0%}), snapshot: {}".format(
        answer["location"], clock(answer["observed_at"]), answer["confidence"],
        answer["evidence"] or "none - this is seeded data"))


if __name__ == "__main__":
    main()
