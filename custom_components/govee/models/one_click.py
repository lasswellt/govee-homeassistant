"""Tap-to-Run (one-click) models parsed from the account ``exec-plat/home`` response."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class OneClickStep:
    """One AWS IoT publish of a Tap-to-Run.

    Attributes:
        topic: Device MQTT topic the message is published to.
        payload: The ``iotMsg`` string exactly as received (never re-serialised).
        sku: Device SKU, for counting only.
        device: Device id, for counting only.
    """

    topic: str
    payload: str
    sku: str | None = None
    device: str | None = None


@dataclass(frozen=True)
class OneClick:
    """A Tap-to-Run with at least one topic-bearing step."""

    id: str
    name: str
    group_name: str | None
    steps: tuple[OneClickStep, ...]


@dataclass(frozen=True)
class OneClickParseResult:
    """Parsed Tap-to-Runs plus the count of entries that could not be used."""

    one_clicks: tuple[OneClick, ...] = ()
    skipped: int = 0


def _text(value: object) -> str | None:
    """Return a non-empty string for str/int values, else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and value.strip():
        return value
    return None


def _first(*values: object) -> str | None:
    """Return the first value that coerces to a non-empty string."""
    for value in values:
        text = _text(value)
        if text is not None:
            return text
    return None


def _payload(value: object) -> str | None:
    """Return the iotMsg as a string; dicts are serialised, anything else is rejected."""
    if isinstance(value, str):
        return value if value.strip() else None
    if isinstance(value, dict) and value:
        return json.dumps(value, separators=(",", ":"))
    return None


def _parse_steps(iot_rules: object) -> tuple[OneClickStep, ...]:
    """Walk ``iotRules[]`` into ordered steps, dropping entries without topic or message."""
    steps: list[OneClickStep] = []
    if not isinstance(iot_rules, list):
        return ()
    for iot_rule in iot_rules:
        if not isinstance(iot_rule, dict):
            continue
        device_obj = iot_rule.get("deviceObj")
        if not isinstance(device_obj, dict):
            continue
        topic = _text(device_obj.get("topic"))
        rules = iot_rule.get("rule")
        if topic is None or not isinstance(rules, list):
            continue
        for rule in rules:
            if not isinstance(rule, dict):
                continue
            payload = _payload(rule.get("iotMsg"))
            if payload is None:
                continue
            steps.append(
                OneClickStep(
                    topic=topic,
                    payload=payload,
                    sku=_text(device_obj.get("sku")),
                    device=_text(device_obj.get("device")),
                )
            )
    return tuple(steps)


def _stable_id(one_click: dict[str, Any], component: dict[str, Any], name: str, group_name: str | None) -> str:
    """Build the stable id: groupId_presetId, else a deterministic hash of group name and name."""
    preset_id = _first(one_click.get("presetId"), one_click.get("id"))
    group_id = _first(one_click.get("groupId"), component.get("groupId"))
    if preset_id is not None and group_id is not None:
        return f"{group_id}_{preset_id}"
    digest = hashlib.sha1(f"{group_name or ''}\0{name}".encode(), usedforsecurity=False).hexdigest()
    return f"oc_{digest[:12]}"


def parse_one_clicks(body: Any) -> OneClickParseResult:
    """Parse an ``exec-plat/home`` response body into Tap-to-Runs.

    Never raises on shape problems. A oneClick with no valid step, a malformed
    entry, or a duplicate id is skipped and counted.

    Args:
        body: Decoded JSON response.

    Returns:
        The usable one-clicks and the number skipped.
    """
    if not isinstance(body, dict):
        return OneClickParseResult()
    data = body.get("data")
    components = data.get("components") if isinstance(data, dict) else None
    if not isinstance(components, list):
        return OneClickParseResult()

    found: list[OneClick] = []
    seen: set[str] = set()
    skipped = 0
    for component in components:
        if not isinstance(component, dict):
            continue
        entries = component.get("oneClicks")
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                skipped += 1
                continue
            steps = _parse_steps(entry.get("iotRules"))
            name = _first(entry.get("name"))
            if not steps or name is None:
                skipped += 1
                continue
            group_name = _first(entry.get("groupName"), component.get("groupName"), component.get("name"))
            one_click_id = _stable_id(entry, component, name, group_name)
            if one_click_id in seen:
                skipped += 1
                continue
            seen.add(one_click_id)
            found.append(OneClick(id=one_click_id, name=name, group_name=group_name, steps=steps))
    return OneClickParseResult(one_clicks=tuple(found), skipped=skipped)
