"""Device model representing a Govee device and its capabilities.

``GoveeDevice`` and ``GoveeCapability`` are frozen dataclasses: device
properties do not change at runtime. ``GoveeLeakSensorState`` is mutable by
design, like ``GoveeDeviceState`` in ``state.py``.
"""

from __future__ import annotations

from collections.abc import Collection

import re
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any, Final, cast

from homeassistant.helpers.device_registry import DeviceInfo

from ..const import (
    BFF_SEGMENT_COUNT_SKUS,
    BOTTOM_LIGHT_SKUS,
    LIGHT_TOGGLE_LIMITS,
    MAIN_LIGHT_TOGGLE_SKUS,
    FRAME_DREAMVIEW_SKUS,
    MOVIE_MODE_DREAMVIEW_SKUS,
    MULTI_OUTLET_MQTT_SKUS,
    RIPPLE_FLOW_SKUS,
    RIPPLE_LIGHT_SKUS,
    SIDE_LIGHT_SKUS,
    SIDE_SWITCH_SKUS,
    SKU_SEGMENT_OVERRIDES,
    SOUND_VOLUME_SKUS,
)
from .state import _coerce_int

# Leak sensor SKUs
LEAK_SENSOR_SKUS = frozenset({"H5058", "H5054", "H5055", "H5059"})
LEAK_HUB_SKUS = frozenset({"H5043", "H5044"})

# mmWave presence/occupancy sensor SKUs (issue #124). These share the generic
# ``bodyAppearedEvent`` event capability with the H5054 water detector — and,
# crucially, the H5054's ``eventState`` ALSO advertises a two-option value set,
# so capability-shape heuristics mis-classify the H5054 as presence and drop its
# leak sensor (observed regression in v2026.6.24). Detection is therefore
# SKU-locked here, consistent with LEAK_SENSOR_SKUS. Add new presence SKUs here.
PRESENCE_SENSOR_SKUS = frozenset({"H5127"})

# Pump-model dehumidifiers (H7152 "Max") — the only variant with a drain
# pump/hose, distinct from the H7150/H7151 tank-only models. Neither the
# pump-fault flag nor the hose-connection mode is a capability or event; both
# are decoded from AWS IoT push frames (see GoveeDeviceState). Detection is
# therefore SKU-locked, issue #114 follow-up.
PUMP_DEHUMIDIFIER_SKUS = frozenset({"H7152"})

# Dehumidifiers whose ``aa 10`` status frames carry a packed temperature and
# humidity reading (no capability exists for either), mapped to the frame's
# sub-type byte. The H7152 first, then the tank-only H7151 with the same layout
# (#283), both ``aa 10 81``. The H7150 sends the same packing as ``aa 10 01``
# (captured live: 21.5 degC / 56.6 % against a room sensor at 22.7 degC / 55-57 %).
# Separate from PUMP_DEHUMIDIFIER_SKUS because the H7150/H7151 have no pump or hose.
# The sensors are created by SKU for all three, as for the H7152 from the start:
# they need account login (AWS IoT) and stay unknown with an API key only (README).
FRAME_CLIMATE_DEHUMIDIFIER_SUBTYPES: Final[MappingProxyType[str, int]] = MappingProxyType(
    {"H7152": 0x81, "H7151": 0x81, "H7150": 0x01}
)
FRAME_CLIMATE_DEHUMIDIFIER_SKUS = frozenset(FRAME_CLIMATE_DEHUMIDIFIER_SUBTYPES)

# Dehumidifiers whose ``aa 17`` status frame carries the bucket switch as a live
# flag at byte 5: ``0x01`` while the bucket is full or pulled out, ``0x00`` once
# it is back in place. Captured live on an H7150 with status queries every 10 s:
# byte 5 was the only byte that changed in any frame while the bucket was out.
# Unlike the OpenAPI ``waterFullEvent`` push it clears itself, and it arrives
# with every status push. Not seen on the H7151/H7152 (the H7152 keeps its pump
# fault at byte 12 of the same frame).
TANK_FRAME_DEHUMIDIFIER_SKUS = frozenset({"H7150"})

# Kettles whose AWS IoT push (``sta`` temperatures and BLE-format status
# frames, see kettle/frames.py) is decoded. Verified on the H7175 and the
# H7170 (#278, same frames, correct 104-212 F on hardware). H7173 uses the same
# capability family and AA frames; added for target temperature + presets.
KETTLE_FRAME_SKUS = frozenset({"H7170", "H7175", "H7173"})
# Kettles with the H717A's frame layout (same opcodes, one-byte presets, a
# schedule frame; decode_h717a_frames), from a live capture on 2026-12-12.
KETTLE_H717A_FRAME_SKUS = frozenset({"H717A"})
# Mode names the Govee app shows where the capability only says "M1".."M4"
# (H717A app, 2026-12-12: the same four presets as the H7175, another order).
KETTLE_MODE_NAMES: dict[str, dict[str, str]] = {
    "H717A": {"M1": "Black Tea/Boil", "M2": "Green Tea", "M3": "Oolong Tea", "M4": "Coffee"},
}

# Smart outlets that report live voltage/current/power/energy over AWS IoT
# push frames rather than any capability (issue #200). Detection is
# SKU-locked like PUMP_DEHUMIDIFIER_SKUS, for the same reason: nothing in the
# discovered capabilities list hints at it.
POWER_MONITORING_SKUS = frozenset({"H5086"})

# AQI monitors that report live PM2.5 (and a fresher temp/humidity pair) over
# AWS IoT push frames rather than any Developer API field (issue #200).
PM25_FRAME_SKUS = frozenset({"H5106"})

# Thermo-hygrometer SKUs that the Govee *Developer* API (/user/devices) does
# NOT return, so they never reach capability-based discovery and "don't show
# up" (issue #86). These battery WiFi sensors are present in the account-login
# BFF device list (/bff-app/v1/device/list) instead, the same source the H5054
# leak sensors use. The coordinator synthesizes a thermometer GoveeDevice for
# each so the existing temperature/humidity sensor entities attach.
THERMO_HYGRO_BFF_SKUS = frozenset({"H5301", "H5310"})

# Thermo-hygrometers that ARE returned by the Developer API (so they're
# discovered normally and get temperature/humidity entities) but whose live
# reading only arrives via the BFF ``lastDeviceData`` — the Developer poll
# returns empty strings for their sensorTemperature/sensorHumidity. The
# coordinator routes these through the BFF read path instead of synthesizing a
# duplicate device (issue #141, H5179 WiFi thermometer).
#
# H5112 (fridge/freezer thermometer) shows the same shape — the device appears in
# HA but every reading stays empty (issue #150). It is safe to list here even if
# a given account's BFF has nothing for it: a reading-less BFF entry leaves the
# device on the Developer poll rather than silencing it (issue #151).
#
# H5111 behind an H5151 hub: the Developer poll reports it offline with an
# empty temperature while the BFF carries the reading (issue #236).
THERMO_HYGRO_BFF_READ_SKUS = frozenset({"H5179", "H5112", "H5111"})

# Subset of THERMO_HYGRO_BFF_SKUS that have NO hygrometer (e.g. the H5310 pool
# thermometer). Govee reports their ``hum`` as the u16 sentinel 0xFFFF, so a
# synthesized humidity entity would be permanently bogus/unknown (#97). We omit
# the humidity capability for these so no humidity entity is created.
TEMP_ONLY_BFF_SKUS = frozenset({"H5310"})

# Probe (cooking) thermometers reached through the BFF list. Unlike every
# other device here these are PULL devices: they never volunteer readings,
# they only answer read requests over ptReal (see
# api/probe_thermometer.py). Their BFF ``lastDeviceData`` stays
# ``{"online": false}`` permanently, so the BFF read path has nothing to
# offer them either — the coordinator polls them instead. H5194 is the
# 4-probe sibling of the H5192: same transport, registers, and checksum,
# confirmed on real hardware (issue #197).
PROBE_THERMOMETER_BFF_SKUS = frozenset({"H5192", "H5194"})

# Capability type constants (from Govee API v2.0)
CAPABILITY_ON_OFF = "devices.capabilities.on_off"
CAPABILITY_RANGE = "devices.capabilities.range"
CAPABILITY_COLOR_SETTING = "devices.capabilities.color_setting"
CAPABILITY_SEGMENT_COLOR = "devices.capabilities.segment_color_setting"
CAPABILITY_DYNAMIC_SCENE = "devices.capabilities.dynamic_scene"
CAPABILITY_MUSIC_MODE = "devices.capabilities.music_setting"
CAPABILITY_TOGGLE = "devices.capabilities.toggle"
CAPABILITY_WORK_MODE = "devices.capabilities.work_mode"
CAPABILITY_PROPERTY = "devices.capabilities.property"
CAPABILITY_MODE = "devices.capabilities.mode"
CAPABILITY_TEMPERATURE_SETTING = "devices.capabilities.temperature_setting"
CAPABILITY_EVENT = "devices.capabilities.event"
CAPABILITY_MOVIE_SETTING = "devices.capabilities.movie_setting"

# Device type constants
DEVICE_TYPE_LIGHT = "devices.types.light"
DEVICE_TYPE_PLUG = "devices.types.socket"
DEVICE_TYPE_HEATER = "devices.types.heater"
DEVICE_TYPE_HUMIDIFIER = "devices.types.humidifier"
DEVICE_TYPE_DEHUMIDIFIER = "devices.types.dehumidifier"
DEVICE_TYPE_FAN = "devices.types.fan"
DEVICE_TYPE_PURIFIER = "devices.types.air_purifier"
DEVICE_TYPE_KETTLE = "devices.types.kettle"
DEVICE_TYPE_AROMA_DIFFUSER = "devices.types.aroma_diffuser"
DEVICE_TYPE_AIR_QUALITY_MONITOR = "devices.types.air_quality_monitor"
DEVICE_TYPE_ICE_MAKER = "devices.types.ice_maker"

# Device types that are always mains-powered. Some of them still report a
# bogus, constant ``battery`` in the BFF ``deviceSettings`` (e.g. the H5106
# air-quality monitor reports ``battery: 100`` while plugged in), which would
# otherwise surface a misleading 100% battery sensor. BFF battery is only
# applied for devices NOT in this set (issues #125, #114).
MAINS_POWERED_DEVICE_TYPES = frozenset(
    {
        DEVICE_TYPE_LIGHT,
        DEVICE_TYPE_PLUG,
        DEVICE_TYPE_HEATER,
        DEVICE_TYPE_HUMIDIFIER,
        DEVICE_TYPE_DEHUMIDIFIER,
        DEVICE_TYPE_FAN,
        DEVICE_TYPE_PURIFIER,
        DEVICE_TYPE_KETTLE,
        DEVICE_TYPE_AROMA_DIFFUSER,
        DEVICE_TYPE_AIR_QUALITY_MONITOR,
        DEVICE_TYPE_ICE_MAKER,
    }
)

