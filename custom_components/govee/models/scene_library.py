"""The Govee app's scene library (``appsku/v1/light-effect-libraries``).

A light running a scene names it in its AWS IoT pushes only by its BLE scene
code, in the ``aa 05 04 <code>`` mode report. The library is the app's public
catalog for one SKU and maps each code to the scene: its ``sceneId`` and
``scenceParamId`` (Govee's spelling) are matched to the ``id`` and ``paramId``
of the Developer API's ``lightScene`` options, then by name, so the light
shows the effect name its own effect list uses.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class LibraryScene:
    """One scene of the library, as a reported code names it.

    Attributes:
        scene_id: The library's ``sceneId``.
        param_id: The ``scenceParamId`` of the effect that carries the code, or None.
        name: The scene's name in the app.
        effect_data: The effect's base64 data (``scenceParam``), or "" when it has none.
        scene_type: The effect's ``sceneType``, which sets the layout of ``effect_data``.
    """

    scene_id: int
    param_id: int | None
    name: str
    # Not part of which scene this is, so two entries are compared without them.
    effect_data: str = field(default="", compare=False, repr=False)
    scene_type: int = field(default=0, compare=False)


@dataclass(frozen=True)
class ReportedScene:
    """The scene a light's reported scene code resolves to.

    Attributes:
        scene_id: The scene id as the integration stores it (``active_scene``).
        param_id: The scene variant's ``paramId``, or None.
        name: The scene's display name.
    """

    scene_id: str
    param_id: int | None
    name: str


def _as_int(value: Any) -> int | None:
    """An int from an int or a numeric string; None for anything else, bools included."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _scenes(data: Any) -> Iterable[dict[str, Any]]:
    """Every scene dict in a library response, across its categories."""
    inner = data.get("data") if isinstance(data, dict) else None
    categories = inner.get("categories") if isinstance(inner, dict) else None
    if not isinstance(categories, list):
        return
    for category in categories:
        scenes = category.get("scenes") if isinstance(category, dict) else None
        if not isinstance(scenes, list):
            continue
        for scene in scenes:
            if isinstance(scene, dict):
                yield scene


def _effect_data(effect: dict[str, Any], sku: str) -> str:
    """An effect's base64 data: the ``specialEffect`` entry for this SKU when there is one, else its own."""
    specials = effect.get("specialEffect")
    for special in specials if isinstance(specials, list) else []:
        if not isinstance(special, dict):
            continue
        skus = special.get("supportSku")
        data = special.get("scenceParam")
        if isinstance(skus, list) and sku in skus and isinstance(data, str) and data:
            return data
    data = effect.get("scenceParam")
    return data if isinstance(data, str) else ""


def parse_scene_library(data: Any, sku: str = "") -> dict[int, LibraryScene]:
    """Map each scene code in a library response to its scene; never raises on shape.

    The code sits on each of a scene's ``lightEffects`` (the scene-level
    ``sceneCode`` is usually 0, and is used only when no effect carries one).
    A code that two different entries share is dropped: it cannot say which
    of them runs. Codes of 0 or less name nothing.

    Args:
        data: The parsed JSON body.
        sku: The SKU the library was fetched for, to pick its own effect data.

    Returns:
        Scene code to scene.
    """
    found: dict[int, LibraryScene] = {}
    shared: set[int] = set()
    for scene in _scenes(data):
        scene_id = _as_int(scene.get("sceneId"))
        name = scene.get("sceneName")
        if scene_id is None or not isinstance(name, str) or not name.strip():
            continue
        entries: list[tuple[int, int | None, str, int]] = []
        effects = scene.get("lightEffects")
        for effect in effects if isinstance(effects, list) else []:
            if not isinstance(effect, dict):
                continue
            code = _as_int(effect.get("sceneCode"))
            if code is not None and code > 0:
                entries.append(
                    (
                        code,
                        _as_int(effect.get("scenceParamId")),
                        _effect_data(effect, sku.upper()),
                        _as_int(effect.get("sceneType")) or 0,
                    )
                )
        scene_code = _as_int(scene.get("sceneCode"))
        if not entries and scene_code is not None and scene_code > 0:
            entries.append((scene_code, None, "", 0))
        for code, param_id, effect_data, scene_type in entries:
            entry = LibraryScene(
                scene_id=scene_id,
                param_id=param_id,
                name=name.strip(),
                effect_data=effect_data,
                scene_type=scene_type,
            )
            if code in found and found[code] != entry:
                shared.add(code)
            found.setdefault(code, entry)
    for code in shared:
        del found[code]
    return found


def find_library_scene(
    library: Mapping[int, LibraryScene], scene_id: int, param_id: int | None
) -> tuple[int, LibraryScene] | None:
    """The code and library entry of a Developer API scene, or None when it is not certain.

    Args:
        library: Scene code to scene.
        scene_id: The Developer option's ``id``.
        param_id: The option's ``paramId``, or None when it has none; the id alone
            must then name a single entry.
    """
    found = [
        (code, scene)
        for code, scene in library.items()
        if scene.scene_id == scene_id and (param_id is None or scene.param_id == param_id)
    ]
    return found[0] if len(found) == 1 else None


def _option_ids(option: dict[str, Any]) -> tuple[Any, int | None]:
    """A Developer ``lightScene`` option's ``id`` and int ``paramId`` (None when absent or not an int)."""
    value = option.get("value")
    if not isinstance(value, dict):
        return None, None
    param_id = value.get("paramId")
    if not isinstance(param_id, int) or isinstance(param_id, bool):
        param_id = None
    return value.get("id"), param_id


def match_developer_scene(scene: LibraryScene, options: Iterable[dict[str, Any]]) -> ReportedScene:
    """The Developer API option a library scene is, so the light shows its own effect name.

    Tried in order: the same ``id`` and ``paramId``, the same ``id``, the same
    name (ignoring case). With no match the library's own numbers and name are
    used, so a scene the Developer list lacks still shows by name.

    Args:
        scene: The scene a reported code resolved to.
        options: The device's Developer ``lightScene`` options (``{"name", "value": {"id", "paramId"}}``).

    Returns:
        The scene to store as active.
    """
    candidates = [option for option in options if isinstance(option, dict)]

    def _reported(option: dict[str, Any]) -> ReportedScene:
        scene_id, param_id = _option_ids(option)
        name = option.get("name")
        return ReportedScene(
            scene_id=str(scene_id), param_id=param_id, name=name if isinstance(name, str) else scene.name
        )

    for option in candidates:
        scene_id, param_id = _option_ids(option)
        if _as_int(scene_id) == scene.scene_id and param_id == scene.param_id:
            return _reported(option)
    for option in candidates:
        if _as_int(_option_ids(option)[0]) == scene.scene_id:
            return _reported(option)
    wanted = scene.name.casefold()
    for option in candidates:
        name = option.get("name")
        if isinstance(name, str) and name.strip().casefold() == wanted and _option_ids(option)[0] is not None:
            return _reported(option)
    return ReportedScene(scene_id=str(scene.scene_id), param_id=scene.param_id, name=scene.name)
