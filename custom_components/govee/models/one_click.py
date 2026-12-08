"""Tap-to-Run (one-click) models parsed from the account ``exec-plat/home`` response."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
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


def _primary_id(one_click: dict[str, Any], component: dict[str, Any]) -> str | None:
    """Return ``groupId_presetId`` when both are present, else None."""
    preset_id = _first(one_click.get("presetId"), one_click.get("id"))
    group_id = _first(one_click.get("groupId"), component.get("groupId"))
    if preset_id is not None and group_id is not None:
        return f"{group_id}_{preset_id}"
    return None


def _hash_id(*parts: str) -> str:
    """Return a deterministic ``oc_`` id from the given text parts."""
    digest = hashlib.sha1("\0".join(parts).encode(), usedforsecurity=False).hexdigest()
    return f"oc_{digest[:12]}"


@dataclass(frozen=True)
class _Candidate:
    primary_id: str | None
    name: str
    group_name: str | None
    steps: tuple[OneClickStep, ...]

    @property
    def name_id(self) -> str:
        return _hash_id(self.group_name or "", self.name)

    @property
    def content_id(self) -> str:
        return _hash_id(self.group_name or "", self.name, *(f"{s.topic}\0{s.payload}" for s in self.steps))


def parse_one_clicks(body: Any) -> OneClickParseResult:
    """Parse an ``exec-plat/home`` response body into Tap-to-Runs.

    Never raises on shape problems. A oneClick with no valid step or a
    malformed entry is skipped and counted, and so is an exact repeat (same
    id, name and steps, as when one Tap-to-Run is listed in two components).

    The id is ``groupId_presetId`` when that pair is unique. Accounts where
    several different Tap-to-Runs share the pair (#328: only one of four was
    kept) fall back to a hash of group name and name, and to a hash of the
    steps as well when the names also repeat, so no Tap-to-Run is dropped.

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

    candidates: list[_Candidate] = []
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
            candidate = _Candidate(_primary_id(entry, component), name, group_name, steps)
            if candidate in candidates:
                skipped += 1
                continue
            candidates.append(candidate)

    primary_counts = Counter(c.primary_id for c in candidates if c.primary_id is not None)
    name_counts = Counter(c.name_id for c in candidates)
    found: list[OneClick] = []
    seen: set[str] = set()
    for candidate in candidates:
        if candidate.primary_id is not None and primary_counts[candidate.primary_id] == 1:
            one_click_id = candidate.primary_id
        elif name_counts[candidate.name_id] == 1:
            one_click_id = candidate.name_id
        else:
            one_click_id = candidate.content_id
        if one_click_id in seen:
            # Same group, name and steps under different preset ids: one scene is enough.
            skipped += 1
            continue
        seen.add(one_click_id)
        found.append(
            OneClick(id=one_click_id, name=candidate.name, group_name=candidate.group_name, steps=candidate.steps)
        )
    return OneClickParseResult(one_clicks=tuple(found), skipped=skipped)
