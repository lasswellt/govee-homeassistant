"""Tests for the Tap-to-Run (exec-plat/home) parser."""

from __future__ import annotations

import dataclasses
import json

import pytest

from custom_components.govee.models.one_click import OneClick, parse_one_clicks

MSG_A = '{"msg":{"cmd":"turn","data":{"val":1},"cmdVersion":0,"type":1}}'
MSG_B = '{"msg":{"cmd":"brightness","data":{"val":50},"cmdVersion":0,"type":1}}'
MSG_DICT = {"msg": {"cmd": "turn", "data": {"val": 0}}}


def _step(topic: str, *msgs: object) -> dict:
    return {
        "deviceObj": {"topic": topic, "sku": "H6008", "device": "AA:BB"},
        "rule": [{"iotMsg": m, "blueMsg": "xx"} for m in msgs],
    }


BODY = {
    "data": {
        "components": [
            {
                "groupId": 7,
                "groupName": "Evening",
                "oneClicks": [
                    {"presetId": 11, "name": "Movie", "iotRules": [_step("GD/a", MSG_A), _step("GD/b", MSG_B)]},
                    {"presetId": 12, "name": "Dict", "iotRules": [_step("GD/a", MSG_DICT)]},
                    {"presetId": 13, "name": "BLE", "iotRules": [{"deviceObj": {}, "rule": [{"blueMsg": "x"}]}]},
                    {"presetId": 14, "name": "Rules only", "execRules": [{"a": 1}], "iotRules": []},
                    "garbage",
                    {"presetId": 11, "name": "Movie", "iotRules": [_step("GD/a", MSG_A), _step("GD/b", MSG_B)]},
                    {"name": "No preset", "iotRules": [_step("GD/c", MSG_A)]},
                ],
            },
            "not a component",
            {"name": "Other", "oneClicks": "bad"},
        ]
    }
}


def test_parse_full_body() -> None:
    result = parse_one_clicks(BODY)
    assert [oc.name for oc in result.one_clicks] == ["Movie", "Dict", "No preset"]
    assert result.skipped == 4  # BLE, rules only, garbage, exact repeat of Movie
    movie = result.one_clicks[0]
    assert movie.id == "7_11"
    assert movie.group_name == "Evening"
    assert [s.topic for s in movie.steps] == ["GD/a", "GD/b"]
    assert [s.payload for s in movie.steps] == [MSG_A, MSG_B]
    assert movie.steps[0].sku == "H6008"
    assert movie.steps[0].device == "AA:BB"


def test_dict_iotmsg_serialised() -> None:
    step = parse_one_clicks(BODY).one_clicks[1].steps[0]
    assert json.loads(step.payload) == MSG_DICT


def test_fallback_id_deterministic() -> None:
    first = parse_one_clicks(BODY).one_clicks[2]
    second = parse_one_clicks(BODY).one_clicks[2]
    assert first.id == second.id
    assert first.id.startswith("oc_")
    assert first.id != parse_one_clicks(BODY).one_clicks[0].id


@pytest.mark.parametrize("body", [None, [], "x", 3, {}, {"data": None}, {"data": {"components": "x"}}])
def test_non_dict_or_empty_body(body: object) -> None:
    result = parse_one_clicks(body)
    assert result.one_clicks == ()
    assert result.skipped == 0


def test_frozen() -> None:
    one_click = parse_one_clicks(BODY).one_clicks[0]
    assert isinstance(one_click, OneClick)
    with pytest.raises(dataclasses.FrozenInstanceError):
        one_click.name = "x"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        one_click.steps[0].topic = "x"  # type: ignore[misc]


