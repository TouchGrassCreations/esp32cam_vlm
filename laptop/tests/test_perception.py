"""Parsing model output. Vision models are not reliably well-behaved."""

from laptop import perception


def test_plain_json_is_parsed():
    summary, observations = perception.parse_observations(
        '{"summary": "A watch on a table.",'
        ' "observations": [{"object": "Dad\'s watch", "place": "coffee table",'
        ' "confidence": 0.8}]}'
    )

    assert summary == "A watch on a table."
    assert observations[0]["object"] == "Dad's watch"
    assert observations[0]["place"] == "coffee table"
    assert observations[0]["confidence"] == 0.8


def test_fenced_json_with_chatter_around_it_is_parsed():
    summary, observations = perception.parse_observations(
        'Sure! Here is the JSON:\n```json\n'
        '{"summary": "Empty room.", "observations": []}\n```\nHope that helps.'
    )

    assert summary == "Empty room."
    assert observations == []


def test_unparseable_output_is_kept_as_a_summary_not_dropped():
    summary, observations = perception.parse_observations(
        "I can see a watch but I will not use JSON today."
    )

    assert "watch" in summary
    assert observations == []


def test_placeholder_values_become_none():
    _, observations = perception.parse_observations(
        '{"observations": [{"object": "watch", "place": "null",'
        ' "person": "unknown", "detail": ""}]}'
    )

    assert observations[0]["place"] is None
    assert observations[0]["person"] is None
    assert observations[0]["detail"] is None


def test_observations_without_an_object_are_discarded():
    _, observations = perception.parse_observations(
        '{"observations": [{"place": "kitchen"}, {"object": "watch"}]}'
    )

    assert len(observations) == 1
    assert observations[0]["object"] == "watch"


def test_confidence_is_clamped_and_bad_values_become_none():
    _, observations = perception.parse_observations(
        '{"observations": ['
        '{"object": "a", "confidence": 4},'
        '{"object": "b", "confidence": -1},'
        '{"object": "c", "confidence": "very sure"}]}'
    )

    assert [o["confidence"] for o in observations] == [1.0, 0.0, None]


def test_prompt_lists_only_registered_names():
    prompt = perception.build_prompt({
        "objects": [{"name": "Dad's watch"}],
        "places": [{"name": "kitchen"}, {"name": "coffee table"}],
        "people": [],
    })

    assert "Registered objects: Dad's watch" in prompt
    assert "Registered places: kitchen, coffee table" in prompt
    assert "Registered people: (none registered)" in prompt


def test_unknown_provider_is_reported_as_an_error_not_a_crash(monkeypatch):
    monkeypatch.setenv("VLM_PROVIDER", "telepathy")

    result = perception.interpret(b"", {"objects": [], "places": []})

    assert "telepathy" in result["error"]
    assert result["observations"] == []


def test_missing_api_key_names_the_setting_to_fix(monkeypatch):
    monkeypatch.setenv("VLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    monkeypatch.setenv("VLM_MODEL", "some/model")

    result = perception.interpret(b"", {"objects": [], "places": []})

    assert "OPENROUTER_API_KEY" in result["error"]