# Mains-powered SKUs that report a bogus constant ``battery`` in the BFF but do
# NOT carry one of the mains ``device_type``s above — so the type-based guard
# misses them. The H5106 air-quality monitor reports ``device_type`` sensor/
# thermometer yet is plugged in and shows a phantom 100% battery (issue #114,
# confirmed by @k-perri). Suppress battery by SKU too. Extend as more surface.
MAINS_POWERED_BATTERY_SKUS = frozenset({"H5106"})

# Instance constants
INSTANCE_POWER = "powerSwitch"
INSTANCE_BRIGHTNESS = "brightness"
INSTANCE_COLOR_RGB = "colorRgb"
INSTANCE_COLOR_TEMP = "colorTemperatureK"
INSTANCE_SEGMENT_COLOR = "segmentedColorRgb"
# Per-segment brightness: a STRUCT of ``segment`` (index array) and
# ``brightness`` (0-100 in every captured device), sibling of segmentedColorRgb.
INSTANCE_SEGMENT_BRIGHTNESS = "segmentedBrightness"
INSTANCE_SCENE = "lightScene"
INSTANCE_DIY = "diyScene"
# Saved device "snapshots" — a third dynamic_scene instance whose named options
# (e.g. "Ambient Light w/ Fan") are carried inline in the discovery capability
# (issue #114). Re-adds support lost in the entities/ refactor.
INSTANCE_SNAPSHOT = "snapshot"
INSTANCE_NIGHT_LIGHT = "nightlightToggle"
# Named light+colour scenes for an appliance's nightlight (H5089/H7124) — a
# devices.capabilities.mode whose options carry the localized name + integer id
# the control payload uses (issue #114).
INSTANCE_NIGHTLIGHT_SCENE = "nightlightScene"
INSTANCE_OSCILLATION = "oscillationToggle"
INSTANCE_WORK_MODE = "workMode"
INSTANCE_HDMI_SOURCE = "hdmiSource"
INSTANCE_MUSIC_MODE = "musicMode"
INSTANCE_DREAMVIEW = "dreamViewToggle"
INSTANCE_MOVIE_MODE = "movieMode"
INSTANCE_TARGET_TEMPERATURE = "targetTemperature"
# Kettle target temperature (H7175, H717A, H7170): the temperature_setting
# STRUCT without autoStop, fields ``temperature`` and ``unit``.
INSTANCE_SLIDER_TEMPERATURE = "sliderTemperature"
# Ceiling-fan-with-light combo instances (e.g. H1310, reported as
# devices.types.light with an integrated fan). Distinct from the standalone
# fan shape (workMode / fanSpeed / oscillationToggle) — issue #74.
INSTANCE_FAN_TOGGLE = "fanToggle"
INSTANCE_FAN_SPEED_MODE = "fanSpeedMode"
INSTANCE_REVERSE_AIRFLOW = "reverseAirflowToggle"
# Ceiling-fan oscillation. Distinct from the standalone fan's
# ``oscillationToggle`` (INSTANCE_OSCILLATION) — the H1370 light/fan combo uses
# ``fanOscillateToggle`` (issue #105). Kept separate so the two fan code paths
# don't cross-wire.
INSTANCE_FAN_OSCILLATE = "fanOscillateToggle"
INSTANCE_PURIFIER_MODE = "purifierMode"
# Aroma diffuser (H7161) named light+mist scenes (e.g. Bach, Morgen) — a
# devices.capabilities.mode whose options carry the localized name + integer id
# the control payload uses (issue #99).
INSTANCE_PRESET_SCENE = "presetScene"
INSTANCE_THERMOSTAT_TOGGLE = "thermostatToggle"
INSTANCE_HUMIDITY = "humidity"
INSTANCE_WATER_FULL_EVENT = "waterFullEvent"
# Standalone water-leak detectors (H5054) surface their trip via the generic
# bodyAppearedEvent event instance — the only event capability Govee's
# developer API exposes for these SKUs (issue #62). Unlike the H5058 leak
# sensor (hub/BFF path), the H5054 appears directly in the developer device
# list and is processed as a regular device.
INSTANCE_BODY_APPEARED_EVENT = "bodyAppearedEvent"

# Ice makers (#329): the H8120 reports ``iceFull``, the H7172 ``iceFullEvent``
# (docs/govee-protocol-reference.md).
INSTANCE_ICE_MAKING_TOGGLE = "iceMakingToggle"
INSTANCE_PRECOOL_TOGGLE = "precoolToggle"
INSTANCE_LACK_WATER_EVENT = "lackWaterEvent"
INSTANCE_ICE_FULL_EVENTS = frozenset({"iceFull", "iceFullEvent"})
INSTANCE_CLEANING_COMPLETED_EVENT = "cleaningCompletedEvent"
INSTANCE_RUN_INTERRUPT_EVENT = "runInterruptEvent"
# Ice makers whose AWS IoT ``sta.stc`` status is decoded (models/ice_maker.py).
ICE_MAKER_STATUS_SKUS: Final = frozenset({"H8120"})

# Read-only sensor property instances (devices.capabilities.property).
# These appear on stand-alone sensors like H5179 (WiFi Thermometer) and
# H5109 (Smart Temperature Sensor) — issue #62.
INSTANCE_SENSOR_TEMPERATURE = "sensorTemperature"
INSTANCE_SENSOR_HUMIDITY = "sensorHumidity"

# Air-quality index + filter remaining-life, exposed as read-only sensors on
# air-quality monitors (H5106) and air purifiers (H7124/H7126) — issue #114.
INSTANCE_AIR_QUALITY = "airQuality"
INSTANCE_FILTER_LIFE = "filterLifeTime"

# CO2 concentration (ppm) on the H5140 Smart CO₂ Monitor — a read-only
# devices.capabilities.property surfaced as an HA sensor (issue #117).
INSTANCE_CO2 = "carbonDioxideConcentration"

# Separate main/background light toggles on ceiling-fan lights (H1310/H1370).
# Distinct from the numeric ``light{N}Toggle`` zone toggles — issue #114.
INSTANCE_MAIN_LIGHT_TOGGLE = "mainLightToggle"
INSTANCE_BACKGROUND_LIGHT_TOGGLE = "backgroundLightToggle"

# Device type for stand-alone temperature/humidity sensors.
DEVICE_TYPE_THERMOMETER = "devices.types.thermometer"


@dataclass(frozen=True)
class ColorTempRange:
    """Color temperature range in Kelvin."""

    min_kelvin: int
    max_kelvin: int

    @classmethod
    def from_capability(cls, capability: dict[str, Any]) -> ColorTempRange | None:
        """Parse from capability parameters."""
        params = capability.get("parameters", {})
        range_data = params.get("range", {})
        min_k = range_data.get("min")
        max_k = range_data.get("max")
        if min_k is not None and max_k is not None:
            return cls(min_kelvin=int(min_k), max_kelvin=int(max_k))
        return None


@dataclass(frozen=True)
class SegmentCapability:
    """Segment control capability for RGBIC devices."""

    segment_count: int

    @classmethod
    def from_capability(cls, capability: dict[str, Any]) -> SegmentCapability | None:
        """Parse from capability parameters.

        The segment count can be found in different places:
        1. Direct 'segmentCount' parameter
        2. In fields[].elementRange.max + 1 (0-based index)
        3. In fields[].size.max (max array size)
        """
        params = capability.get("parameters", {})

        # Try direct segmentCount parameter
        count = params.get("segmentCount", 0)

        if not count:
            # Try to get from fields array structure
            fields = params.get("fields", [])
            for f in fields:
                if f.get("fieldName") == "segment":
                    # Check elementRange (0-based max index)
                    element_range = f.get("elementRange", {})
                    if "max" in element_range:
                        count = element_range["max"] + 1  # Convert to count
                        break
                    # Fallback to size.max
                    size = f.get("size", {})
                    if "max" in size:
                        count = size["max"]
                        break

        return cls(segment_count=count) if count else None


@dataclass(frozen=True)
class GoveeCapability:
    """Represents a device capability from Govee API."""

    type: str
    instance: str
    parameters: dict[str, Any] = field(default_factory=dict)

    @property
    def is_power(self) -> bool:
        """Check if this is a power on/off capability."""
        return self.type == CAPABILITY_ON_OFF and self.instance == INSTANCE_POWER

    @property
    def is_brightness(self) -> bool:
        """Check if this is a brightness capability."""
        return self.type == CAPABILITY_RANGE and self.instance == INSTANCE_BRIGHTNESS

    @property
    def is_color_rgb(self) -> bool:
        """Check if this is an RGB color capability."""
        return self.type == CAPABILITY_COLOR_SETTING and self.instance == INSTANCE_COLOR_RGB

    @property
    def is_color_temp(self) -> bool:
        """Check if this is a color temperature capability."""
        return self.type == CAPABILITY_COLOR_SETTING and self.instance == INSTANCE_COLOR_TEMP

    @property
    def is_segment_color(self) -> bool:
        """Check if this is a segment color capability."""
        return self.type == CAPABILITY_SEGMENT_COLOR

    @property
    def is_scene(self) -> bool:
        """Check if this is a lightScene capability.

        Uses case-insensitive matching for robustness.
        """
        return self.type == CAPABILITY_DYNAMIC_SCENE and self.instance.lower() == INSTANCE_SCENE.lower()

    @property
    def is_diy_scene(self) -> bool:
        """Check if this is a DIY scene capability.

        Uses case-insensitive matching for robustness.
        """
        return self.type == CAPABILITY_DYNAMIC_SCENE and self.instance.lower() == INSTANCE_DIY.lower()

    @property
    def is_toggle(self) -> bool:
        """Check if this is a toggle capability."""
        return self.type == CAPABILITY_TOGGLE

    @property
    def is_night_light(self) -> bool:
        """Check if this is a night light toggle."""
        return self.type == CAPABILITY_TOGGLE and self.instance == INSTANCE_NIGHT_LIGHT

    @property
    def is_oscillation(self) -> bool:
        """Check if this is an oscillation toggle (for fans)."""
        return self.type == CAPABILITY_TOGGLE and self.instance == INSTANCE_OSCILLATION

    @property
    def is_dreamview(self) -> bool:
        """Check if this is a DreamView toggle (Movie Mode)."""
        return self.type == CAPABILITY_TOGGLE and self.instance == INSTANCE_DREAMVIEW

    @property
    def is_work_mode(self) -> bool:
        """Check if this is a work mode capability (for fans)."""
        return self.type == CAPABILITY_WORK_MODE and self.instance == INSTANCE_WORK_MODE

    @property
    def is_hdmi_source(self) -> bool:
        """Check if this is an HDMI source mode capability."""
        return self.type == CAPABILITY_MODE and self.instance == INSTANCE_HDMI_SOURCE

    @property
    def brightness_range(self) -> tuple[int, int]:
        """Get brightness min/max range. Default (0, 100)."""
        if not self.is_brightness:
            return (0, 100)
        range_data = self.parameters.get("range", {})
        return (
            int(range_data.get("min", 0)),
            int(range_data.get("max", 100)),
        )