def test_malformed_steps_are_dropped() -> None:
    # Every malformed iotRules / rule shape is skipped without raising; only the
    # one well-formed step survives, and a oneClick left with none is counted.
    rules = [
        "not a dict",
        {"deviceObj": "not a dict", "rule": [{"iotMsg": MSG_A}]},
        {"deviceObj": {"topic": True}, "rule": [{"iotMsg": MSG_A}]},
        {"deviceObj": {"topic": "GD/x"}, "rule": "not a list"},
        {"deviceObj": {"topic": "GD/x"}, "rule": ["not a dict", {"iotMsg": "   "}, {"iotMsg": {}}, {"iotMsg": 5}]},
        {"deviceObj": {"topic": 42}, "rule": [{"iotMsg": MSG_B}]},
    ]
    body = {
        "data": {
            "components": [
                {
                    "groupId": 1,
                    "oneClicks": [
                        {"presetId": 1, "name": "Mixed", "iotRules": rules},
                        {"presetId": 2, "name": "Bad rules", "iotRules": "not a list"},
                        {"presetId": 3, "name": "   ", "iotRules": [_step("GD/a", MSG_A)]},
                    ],
                }
            ]
        }
    }
    result = parse_one_clicks(body)
    assert [oc.name for oc in result.one_clicks] == ["Mixed"]
    (step,) = result.one_clicks[0].steps
    assert step.topic == "42"
    assert step.payload == MSG_B
    assert step.sku is None and step.device is None
    assert result.skipped == 2


def _shared_preset_body(*entries: tuple[str, str]) -> dict:
    """Every Tap-to-Run under the same groupId and presetId, as on the #328 account."""
    return {
        "data": {
            "components": [
                {
                    "groupId": 5,
                    "groupName": "Home",
                    "oneClicks": [
                        {"presetId": 0, "name": name, "iotRules": [_step(topic, MSG_A)]} for name, topic in entries
                    ],
                }
            ]
        }
    }


def test_shared_preset_id_keeps_every_one_click() -> None:
    # #328 / #288: four Tap-to-Runs reported "1 parsed, 3 skipped". Different
    # Tap-to-Runs sharing an id pair all survive, each with its own id.
    body = _shared_preset_body(("Alle_Herbst2", "GD/a"), ("Test_HA", "GD/b"), ("Test_HA2", "GD/c"), ("Night", "GD/d"))
    result = parse_one_clicks(body)
    assert [oc.name for oc in result.one_clicks] == ["Alle_Herbst2", "Test_HA", "Test_HA2", "Night"]
    assert result.skipped == 0
    ids = [oc.id for oc in result.one_clicks]
    assert len(set(ids)) == 4
    assert all(i.startswith("oc_") for i in ids)
    # Ids depend on content, not on list order.
    reordered = _shared_preset_body(
        ("Night", "GD/d"), ("Test_HA2", "GD/c"), ("Test_HA", "GD/b"), ("Alle_Herbst2", "GD/a")
    )
    assert {oc.name: oc.id for oc in parse_one_clicks(reordered).one_clicks} == {
        oc.name: oc.id for oc in result.one_clicks
    }


def test_shared_preset_id_and_name_split_by_steps() -> None:
    body = _shared_preset_body(("Copy", "GD/a"), ("Copy", "GD/b"))
    result = parse_one_clicks(body)
    assert [oc.name for oc in result.one_clicks] == ["Copy", "Copy"]
    assert result.one_clicks[0].id != result.one_clicks[1].id
    assert result.skipped == 0


def test_same_content_under_two_preset_ids_kept_once() -> None:
    # Identical group, name and steps under colliding preset pairs collapse to one scene.
    body = {
        "data": {
            "components": [
                {
                    "groupId": 5,
                    "groupName": "Home",
                    "oneClicks": [
                        {"presetId": 1, "name": "A", "iotRules": [_step("GD/a", MSG_A)]},
                        {"presetId": 1, "name": "A", "iotRules": [_step("GD/b", MSG_A)]},
                        {"presetId": 2, "name": "A", "iotRules": [_step("GD/a", MSG_A)]},
                        {"presetId": 2, "name": "B", "iotRules": [_step("GD/a", MSG_A)]},
                    ],
                }
            ]
        }
    }
    result = parse_one_clicks(body)
    assert [oc.name for oc in result.one_clicks] == ["A", "A", "B"]
    assert result.skipped == 1