GROUP_DEVICE_TYPES: Final = frozenset(
    {"devices.types.group", "devices.types.same_mode_group", "devices.types.scenic_group"}
)
# Group IDs are short decimal numbers (e.g. 11825917); device IDs are 16-18
# hex characters or colon-separated MACs, and some of those are all digits.
GROUP_ID_MAX_LENGTH: Final = 11


def looks_like_group_id(device_id: str, device_type: str = "") -> bool:
    """Whether a device ID (and type, when known) belongs to a Govee group.

    An explicit group type always is one. Otherwise only a short all-digit ID
    is: an 18-digit hex device ID with no letters (an H5054 in #243) is a
    real device, not a group.
    """
    if device_type in GROUP_DEVICE_TYPES:
        return True
    return device_id.isdigit() and len(device_id) <= GROUP_ID_MAX_LENGTH


@dataclass(frozen=True)
class GoveeDevice:
    """Represents a Govee device with its static properties.

    Frozen for immutability - device capabilities don't change at runtime.
    """

    device_id: str
    sku: str
    name: str
    device_type: str
    capabilities: tuple[GoveeCapability, ...] = field(default_factory=tuple)
    is_group: bool = False
    # Gateway/hub this device is bridged through (e.g. H5310 via H5044). Empty
    # for directly-connected devices. Used for DeviceInfo via_device (#86).
    hub_device_id: str = ""
    # Segment count reported by the account's BFF deviceSettings.segmentCount.
    # Only honoured for SKUs in BFF_SEGMENT_COUNT_SKUS (#301).
    bff_segment_count: int | None = None

    @property
    def supports_power(self) -> bool:
        """Check if device supports on/off control."""
        return any(cap.is_power for cap in self.capabilities)

    @property
    def supports_brightness(self) -> bool:
        """Check if device supports brightness control."""
        return any(cap.is_brightness for cap in self.capabilities)

    @property
    def supports_rgb(self) -> bool:
        """Check if device supports RGB color."""
        return any(cap.is_color_rgb for cap in self.capabilities)

    @property
    def supports_color_temp(self) -> bool:
        """Check if device supports color temperature."""
        return any(cap.is_color_temp for cap in self.capabilities)

    @property
    def supports_segments(self) -> bool:
        """Check if device supports segment control (RGBIC)."""
        return any(cap.is_segment_color for cap in self.capabilities)

    @property
    def supports_segment_brightness(self) -> bool:
        """Check if device advertises per-segment brightness (segmentedBrightness)."""
        return self.get_capability(CAPABILITY_SEGMENT_COLOR, INSTANCE_SEGMENT_BRIGHTNESS) is not None

    @property
    def segment_brightness_range(self) -> tuple[int, int]:
        """Get the segmentedBrightness ``brightness`` field range. Default (0, 100)."""
        cap = self.get_capability(CAPABILITY_SEGMENT_COLOR, INSTANCE_SEGMENT_BRIGHTNESS)
        if cap is not None:
            for cap_field in cap.parameters.get("fields", []):
                if cap_field.get("fieldName") == "brightness":
                    range_data = cap_field.get("range") or {}
                    return (int(range_data.get("min", 0)), int(range_data.get("max", 100)))
        return (0, 100)

    @property
    def light_toggle_instances(self) -> list[str]:
        """Independently switchable light-zone toggles (issue #104).

        Some multi-zone fixtures (e.g. the H60B2 3-segment lamp) expose each
        physical zone as a ``light{N}Toggle`` ``devices.capabilities.toggle``
        — distinct from RGBIC color segments (``segmentedColorRgb``) and from
        single-purpose toggles like ``dreamViewToggle``/``nightlightToggle``.
        Returns the matching instance names sorted by zone number, e.g.
        ``["light1Toggle", "light2Toggle", "light3Toggle"]``.
        """
        pattern = re.compile(r"light(\d+)Toggle")
        matches: list[tuple[int, str]] = []
        for cap in self.capabilities:
            if cap.type != CAPABILITY_TOGGLE:
                continue
            m = pattern.fullmatch(cap.instance)
            if m:
                matches.append((int(m.group(1)), cap.instance))
        return [instance for _, instance in sorted(matches)]

    @property
    def mqtt_outlet_count(self) -> int:
        """Outlets addressable only over AWS IoT (MULTI_OUTLET_MQTT_SKUS, #184).

        Zero when the Developer API already advertises ``socketToggle{N}``
        for the plug — the live REST switches win over optimistic ones.
        """
        if self.is_group or self.socket_toggle_instances:
            return 0
        return MULTI_OUTLET_MQTT_SKUS.get(self.sku.upper(), 0)

    @property
    def socket_toggle_instances(self) -> list[str]:
        """Independently switchable outlets on multi-socket plugs (issue #114).

        Outlet extenders like the H5089 expose each physical socket as a
        ``socketToggle{N}`` ``devices.capabilities.toggle``. Unlike the
        main/background light toggles, the API returns a live 0/1 value for
        these on poll, so the switch reads real state. Returns instance names
        sorted by socket number, e.g. ``["socketToggle1", "socketToggle2"]``.
        """
        pattern = re.compile(r"socketToggle(\d+)")
        matches: list[tuple[int, str]] = []
        for cap in self.capabilities:
            if cap.type != CAPABILITY_TOGGLE:
                continue
            m = pattern.fullmatch(cap.instance)
            if m:
                matches.append((int(m.group(1)), cap.instance))
        return [instance for _, instance in sorted(matches)]

    @property
    def named_light_toggle_instances(self) -> list[str]:
        """Named per-part light toggles (issues #114, #126).

        Multi-part fixtures expose each physical light as a
        ``<name>LightToggle`` ``devices.capabilities.toggle`` — e.g.
        ``mainLightToggle``/``backgroundLightToggle`` on ceiling-fan lights
        (H1310/H1370) and ``nebulaLightToggle``/``sideLightToggle``/
        ``bottomLightToggle`` on the H60B3 uplighter floor lamp. The
        lowercase-prefix pattern deliberately excludes ``nightlightToggle``
        (lowercase l — a mode, not a light part) and the numeric
        ``light{N}Toggle`` zones, which have their own property. Returns
        instance names in capability order, minus both named toggles on
        ``MAIN_LIGHT_TOGGLE_SKUS``: on those fixtures ``mainLightToggle`` and
        ``backgroundLightToggle`` are both inert — they report success and do
        nothing — and each is replaced by something that works. The main panel
        gets a dedicated light entity, and the "background light" is the RGBIC
        ring, already controlled by the segment entities (issue #131).

        Dropping them removes two switch entities that existing installs on
        those SKUs already have. That is deliberate — they never did anything —
        but it is a breaking change for anyone who wired an automation to one:
        the automation stops firing rather than erroring, and the registry rows
        linger as orphans until deleted by hand. Release notes for the version
        that first ships a new SKU here must say so.
        """
        pattern = re.compile(r"[a-z][A-Za-z]*LightToggle")
        dead_on_this_sku = (
            {INSTANCE_MAIN_LIGHT_TOGGLE, INSTANCE_BACKGROUND_LIGHT_TOGGLE}
            if self.sku.upper() in MAIN_LIGHT_TOGGLE_SKUS
            else frozenset()
        )
        return [
            cap.instance
            for cap in self.capabilities
            if cap.type == CAPABILITY_TOGGLE and pattern.fullmatch(cap.instance)
            if cap.instance not in dead_on_this_sku
        ]

    @property
    def supports_ripple_flow(self) -> bool:
        """Whether the ripple light's flow speed can be set (``RIPPLE_FLOW_SKUS``).

        Needs the ``rippleLightToggle`` the speed belongs to; groups have no
        ptReal channel.
        """
        return (
            not self.is_group
            and self.sku.upper() in RIPPLE_FLOW_SKUS
            and "rippleLightToggle" in self.named_light_toggle_instances
        )

    @property
    def supports_sound_volume(self) -> bool:
        """Whether the speaker can be controlled and read: volume, sound on/off (``SOUND_VOLUME_SKUS``).

        Groups have no ptReal channel.
        """
        return not self.is_group and self.sku.upper() in SOUND_VOLUME_SKUS

    @property
    def supports_side_switch(self) -> bool:
        """Whether the left and right sides switch with ``33 33`` (``SIDE_SWITCH_SKUS``, #355).

        Groups have no ptReal channel.
        """
        return not self.is_group and self.sku.upper() in SIDE_SWITCH_SKUS

    @property
    def supports_ripple_light(self) -> bool:
        """Whether the ripple light's colour and brightness can be set (``RIPPLE_LIGHT_SKUS``).

        Needs the ``rippleLightToggle`` that switches it; groups have no
        ptReal channel.
        """
        return (
            not self.is_group
            and self.sku.upper() in RIPPLE_LIGHT_SKUS
            and "rippleLightToggle" in self.named_light_toggle_instances
        )

    @property
    def supports_bottom_light(self) -> bool:
        """Whether the bottom light's colour temperature and brightness can be set (``BOTTOM_LIGHT_SKUS``).

        Needs the ``bottomLightToggle`` that switches it; groups have no
        ptReal channel.
        """
        return (
            not self.is_group
            and self.sku.upper() in BOTTOM_LIGHT_SKUS
            and "bottomLightToggle" in self.named_light_toggle_instances
        )

    @property
    def supports_side_light(self) -> bool:
        """Whether the side light's segments can be set together (``SIDE_LIGHT_SKUS``).

        Needs the ``sideLightToggle`` that switches it; groups have no ptReal
        channel.
        """
        return (
            not self.is_group
            and self.sku.upper() in SIDE_LIGHT_SKUS
            and "sideLightToggle" in self.named_light_toggle_instances
        )

    def light_toggle_turned_off_by(self, instance: str, lit: Collection[str]) -> str | None:
        """The named light the fixture switches off when ``instance`` comes on (``LIGHT_TOGGLE_LIMITS``).

        Args:
            instance: The toggle being switched on.
            lit: Toggles known to be on, ``instance`` included.

        Returns:
            The toggle that goes off, or None when the limit is not exceeded or
            the fixture has none.
        """
        if self.is_group:
            return None
        limit, turned_off = LIGHT_TOGGLE_LIMITS.get(self.sku.upper(), (0, {}))
        other = turned_off.get(instance)
        if other is None:
            return None
        advertised = set(self.named_light_toggle_instances)
        on = {toggle for toggle in lit if toggle in turned_off and toggle in advertised} | {instance}
        return other if len(on) > limit and other in on else None

    @property
    def supports_main_light_toggle(self) -> bool:
        """Check if device exposes a separate main-light toggle (H1310/H1370)."""
        return any(
            cap.type == CAPABILITY_TOGGLE and cap.instance == INSTANCE_MAIN_LIGHT_TOGGLE for cap in self.capabilities
        )

    @property
    def supports_background_light_toggle(self) -> bool:
        """Check if device exposes a separate background-light toggle (#114)."""
        return any(
            cap.type == CAPABILITY_TOGGLE and cap.instance == INSTANCE_BACKGROUND_LIGHT_TOGGLE
            for cap in self.capabilities
        )

    @property
    def supports_scenes(self) -> bool:
        """Check if device supports dynamic scenes."""
        return any(cap.is_scene for cap in self.capabilities)

    @property
    def supports_diy_scenes(self) -> bool:
        """Check if device supports DIY scenes."""
        return any(cap.is_diy_scene for cap in self.capabilities)

    @property
    def supports_snapshots(self) -> bool:
        """Check if device exposes saved snapshots (dynamic_scene::snapshot, #114)."""
        return any(
            cap.type == CAPABILITY_DYNAMIC_SCENE and cap.instance == INSTANCE_SNAPSHOT for cap in self.capabilities
        )

    def get_snapshot_options(self) -> list[dict[str, Any]]:
        """Extract snapshot options as {"name", "value"} dicts (issue #114).

        Snapshots are carried inline in the device's dynamic_scene::snapshot
        capability from /user/devices — no separate endpoint (the historical
        /device/snapshots endpoint 404s).
        """
        for cap in self.capabilities:
            if cap.type == CAPABILITY_DYNAMIC_SCENE and cap.instance == INSTANCE_SNAPSHOT:
                options: list[dict[str, Any]] = cap.parameters.get("options", [])
                return options
        return []

    @property
    def supports_night_light(self) -> bool:
        """Check if device supports night light toggle."""
        return any(cap.is_night_light for cap in self.capabilities)

    @property
    def supports_music_mode(self) -> bool:
        """Check if device supports music mode.

        Music mode is available on devices with either:
        - Music setting capability (devices.capabilities.music_setting)
        - DIY scene support (which includes music reactive options)
        """
        return any(cap.type == CAPABILITY_MUSIC_MODE for cap in self.capabilities) or self.supports_diy_scenes

    @property
    def is_plug(self) -> bool:
        """Check if device is a smart plug."""
        return self.device_type == DEVICE_TYPE_PLUG

    @property
    def is_fan(self) -> bool:
        """Check if device is a fan or air purifier.

        Air purifiers (devices.types.air_purifier, e.g. H7126) expose the same
        workMode capability shape as fans — gearMode speeds (Sleep/Low/High)
        plus an Auto preset — so they map onto the Home Assistant fan entity.
        """
        return self.device_type in (DEVICE_TYPE_FAN, DEVICE_TYPE_PURIFIER)

    @property
    def is_heater(self) -> bool:
        """Check if device is a heater."""
        return self.device_type == DEVICE_TYPE_HEATER

    @property
    def is_purifier(self) -> bool:
        """Check if device is an air purifier."""
        return self.device_type == DEVICE_TYPE_PURIFIER

    @property
    def is_humidifier(self) -> bool:
        """Check if device is a humidifier or dehumidifier.

        Covers both ``devices.types.humidifier`` and
        ``devices.types.dehumidifier`` so the humidifier platform handles
        both shapes — the entity picks the right HA device class at
        creation time (issue #54).
        """
        return self.device_type in (
            DEVICE_TYPE_HUMIDIFIER,
            DEVICE_TYPE_DEHUMIDIFIER,
        )

    @property
    def is_kettle(self) -> bool:
        """Check if device is a smart kettle (e.g. H717A Smart Kettle Pro)."""
        return self.device_type == DEVICE_TYPE_KETTLE

    @property
    def decodes_kettle_frames(self) -> bool:
        """Whether this kettle's AWS IoT push is decoded (either frame layout)."""
        return self.kettle_frame_layout is not None

    @property
    def kettle_frame_layout(self) -> str | None:
        """``"h7175"`` (KETTLE_FRAME_SKUS), ``"h717a"`` (KETTLE_H717A_FRAME_SKUS) or None."""
        if not self.is_kettle:
            return None
        sku = self.sku.upper()
        if sku in KETTLE_FRAME_SKUS:
            return "h7175"
        return "h717a" if sku in KETTLE_H717A_FRAME_SKUS else None

    @property
    def has_kettle_controls(self) -> bool:
        """Whether this kettle gets the water heater and Brew mode over the cloud API.

        Any kettle declaring ``sliderTemperature`` or ``workMode`` options
        (the H717A as well as the frame-decoded H7170/H7175); the frame-based
        status entities stay gated on :attr:`decodes_kettle_frames`.
        """
        return self.is_kettle and (self.supports_kettle_temperature or bool(self.get_kettle_mode_options()))

    @property
    def is_ice_maker(self) -> bool:
        """Check if device is an ice maker (e.g. H8120, #329)."""
        return self.device_type == DEVICE_TYPE_ICE_MAKER

    @property
    def decodes_ice_maker_status(self) -> bool:
        """Whether this ice maker's AWS IoT status push is decoded (ICE_MAKER_STATUS_SKUS)."""
        return self.is_ice_maker and self.sku.upper() in ICE_MAKER_STATUS_SKUS

    def _has_capability(self, cap_type: str, instance: str) -> bool:
        return any(cap.type == cap_type and cap.instance == instance for cap in self.capabilities)

    def _has_event(self, instances: frozenset[str]) -> bool:
        return any(cap.type == CAPABILITY_EVENT and cap.instance in instances for cap in self.capabilities)

    @property
    def supports_ice_making_toggle(self) -> bool:
        """Ice maker with the ice making / cleaning toggle (``iceMakingToggle``)."""
        return self.is_ice_maker and self._has_capability(CAPABILITY_TOGGLE, INSTANCE_ICE_MAKING_TOGGLE)

    @property
    def supports_precool(self) -> bool:
        """Ice maker with the pre-cool toggle (``precoolToggle``)."""
        return self.is_ice_maker and self._has_capability(CAPABILITY_TOGGLE, INSTANCE_PRECOOL_TOGGLE)

    @property
    def supports_ice_full_event(self) -> bool:
        """Ice maker that reports a full bin (event capability or status push)."""
        return self.is_ice_maker and self._has_event(INSTANCE_ICE_FULL_EVENTS)

    @property
    def supports_lack_water_event(self) -> bool:
        """Ice maker that reports running out of water."""
        return self.is_ice_maker and self._has_event(frozenset({INSTANCE_LACK_WATER_EVENT}))

    @property
    def supports_ice_maker_run_events(self) -> bool:
        """Ice maker with the cleaning-completed or run-interrupted events."""
        return self.is_ice_maker and self._has_event(
            frozenset({INSTANCE_CLEANING_COMPLETED_EVENT, INSTANCE_RUN_INTERRUPT_EVENT})
        )

    def get_ice_maker_size_options(self) -> list[dict[str, Any]]:
        """Ice size options of an ice maker's ``workMode`` capability (#329).

        Two shapes are known. The H8120 has one work mode (IceMakingMode = 1)
        whose ``modeValue`` options are the sizes; the H7172 lists the sizes as
        the ``workMode`` options themselves. Each returned dict carries
        ``name``, ``work_mode`` and ``mode_value``.
        """
        if not self.is_ice_maker:
            return []
        for cap in self.capabilities:
            if cap.type != CAPABILITY_WORK_MODE or cap.instance != "workMode":
                continue
            fields = {f.get("fieldName"): f for f in cap.parameters.get("fields", []) if isinstance(f, dict)}
            work_modes = [o for o in fields.get("workMode", {}).get("options", []) if isinstance(o, dict)]
            nested = [o for o in fields.get("modeValue", {}).get("options", []) if isinstance(o, dict)]
            result: list[dict[str, Any]] = []
            for mode in work_modes:
                group = next((o for o in nested if o.get("name") == mode.get("name")), None)
                sizes = group.get("options", []) if group else []
                for size in sizes:
                    if isinstance(size, dict) and size.get("name") and isinstance(size.get("value"), int):
                        result.append(
                            {"name": size["name"], "work_mode": mode.get("value"), "mode_value": size["value"]}
                        )
            if result:
                return result
            # H7172 shape: the work modes are the sizes, with no mode value.
            return [
                {"name": mode["name"], "work_mode": mode["value"], "mode_value": 0}
                for mode in work_modes
                if mode.get("name") and isinstance(mode.get("value"), int)
            ]
        return []

    @property
    def is_aroma_diffuser(self) -> bool:
        """Check if device is an aroma diffuser (e.g. H7161)."""
        return self.device_type == DEVICE_TYPE_AROMA_DIFFUSER

    @property
    def is_dehumidifier(self) -> bool:
        """Check if device is specifically a dehumidifier."""
        return self.device_type == DEVICE_TYPE_DEHUMIDIFIER

    @property
    def supports_water_full_event(self) -> bool:
        """Check if device exposes a water-tank-full event capability."""
        return any(
            cap.type == CAPABILITY_EVENT and cap.instance == INSTANCE_WATER_FULL_EVENT for cap in self.capabilities
        )

    @property
    def supports_tank_frame(self) -> bool:
        """Check if device reports its bucket switch in AWS IoT status frames (H7150).

        The ``aa 17`` frame's byte 5 is a live level flag (full or pulled out),
        so the water-tank sensor follows the bucket on every status push instead
        of relying on the edge-only OpenAPI ``waterFullEvent``, which can go
        silent for days. SKU-locked (``TANK_FRAME_DEHUMIDIFIER_SKUS``).
        """
        return self.sku.upper() in TANK_FRAME_DEHUMIDIFIER_SKUS

    @property
    def frame_climate_subtype(self) -> int | None:
        """Sub-type byte of the ``aa 10`` temperature/humidity frame, or None.

        ``0x81`` on the H7151/H7152, ``0x01`` on the H7150; None for devices
        whose frames carry no climate reading
        (``FRAME_CLIMATE_DEHUMIDIFIER_SUBTYPES``).
        """
        return FRAME_CLIMATE_DEHUMIDIFIER_SUBTYPES.get(self.sku.upper())

    @property
    def supports_pump_state(self) -> bool:
        """Check if device can report a pump-fault flag (H7152 "Max").

        Not a capability (absent from the discovered capabilities list even
        while the fault is active), not on the OpenAPI event channel, and not
        in the flat MQTT ``state`` keys — confirmed empty across live fault
        captures. Detection is SKU-locked (``PUMP_DEHUMIDIFIER_SKUS``) rather
        than capability-based, since the flag never surfaces there at all.
        """
        return self.sku.upper() in PUMP_DEHUMIDIFIER_SKUS

    @property
    def supports_power_monitoring(self) -> bool:
        """Check if device reports live voltage/current/power/energy (H5086).

        Not a capability (absent from the discovered capabilities list) and
        not on the OpenAPI event channel or in the flat MQTT ``state`` keys —
        only in the AWS IoT status push's ``op.command`` BLE-format frames,
        decoded in :meth:`GoveeDeviceState.update_power_monitoring_from_frames`.
        Detection is SKU-locked (``POWER_MONITORING_SKUS``), issue #200.
        """
        return self.sku.upper() in POWER_MONITORING_SKUS

    @property
    def supports_presence_event(self) -> bool:
        """Check if device is an mmWave presence/occupancy sensor (H5127).

        The H5127 reports presence through the SAME generic
        ``bodyAppearedEvent`` event instance the H5054 water detector uses, so
        capability shape alone can't tell them apart (issue #124). An earlier
        attempt keyed on the ``eventState`` option values, but the real H5054
        advertises the same two-option value set and got mis-classified as
        presence — dropping its leak sensor (regression in v2026.6.24).
        Detection is therefore SKU-locked (``PRESENCE_SENSOR_SKUS``), like the
        leak sensors; add new presence SKUs there.
        """
        return self.sku.upper() in PRESENCE_SENSOR_SKUS

    @property
    def supports_water_leak_event(self) -> bool:
        """Check if device exposes a standalone water-leak event capability.

        H5054 water detectors (issue #62) report their trip through the
        generic ``bodyAppearedEvent`` event instance rather than a
        water-specific one. Detection is capability-based, not SKU-locked, so
        any sensor exposing this instance gets a moisture binary sensor —
        EXCEPT mmWave presence sensors (H5127), which share the same instance
        but are an occupancy sensor, not a leak detector (issue #124).
        """
        if self.supports_presence_event:
            return False
        return any(
            cap.type == CAPABILITY_EVENT and cap.instance == INSTANCE_BODY_APPEARED_EVENT for cap in self.capabilities
        )

    @property
    def supports_temperature_sensor(self) -> bool:
        """Check if device exposes a sensorTemperature property (e.g. H5109,
        H5179), or is a dehumidifier (H7150/H7151/H7152) whose AWS IoT push
        frames carry a reverse-engineered live temperature reading — no
        capability exists for those at all, see
        GoveeDeviceState.update_temperature_from_frames. The capability path
        is read-only — surfaced as an HA sensor either way."""
        if self.sku.upper() in FRAME_CLIMATE_DEHUMIDIFIER_SKUS:
            return True
        return any(
            cap.type == CAPABILITY_PROPERTY and cap.instance == INSTANCE_SENSOR_TEMPERATURE
            for cap in self.capabilities
        )

    @property
    def supports_humidity_sensor(self) -> bool:
        """Check if device exposes a sensorHumidity property, or is a
        dehumidifier (H7150/H7151/H7152) whose AWS IoT push frames carry a
        reverse-engineered live humidity reading alongside temperature — no
        capability exists for those at all, see
        GoveeDeviceState.update_temperature_from_frames."""
        if self.sku.upper() in FRAME_CLIMATE_DEHUMIDIFIER_SKUS:
            return True
        return any(
            cap.type == CAPABILITY_PROPERTY and cap.instance == INSTANCE_SENSOR_HUMIDITY for cap in self.capabilities
        )

    @property
    def supports_air_quality(self) -> bool:
        """Check if device exposes an airQuality property (H5106, H7124/H7126).

        Read-only index surfaced as an HA sensor — issue #114.
        """
        return any(
            cap.type == CAPABILITY_PROPERTY and cap.instance == INSTANCE_AIR_QUALITY for cap in self.capabilities
        )

    @property
    def supports_pm25_frame(self) -> bool:
        """Check if device reports live PM2.5 over AWS IoT push frames (H5106).

        Not a capability — the Developer API has no PM2.5 field for this SKU
        at all, only the coarse airQuality index above. Detection is
        SKU-locked (``PM25_FRAME_SKUS``), issue #200. See
        :meth:`GoveeDeviceState.update_pm25_from_frames`.
        """
        return self.sku.upper() in PM25_FRAME_SKUS

    @property
    def supports_filter_life(self) -> bool:
        """Check if device exposes a filterLifeTime property (air purifiers).

        Read-only remaining-life percentage surfaced as an HA sensor — #114.
        """
        return any(
            cap.type == CAPABILITY_PROPERTY and cap.instance == INSTANCE_FILTER_LIFE for cap in self.capabilities
        )

    @property
    def supports_co2(self) -> bool:
        """Check if device exposes a carbonDioxideConcentration property (H5140).

        Read-only CO₂ concentration in ppm, surfaced as an HA sensor — #117.
        """
        return any(cap.type == CAPABILITY_PROPERTY and cap.instance == INSTANCE_CO2 for cap in self.capabilities)

    @property
    def is_thermometer(self) -> bool:
        """Check if device is a stand-alone thermometer/hygrometer."""
        return self.device_type == DEVICE_TYPE_THERMOMETER

    @property
    def is_probe_thermometer(self) -> bool:
        """Check if device is a probe (cooking) thermometer, e.g. H5192."""
        return self.sku in PROBE_THERMOMETER_BFF_SKUS

    def get_humidity_range(self) -> tuple[int, int]:
        """Extract target humidity range from the range.humidity capability.

        Returns (min, max) tuple, defaulting to (30, 80) — the H7150 range.
        """
        for cap in self.capabilities:
            if cap.type == CAPABILITY_RANGE and cap.instance == INSTANCE_HUMIDITY:
                range_data = cap.parameters.get("range", {})
                return (
                    int(range_data.get("min", 30)),
                    int(range_data.get("max", 80)),
                )
        return (30, 80)

    @property
    def supports_humidity_range(self) -> bool:
        """Check if device exposes a range::humidity setpoint capability (#114)."""
        return any(cap.type == CAPABILITY_RANGE and cap.instance == INSTANCE_HUMIDITY for cap in self.capabilities)

    def auto_mode_value_is_setpoint(self) -> bool:
        """Whether the Auto work-mode's modeValue carries the humidity setpoint.

        The H7150 advertises Auto ``modeValue`` as a real range (e.g. 30–80) —
        the target humidity lives there. The H7152 pins Auto ``modeValue`` to a
        single point (80/80) and carries the real setpoint in the separate
        ``range::humidity`` capability instead, so for it the modeValue is NOT
        the setpoint (issue #114). Returns False when there is no Auto modeValue
        range to read.
        """
        for cap in self.capabilities:
            if cap.type != CAPABILITY_WORK_MODE or cap.instance != INSTANCE_WORK_MODE:
                continue
            for f in cap.parameters.get("fields", []):
                if f.get("fieldName") != "modeValue":
                    continue
                for opt in f.get("options", []):
                    if str(opt.get("name", "")).strip().lower() == "auto":
                        rng = opt.get("range") or {}
                        mn, mx = rng.get("min"), rng.get("max")
                        if mn is not None and mx is not None:
                            return bool(mn != mx)
        return False

    def get_auto_fixed_mode_value(self) -> int | None:
        """The Auto modeValue Govee accepts when Auto carries no setpoint.

        The H7152 pins Auto to one point (80/80, #114) and the H7147 lists only
        ``defaultValue: 0`` (#363); Govee rejects any other Auto modeValue with
        "Parameter value out of range". Returns None when Auto has a real
        setpoint range or advertises no value.
        """
        for cap in self.capabilities:
            if cap.type != CAPABILITY_WORK_MODE or cap.instance != INSTANCE_WORK_MODE:
                continue
            for f in cap.parameters.get("fields", []):
                if f.get("fieldName") != "modeValue":
                    continue
                for opt in f.get("options", []):
                    if str(opt.get("name", "")).strip().lower() != "auto":
                        continue
                    rng = opt.get("range") or {}
                    mn, mx = rng.get("min"), rng.get("max")
                    if mn is not None and mx is not None:
                        return int(mn) if mn == mx else None
                    for key in ("defaultValue", "value"):
                        if opt.get(key) is not None:
                            return int(opt[key])
        return None

    def get_humidifier_work_mode_options(self) -> list[dict[str, Any]]:
        """Extract top-level work mode options for humidifier/dehumidifier.

        Unlike fans, humidifiers expose work modes at the workMode field
        level (gearMode, Auto, Dryer), not as flattened speed options.
        Returns list of {"name": str, "value": int} dicts.
        """
        for cap in self.capabilities:
            if cap.type == CAPABILITY_WORK_MODE and cap.instance == INSTANCE_WORK_MODE:
                for f in cap.parameters.get("fields", []):
                    if f.get("fieldName") == "workMode":
                        options: list[dict[str, Any]] = f.get("options", [])
                        return [
                            {"name": o.get("name", ""), "value": o.get("value")}
                            for o in options
                            if o.get("value") is not None
                        ]
        return []

    def get_humidifier_level_options(self) -> tuple[int, list[int]] | None:
        """Numbered manual levels of a humidifier: ``(work_mode, levels)``, or None.

        Some humidifiers list their manual mist levels as bare numbers under the
        modeValue option matching a workMode option, e.g. the H7147's
        ``Manual`` (workMode 1) with unnamed values 1-9 (#363). Named
        sub-options (Low/High, Sleep) are not numbered levels and return None,
        so those devices keep the gearMode mapping.
        """
        work_modes = {
            str(opt.get("name", "")).strip().lower(): int(opt["value"])
            for opt in self.get_humidifier_work_mode_options()
        }
        for cap in self.capabilities:
            if cap.type != CAPABILITY_WORK_MODE or cap.instance != INSTANCE_WORK_MODE:
                continue
            for f in cap.parameters.get("fields", []):
                if f.get("fieldName") != "modeValue":
                    continue
                for opt in f.get("options", []):
                    work_mode = work_modes.get(str(opt.get("name", "")).strip().lower())
                    subs = opt.get("options")
                    if work_mode is None or not isinstance(subs, list) or not subs:
                        continue
                    levels: set[int] = set()
                    for sub in subs:
                        value = sub.get("value")
                        name = str(sub.get("name") or "").strip()
                        if value is None:
                            continue
                        if name and not name.isdigit():
                            break
                        levels.add(int(value))
                    else:
                        if levels:
                            return work_mode, sorted(levels)
        return None

    def get_humidifier_gear_options(self) -> list[dict[str, Any]]:
        """Extract gearMode sub-options (e.g. Low/High) for humidifiers.

        Returns list of {"name": "Low", "value": 1} dicts from the
        modeValue.gearMode sub-options.
        """
        for cap in self.capabilities:
            if cap.type == CAPABILITY_WORK_MODE and cap.instance == INSTANCE_WORK_MODE:
                for f in cap.parameters.get("fields", []):
                    if f.get("fieldName") == "modeValue":
                        for opt in f.get("options", []):
                            if opt.get("name") == "gearMode":
                                gears: list[dict[str, Any]] = opt.get("options", [])
                                return [
                                    {
                                        "name": g.get("name", ""),
                                        "value": g.get("value"),
                                    }
                                    for g in gears
                                    if g.get("value") is not None
                                ]
        return []

    @property
    def supports_oscillation(self) -> bool:
        """Check if device supports oscillation (fans)."""
        return any(cap.is_oscillation for cap in self.capabilities)

    @property
    def supports_dreamview(self) -> bool:
        """Check if device supports DreamView (Movie Mode) toggle.

        A few SKUs (``MOVIE_MODE_DREAMVIEW_SKUS``) advertise it as
        ``movie_setting`` / ``movieMode`` instead of ``dreamViewToggle``.
        """
        if any(cap.is_dreamview for cap in self.capabilities):
            return True
        if self.sku.upper() in FRAME_DREAMVIEW_SKUS:
            return not self.is_group
        if self.sku.upper() in MOVIE_MODE_DREAMVIEW_SKUS:
            return any(
                cap.type == CAPABILITY_MOVIE_SETTING and cap.instance == INSTANCE_MOVIE_MODE
                for cap in self.capabilities
            )
        return False

    @property
    def supports_thermostat_toggle(self) -> bool:
        """Check if device supports thermostat (auto-stop) toggle."""
        return any(
            cap.type == CAPABILITY_TOGGLE and cap.instance == INSTANCE_THERMOSTAT_TOGGLE for cap in self.capabilities
        )

    @property
    def supports_temperature_setting_auto_stop(self) -> bool:
        """Check if device exposes autoStop inside a temperature_setting STRUCT.

        Some heaters (e.g. H713C) carry the auto-stop flag as a field of the
        ``targetTemperature`` STRUCT rather than as a separate
        ``thermostatToggle`` capability. The switch and number entities need
        to know which shape a given device uses (issue #29).
        """
        for cap in self.capabilities:
            if cap.type != CAPABILITY_TEMPERATURE_SETTING or cap.instance != INSTANCE_TARGET_TEMPERATURE:
                continue
            fields = cap.parameters.get("fields") if cap.parameters else None
            if not fields:
                continue
            if any(field.get("fieldName") == "autoStop" for field in fields):
                return True
        return False

    @property
    def supports_work_mode(self) -> bool:
        """Check if device supports work mode (fans)."""
        return any(cap.is_work_mode for cap in self.capabilities)

    @property
    def supports_ceiling_fan(self) -> bool:
        """Check if device has an integrated ceiling fan (e.g. H1310).

        These report as devices.types.light but carry a ``fanToggle`` toggle
        plus a ``fanSpeedMode`` mode capability. Distinct from standalone fans
        (workMode / fanSpeed / oscillation) — issue #74.
        """
        has_toggle = any(
            cap.type == CAPABILITY_TOGGLE and cap.instance == INSTANCE_FAN_TOGGLE for cap in self.capabilities
        )
        has_speed = any(
            cap.type == CAPABILITY_MODE and cap.instance == INSTANCE_FAN_SPEED_MODE for cap in self.capabilities
        )
        return has_toggle and has_speed

    @property
    def supports_reverse_airflow(self) -> bool:
        """Check if the integrated ceiling fan supports reverse airflow."""
        return any(
            cap.type == CAPABILITY_TOGGLE and cap.instance == INSTANCE_REVERSE_AIRFLOW for cap in self.capabilities
        )

    @property
    def supports_fan_oscillation(self) -> bool:
        """Check if the integrated ceiling fan supports oscillation (H1370, #105).

        Keyed on ``fanOscillateToggle`` — the combo-fan instance — NOT the
        standalone fan's ``oscillationToggle`` (see supports_oscillation).
        """
        return any(
            cap.type == CAPABILITY_TOGGLE and cap.instance == INSTANCE_FAN_OSCILLATE for cap in self.capabilities
        )

    def get_ceiling_fan_speed_options(self) -> list[dict[str, Any]]:
        """Get ``fanSpeedMode`` speed options as {"name", "value"} dicts."""
        for cap in self.capabilities:
            if cap.type == CAPABILITY_MODE and cap.instance == INSTANCE_FAN_SPEED_MODE:
                options: list[dict[str, Any]] = cap.parameters.get("options", [])
                return options
        return []

    @property
    def supports_hdmi_source(self) -> bool:
        """Check if device supports HDMI source selection."""
        return any(cap.is_hdmi_source for cap in self.capabilities)

    def get_hdmi_source_options(self) -> list[dict[str, Any]]:
        """Get available HDMI source options from capability parameters."""
        for cap in self.capabilities:
            if cap.is_hdmi_source:
                options: list[dict[str, Any]] = cap.parameters.get("options", [])
                return options
        return []

    @property
    def has_struct_music_mode(self) -> bool:
        """Check if device has STRUCT-based music mode (vs legacy BLE).

        STRUCT-based music mode uses the REST API with a structured payload
        containing musicMode, sensitivity, and optionally autoColor/rgb fields.
        Legacy devices use BLE passthrough via MQTT.
        """
        for cap in self.capabilities:
            if cap.type == CAPABILITY_MUSIC_MODE and cap.instance == INSTANCE_MUSIC_MODE:
                # STRUCT capabilities have 'fields' array in parameters
                return "fields" in cap.parameters
        return False

    def get_music_mode_options(self) -> list[dict[str, Any]]:
        """Extract music mode options from capability fields.

        Returns list of {"name": "Rhythm", "value": 1} dicts.
        Pattern validated in external repositories.
        """
        for cap in self.capabilities:
            if cap.type == CAPABILITY_MUSIC_MODE and cap.instance == INSTANCE_MUSIC_MODE:
                for f in cap.parameters.get("fields", []):
                    if f.get("fieldName") == "musicMode":
                        options: list[dict[str, Any]] = f.get("options", [])
                        return options
        return []

    @property
    def music_mode_requires_rgb(self) -> bool:
        """True when the musicMode STRUCT declares ``rgb`` as a required field.

        The H2800 Monitor Light Bar marks ``rgb`` required even for
        ``autoColor=1``, and the cloud API rejects a payload without it
        (HTTP 400 "Missing parameter"). Other lights treat ``rgb`` as optional
        and are left unchanged.
        """
        for cap in self.capabilities:
            if cap.type == CAPABILITY_MUSIC_MODE and cap.instance == INSTANCE_MUSIC_MODE:
                for f in cap.parameters.get("fields", []):
                    if f.get("fieldName") == "rgb":
                        return bool(f.get("required"))
        return False

    def get_music_sensitivity_range(self) -> tuple[int, int]:
        """Extract sensitivity range from capability fields.

        Returns (min, max) tuple, defaulting to (0, 100).
        """
        for cap in self.capabilities:
            if cap.type == CAPABILITY_MUSIC_MODE and cap.instance == INSTANCE_MUSIC_MODE:
                for f in cap.parameters.get("fields", []):
                    if f.get("fieldName") == "sensitivity":
                        range_info = f.get("range", {})
                        return (range_info.get("min", 0), range_info.get("max", 100))
        return (0, 100)

    def get_temperature_range(self) -> tuple[int, int]:
        """Extract temperature range from capability.

        Parses STRUCT-based temperature_setting capability where the range
        is nested inside the fields array under the 'temperature' field.

        Returns (min, max) tuple, defaulting to (16, 35) Celsius.
        """
        for cap in self.capabilities:
            if cap.type == CAPABILITY_TEMPERATURE_SETTING and cap.instance == INSTANCE_TARGET_TEMPERATURE:
                for f in cap.parameters.get("fields", []):
                    if f.get("fieldName") == "temperature":
                        range_data = f.get("range", {})
                        return (
                            int(range_data.get("min", 16)),
                            int(range_data.get("max", 35)),
                        )
        return (16, 35)

    @property
    def supports_kettle_temperature(self) -> bool:
        """Check if device exposes the kettle ``sliderTemperature`` setpoint."""
        return self.get_capability(CAPABILITY_TEMPERATURE_SETTING, INSTANCE_SLIDER_TEMPERATURE) is not None

    def get_kettle_temperature_range(self) -> tuple[int, int]:
        """The ``sliderTemperature`` range, in °C (40-100 on the H7175)."""
        cap = self.get_capability(CAPABILITY_TEMPERATURE_SETTING, INSTANCE_SLIDER_TEMPERATURE)
        for f in cap.parameters.get("fields", []) if cap is not None else []:
            if f.get("fieldName") == "temperature":
                range_data = f.get("range") or {}
                return (int(range_data.get("min", 40)), int(range_data.get("max", 100)))
        return (40, 100)

    def get_kettle_mode_options(self) -> list[dict[str, Any]]:
        """The kettle's ``workMode`` STRUCT as selectable modes.

        Each workMode option becomes one mode, its modeValue the option's
        ``defaultValue`` (0 when absent). A workMode whose modeValue entry has
        nested options (the H7175's "Custom" with slots 1-4) becomes one mode
        per nested value. Every mode gets a stable snake_case ``key`` from
        its name ("Green Tea" -> ``green_tea``, "Custom" slot 2 ->
        ``custom_2``), the entity state; a name with no usable characters
        gets ``mode_<workMode>_<modeValue>``. A later duplicate key is dropped.

        Returns:
            ``[{"key", "name", "work_mode", "mode_value", "slotted"}, ...]`` in
            capability order; ``slotted`` marks the modes from nested values.
        """
        cap = self.get_capability(CAPABILITY_WORK_MODE, INSTANCE_WORK_MODE)
        fields = {f.get("fieldName"): f for f in (cap.parameters.get("fields", []) if cap is not None else [])}
        mode_values = {
            str(opt["name"]): opt for opt in (fields.get("modeValue") or {}).get("options", []) if opt.get("name")
        }
        result: list[dict[str, Any]] = []
        for wm_opt in (fields.get("workMode") or {}).get("options", []):
            name = str(wm_opt.get("name") or "").strip()
            entry = mode_values.get(name, {})
            name = KETTLE_MODE_NAMES.get(self.sku.upper(), {}).get(name, name)
            work_mode = _coerce_int(wm_opt.get("value"))
            if not name or work_mode is None:
                continue
            nested = [_coerce_int(o.get("value")) for o in entry.get("options") or [] if isinstance(o, dict)]
            slots = [value for value in nested if value is not None]
            base = re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_")
            choices = (
                [(f"{base}_{v}" if base else "", f"{name} {v}", v, True) for v in slots]
                if slots
                else [(base, name, _coerce_int(entry.get("defaultValue")) or 0, False)]
            )
            for key, label, mode_value, slotted in choices:
                key = key or f"mode_{work_mode}_{mode_value}"
                if all(mode["key"] != key for mode in result):
                    result.append(
                        {
                            "key": key,
                            "name": label,
                            "work_mode": work_mode,
                            "mode_value": mode_value,
                            "slotted": slotted,
                        }
                    )
        return result

    def get_fan_speed_options(self) -> list[dict[str, Any]]:
        """Extract fan speed options from work_mode capability.

        Parses both workMode and modeValue fields, flattening nested
        sub-options. For example, H7131 has gearMode containing
        Low/Medium/High sub-options in the modeValue field.

        Returns list of {"name": "Low", "work_mode": 1, "mode_value": 0} dicts.
        """
        for cap in self.capabilities:
            if cap.type == CAPABILITY_WORK_MODE and cap.instance == INSTANCE_WORK_MODE:
                work_mode_field: dict[str, Any] | None = None
                mode_value_field: dict[str, Any] | None = None
                for f in cap.parameters.get("fields", []):
                    if f.get("fieldName") == "workMode":
                        work_mode_field = f
                    elif f.get("fieldName") == "modeValue":
                        mode_value_field = f

                if not work_mode_field:
                    return []

                # Build modeValue lookup by name
                mv_lookup: dict[str, dict[str, Any]] = {}
                if mode_value_field:
                    for mv_opt in mode_value_field.get("options", []):
                        name = mv_opt.get("name", "")
                        if name:
                            mv_lookup[name] = mv_opt

                result: list[dict[str, Any]] = []
                for wm_opt in work_mode_field.get("options", []):
                    wm_name = wm_opt.get("name", "")
                    wm_value = wm_opt.get("value")
                    if not wm_name or wm_value is None:
                        continue

                    # Check for nested sub-options (e.g., gearMode → Low/Medium/High)
                    mv_entry = mv_lookup.get(wm_name, {})
                    sub_options: list[dict[str, Any]] = mv_entry.get("options", [])

                    if sub_options:
                        for sub_opt in sub_options:
                            sub_name = sub_opt.get("name", "")
                            sub_value = sub_opt.get("value")
                            if sub_value is not None:
                                if not sub_name:
                                    sub_name = f"Speed {sub_value}"
                                result.append(
                                    {
                                        "name": sub_name,
                                        "work_mode": wm_value,
                                        "mode_value": sub_value,
                                    }
                                )
                    else:
                        default_mv: int = mv_entry.get("defaultValue", 0)
                        result.append(
                            {
                                "name": wm_name,
                                "work_mode": wm_value,
                                "mode_value": default_mv,
                            }
                        )

                return result
        return []

    def get_purifier_mode_options(self) -> list[dict[str, Any]]:
        """Extract purifier mode options from capability.

        Supports two patterns:
        1. Simple CAPABILITY_MODE with options (e.g., H6006)
        2. Complex CAPABILITY_WORK_MODE with nested modeValue options (e.g., H7127)

        Returns list of {"name": "Sleep", "value": 1} dicts.
        For work_mode capabilities, extracts gearMode options.
        """
        # Pattern 1: Simple CAPABILITY_MODE (e.g., H6006)
        for cap in self.capabilities:
            if cap.type == CAPABILITY_MODE and cap.instance == INSTANCE_PURIFIER_MODE:
                options: list[dict[str, Any]] = cap.parameters.get("options", [])
                return options

        # Pattern 2: Complex CAPABILITY_WORK_MODE (e.g., H7127)
        # Some purifiers use work_mode like fans, with modeValue options
        for cap in self.capabilities:
            if cap.type == CAPABILITY_WORK_MODE and cap.instance == "workMode":
                # Extract gear mode options from modeValue field in STRUCT
                fields = cap.parameters.get("fields", [])
                for f in fields:
                    if f.get("fieldName") == "modeValue":
                        options = f.get("options", [])
                        # Find the gearMode options within the nested structure
                        for opt in options:
                            if opt.get("name") == "gearMode":
                                gear_options: list[dict[str, Any]] = opt.get("options", [])
                                if gear_options:
                                    return gear_options
        return []

    @property
    def purifier_gear_work_mode(self) -> int | None:
        """Return the workMode value that selects gearMode speeds, or None.

        H7124/H7129/H7126-style purifiers have no ``purifierMode`` capability;
        their Mode select options come from the ``workMode`` capability's
        ``gearMode`` sub-options (``get_purifier_mode_options`` pattern 2), and
        selecting one must be sent as ``WorkModeCommand(work_mode=..., mode_value=...)``
        rather than ``ModeCommand(purifierMode)``. Returns None when a real
        ``purifierMode`` mode capability exists (e.g. H6006), so callers keep
        using ``ModeCommand`` for those devices.
        """
        for cap in self.capabilities:
            if cap.type == CAPABILITY_MODE and cap.instance == INSTANCE_PURIFIER_MODE:
                return None

        for cap in self.capabilities:
            if cap.type == CAPABILITY_WORK_MODE and cap.instance == "workMode":
                fields = cap.parameters.get("fields", [])
                for f in fields:
                    if f.get("fieldName") == "workMode":
                        for opt in f.get("options", []):
                            if opt.get("name") == "gearMode":
                                value = opt.get("value")
                                if isinstance(value, int):
                                    return value
                return 1
        return None

    def get_preset_scene_options(self) -> list[dict[str, Any]]:
        """Extract presetScene options for aroma diffusers (H7161, issue #99).

        Returns the capability's ``options`` list — each a
        ``{"name": "Bach", "value": 171396}`` dict. ``name`` is localized; the
        control payload must key on the integer ``value``. Empty list if the
        device has no presetScene mode capability.
        """
        for cap in self.capabilities:
            if cap.type == CAPABILITY_MODE and cap.instance == INSTANCE_PRESET_SCENE:
                options: list[dict[str, Any]] = cap.parameters.get("options", [])
                return options
        return []

    @property
    def is_light_device(self) -> bool:
        """Check if device is a light (not a plain plug, fan, or other appliance).

        An outlet extender that exposes an RGB / tunable-white nightlight
        (e.g. H5089) IS a light for that nightlight, so a plug is only
        excluded when it has no color capability. Plain plugs (on/off only)
        stay switch-only. Fixes #59 — the #54 appliance filter over-reached
        and removed the H5089's color light entity.
        """
        if (
            self.is_fan
            or self.is_heater
            or self.is_purifier
            or self.is_humidifier
            or self.is_kettle
            or self.is_aroma_diffuser
            or self.is_ice_maker
        ):
            return False
        # An outlet extender whose colour belongs to a nightlight (it also
        # exposes nightlightToggle) is represented by a dedicated nightlight
        # light entity, not a conflated main light on the outlet's powerSwitch
        # (issue #114, refines #59).
        if self.is_plug and self.supports_night_light:
            return False
        if self.is_plug and not (self.supports_rgb or self.supports_color_temp):
            return False
        return self.device_type == DEVICE_TYPE_LIGHT or self.supports_rgb or self.supports_color_temp

    @property
    def has_nightlight_light(self) -> bool:
        """Whether the device's nightlight warrants a full light entity (#114).

        True for appliances whose only light is the nightlight (e.g. the H5089
        outlet extender, H7124 purifier): the nightlight has on/off
        (nightlightToggle) plus brightness/colour, so it maps onto a light
        entity. A real light (is_light_device) owns brightness/colour for its
        main light, so its nightlight stays a simple on/off switch.
        """
        if self.is_light_device:
            return False
        return self.supports_night_light and (
            self.supports_brightness or self.supports_rgb or self.supports_color_temp
        )

    @property
    def supports_nightlight_scene(self) -> bool:
        """Check if device exposes a nightlightScene mode capability (#114)."""
        return any(
            cap.type == CAPABILITY_MODE and cap.instance == INSTANCE_NIGHTLIGHT_SCENE for cap in self.capabilities
        )

    def get_nightlight_scene_options(self) -> list[dict[str, Any]]:
        """Extract nightlightScene options as {"name", "value"} dicts (#114)."""
        for cap in self.capabilities:
            if cap.type == CAPABILITY_MODE and cap.instance == INSTANCE_NIGHTLIGHT_SCENE:
                options: list[dict[str, Any]] = cap.parameters.get("options", [])
                return options
        return []

    @property
    def brightness_range(self) -> tuple[int, int]:
        """Get brightness range from capability. Default (0, 100)."""
        for cap in self.capabilities:
            if cap.is_brightness:
                return cap.brightness_range
        return (0, 100)

    @property
    def color_temp_range(self) -> ColorTempRange | None:
        """Get color temperature range if supported."""
        for cap in self.capabilities:
            if cap.is_color_temp:
                return ColorTempRange.from_capability({"parameters": cap.parameters})
        return None

    @property
    def segment_count(self) -> int:
        """Get number of segments for RGBIC devices.

        Priority order:

        1. ``bff_segment_count`` — for SKUs in ``BFF_SEGMENT_COUNT_SKUS`` (e.g.
           H3A53, whose count follows the installed length), the count the
           account reports; ignored when unset or not positive.
        2. ``SKU_SEGMENT_OVERRIDES`` — authoritative for known SKUs (e.g. H7075
           has 3 physical sections even though the API reports 15).
        3. ``fields[].size.max`` — defensive clamp on the API-reported count,
           since ``size.max`` is the protocol-level array ceiling that matches
           physical sections on devices where ``elementRange.max`` over-reports.
        4. The parser's raw ``elementRange.max + 1`` (or ``segmentCount``).

        The size.max clamp is applied to the API count *before* the override
        lookup so unknown SKUs that follow the same over-reporting pattern as
        the H7075 are caught automatically, while known SKUs still trust the
        explicit override entry.
        """
        resolution = self.segment_count_resolution
        return resolution["effective"] if resolution else 0

    @property
    def segment_count_resolution(self) -> dict[str, Any] | None:
        """Show how :attr:`segment_count` was derived, for diagnostics.

        Returns None for devices without a segment capability. Otherwise:
        ``api_count`` (the parser's raw count), ``size_max`` (the
        ``fields[].size.max`` ceiling, or None), ``override`` (the
        ``SKU_SEGMENT_OVERRIDES`` entry, or None), ``bff`` (the
        ``bff_segment_count`` value, or None), ``effective`` (what
        :attr:`segment_count` returns), and ``source``: ``bff`` (an
        allow-listed SKU with a positive BFF count), ``override``,
        ``size_max`` (the clamp lowered the API count) or ``api``.
        """
        for cap in self.capabilities:
            if cap.is_segment_color:
                params = cap.parameters
                seg = SegmentCapability.from_capability({"parameters": params})
                api_count = seg.segment_count if seg else 0

                # Defensive clamp: the API's size.max is the protocol-level
                # array-size ceiling, which matches the physical sections on
                # SKUs like the H7075 where elementRange.max over-reports.
                size_max: int | None = None
                for f in params.get("fields", []):
                    if f.get("fieldName") == "segment":
                        size = f.get("size") or {}
                        if "max" in size:
                            size_max = size["max"]
                            break

                # Apply size.max clamp first so it acts as an automatic
                # safety net for unknown SKUs; then let SKU_SEGMENT_OVERRIDES
                # override as the authoritative source for known ones.
                clamped = min(api_count, size_max) if size_max is not None else api_count
                override = SKU_SEGMENT_OVERRIDES.get(self.sku.upper())
                bff = self.bff_segment_count
                if self.sku.upper() in BFF_SEGMENT_COUNT_SKUS and bff is not None and bff > 0:
                    effective, source = bff, "bff"
                elif override is not None:
                    effective, source = override, "override"
                elif clamped < api_count:
                    effective, source = clamped, "size_max"
                else:
                    effective, source = api_count, "api"
                return {
                    "api_count": api_count,
                    "size_max": size_max,
                    "override": override,
                    "bff": bff,
                    "effective": effective,
                    "source": source,
                }
        return None

    def get_capability(self, cap_type: str, instance: str) -> GoveeCapability | None:
        """Get a specific capability by type and instance."""
        for cap in self.capabilities:
            if cap.type == cap_type and cap.instance == instance:
                return cap
        return None

    def with_synthetic_color_rgb(self) -> GoveeDevice:
        """Return a copy with a colorRgb capability added when the API omitted it (#240).

        Returns:
            This device unchanged when it already has colorRgb, else a copy
            with a synthesised INTEGER 0..16777215 colorRgb capability.
        """
        if self.supports_rgb:
            return self
        cap = GoveeCapability(
            type=CAPABILITY_COLOR_SETTING,
            instance=INSTANCE_COLOR_RGB,
            parameters={"dataType": "INTEGER", "range": {"min": 0, "max": 16777215}},
        )
        return replace(self, capabilities=(*self.capabilities, cap))

    def with_synthetic_color_temp(self, min_kelvin: int, max_kelvin: int) -> GoveeDevice:
        """Return a copy with a colorTemperatureK capability added when the API omitted it.

        Args:
            min_kelvin: Lowest colour temperature the device accepts.
            max_kelvin: Highest colour temperature the device accepts.

        Returns:
            This device unchanged when it already has colorTemperatureK, else
            a copy with a synthesised capability for that range.
        """
        if self.supports_color_temp:
            return self
        cap = GoveeCapability(
            type=CAPABILITY_COLOR_SETTING,
            instance=INSTANCE_COLOR_TEMP,
            parameters={"dataType": "INTEGER", "range": {"min": min_kelvin, "max": max_kelvin}},
        )
        return replace(self, capabilities=(*self.capabilities, cap))

    def with_synthetic_segments(self, count: int) -> GoveeDevice:
        """Return a copy with segment colour and brightness capabilities added (#326).

        Args:
            count: Number of individually addressable lights.

        Returns:
            This device unchanged when it already advertises segments, else a
            copy with synthesised segmentedColorRgb and segmentedBrightness
            capabilities.
        """
        if self.supports_segments:
            return self
        segment_field = {"fieldName": "segment", "elementRange": {"min": 0, "max": count - 1}}
        color = GoveeCapability(
            type=CAPABILITY_SEGMENT_COLOR,
            instance=INSTANCE_SEGMENT_COLOR,
            parameters={"dataType": "STRUCT", "fields": [segment_field]},
        )
        brightness = GoveeCapability(
            type=CAPABILITY_SEGMENT_COLOR,
            instance=INSTANCE_SEGMENT_BRIGHTNESS,
            parameters={
                "dataType": "STRUCT",
                "fields": [segment_field, {"fieldName": "brightness", "range": {"min": 0, "max": 100}}],
            },
        )
        return replace(self, capabilities=(*self.capabilities, color, brightness))

    @classmethod
    def from_api_response(cls, data: dict[str, Any]) -> GoveeDevice:
        """Create GoveeDevice from API response data.

        Args:
            data: Device dict from /user/devices endpoint.

        Returns:
            GoveeDevice instance.
        """
        device_id = data.get("device", "")
        sku = data.get("sku", "")
        if not device_id or not sku:
            raise ValueError(f"Device missing required fields: device_id={device_id!r}, sku={sku!r}")
        name = data.get("deviceName", sku)
        device_type = data.get("type", "devices.types.light")

        is_group = looks_like_group_id(device_id, device_type)

        # Parse capabilities
        raw_caps = data.get("capabilities", [])
        capabilities = []
        for raw_cap in raw_caps:
            cap = GoveeCapability(
                type=raw_cap.get("type", ""),
                instance=raw_cap.get("instance", ""),
                # ``or {}``: a null parameters block must not become None.
                parameters=raw_cap.get("parameters") or {},
            )
            capabilities.append(cap)

        return cls(
            device_id=device_id,
            sku=sku,
            name=name,
            device_type=device_type,
            capabilities=tuple(capabilities),
            is_group=is_group,
        )

    @classmethod
    def synthetic_thermometer(cls, device_id: str, sku: str, name: str, hub_device_id: str = "") -> GoveeDevice:
        """Build a thermometer GoveeDevice for a BFF-discovered thermo-hygrometer.

        Devices in ``THERMO_HYGRO_BFF_SKUS`` (e.g. H5301) are absent from the
        Developer API ``/user/devices`` list, so they have no capability payload
        to parse. We synthesize ``sensorTemperature`` / ``sensorHumidity``
        property capabilities — identical in shape to what a Developer-API
        thermometer would expose — so ``supports_temperature_sensor`` /
        ``supports_humidity_sensor`` / ``is_thermometer`` all return True and the
        existing sensor platform attaches without special-casing (issue #86).

        SKUs in ``TEMP_ONLY_BFF_SKUS`` (e.g. the H5310 pool thermometer) have no
        hygrometer, so the ``sensorHumidity`` capability is omitted and no
        humidity entity is created for them (issue #97).
        """
        capabilities: list[dict[str, Any]] = [
            {
                "type": CAPABILITY_PROPERTY,
                "instance": INSTANCE_SENSOR_TEMPERATURE,
                "parameters": {},
            }
        ]
        if sku not in TEMP_ONLY_BFF_SKUS:
            capabilities.append(
                {
                    "type": CAPABILITY_PROPERTY,
                    "instance": INSTANCE_SENSOR_HUMIDITY,
                    "parameters": {},
                }
            )
        device = cls.from_api_response(
            {
                "device": device_id,
                "sku": sku,
                "deviceName": name,
                "type": DEVICE_TYPE_THERMOMETER,
                "capabilities": capabilities,
            }
        )
        if hub_device_id:
            device = replace(device, hub_device_id=hub_device_id)
        return device

    @classmethod
    def synthetic_ble_only(cls, device_id: str, sku: str, name: str) -> GoveeDevice:
        """Build a GoveeDevice for a device controlled over Bluetooth only.

        Used for devices the Developer API does not list (an H6604 paired to
        Matter disappears from it). Carries only DreamView, the one control
        its BLE transport sends that no other integration can: there is no
        state readback, so a power or light entity could not show the truth,
        and a Matter-paired box already gets those from Matter.

        Args:
            device_id: Govee device ID or BLE MAC the user entered.
            sku: Model to build the device as.
            name: Default device name.

        Returns:
            A light-type device with a DreamView toggle capability.
        """
        return cls.from_api_response(
            {
                "device": device_id,
                "sku": sku,
                "deviceName": name,
                "type": DEVICE_TYPE_LIGHT,
                "capabilities": [
                    {
                        "type": CAPABILITY_TOGGLE,
                        "instance": INSTANCE_DREAMVIEW,
                        "parameters": {
                            "dataType": "ENUM",
                            "options": [{"name": "on", "value": 1}, {"name": "off", "value": 0}],
                        },
                    },
                ],
            }
        )

    @classmethod
    def synthetic_probe_thermometer(cls, device_id: str, sku: str, name: str) -> GoveeDevice:
        """Build a GoveeDevice for a BFF-discovered probe thermometer.

        Deliberately carries NO ``sensorTemperature`` capability, unlike
        :meth:`synthetic_thermometer`. A probe thermometer has one reading
        per probe and channel, which a single capability cannot express;
        granting it would create a generic temperature entity that sits at
        unknown forever. The per-probe entities in ``sensor.py`` attach on
        :attr:`is_probe_thermometer` instead.
        """
        return cls.from_api_response(
            {
                "device": device_id,
                "sku": sku,
                "deviceName": name,
                "type": DEVICE_TYPE_THERMOMETER,
                "capabilities": [],
            }
        )


@dataclass(frozen=True)
class GoveeLeakSensor:
    """Represents a Govee leak sensor sub-device (e.g., H5058).

    These sensors communicate via LoRa to a hub (e.g., H5043) which relays
    events to the Govee cloud. They are discovered via the BFF device API
    and receive real-time updates via MQTT multiSync messages.
    """

    device_id: str  # Sensor MAC (e.g., "01:32:7A:C4:06:03:0D:0C")
    name: str  # User-assigned name (e.g., "Kitchen sink")
    sku: str  # Model (e.g., "H5058")
    hub_device_id: str  # Hub device ID (e.g., "09:C2:60:74:F4:64:AB:FA")
    sno: int  # Sensor slot on hub (0-14), maps to MQTT packet byte 2
    hw_version: str = ""  # Hardware version
    sw_version: str = ""  # Software version


@dataclass
class GoveeLeakSensorState:
    """Mutable state for a leak sensor, updated from BFF API and MQTT."""

    is_wet: bool = False
    battery: int | None = None  # 0-100%
    online: bool = True  # Sensor connected to gateway
    gateway_online: bool = True  # Gateway hub connected to cloud
    last_wet_time: int | None = None  # Epoch ms of last leak event
    read: bool = True  # Alert acknowledged in Govee app
    last_mqtt_wet_at: float = 0.0  # time.time() when MQTT last set is_wet=True
    upper_probe_wet: bool | None = None  # H5059 dual-probe only; None = not yet reported (#224)
    lower_probe_wet: bool | None = None  # H5059 dual-probe only; None = not yet reported (#224)


def leak_sensor_device_info(sensor: GoveeLeakSensor, domain: str, hub_link: dict[str, Any]) -> DeviceInfo:
    """Build the HA DeviceInfo for a leak sensor.

    Shared across binary_sensor, sensor, and event platforms.

    Args:
        sensor: The leak sensor.
        domain: Integration domain.
        hub_link: Hub link keys from ``registry.hub_link_info`` (models stay I/O-free).

    Returns:
        DeviceInfo for the sensor, linked to its hub per ``hub_link``.
    """
    info = DeviceInfo(
        identifiers={(domain, sensor.device_id)},
        name=sensor.name,
        manufacturer="Govee",
        model=sensor.sku,
    )
    for key, value in hub_link.items():
        cast(Any, info)[key] = value
    if sensor.hw_version:
        info["hw_version"] = sensor.hw_version
    if sensor.sw_version:
        info["sw_version"] = sensor.sw_version
    return info
