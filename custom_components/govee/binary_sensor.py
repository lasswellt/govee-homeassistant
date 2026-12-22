"""Binary sensor platform for Govee integration.

Exposes per-device connectivity status for each transport (Cloud REST
API, AWS IoT MQTT, direct BLE, local LAN) as CONNECTIVITY diagnostic
entities.

Also provides leak sensor binary sensors:
- Moisture detection (real-time via MQTT multiSync)
- Sensor connectivity (BFF API polling)
- Gateway connectivity (BFF API polling)

Entities are opt-in via the ``expose_transport_entities`` option to avoid
creating 3×N diagnostic entities by default.
"""

from __future__ import annotations

import logging
from typing import Any, Literal

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from .const import (
    CONF_EXPOSE_TRANSPORT_ENTITIES,
    DEFAULT_EXPOSE_TRANSPORT_ENTITIES,
    DOMAIN,
    LEAK_DUAL_PROBE_SKUS,
)
from .coordinator import GoveeConfigEntry, GoveeCoordinator
from .entity import GoveeEntity
from .ice_maker import ice_maker_binary_sensors
from .kettle.entities import kettle_binary_sensors
from .models import TransportKind
from .models.transport import TRANSPORT_KINDS
from .models.device import GoveeLeakSensor, leak_sensor_device_info
from .registry import hub_link_info

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0


# (transport, translation_key); icons live in icons.json under the key.
_TRANSPORT_SPECS: tuple[tuple[TransportKind, str], ...] = (
    ("cloud_api", "cloud_api_connectivity"),
    ("mqtt", "mqtt_connectivity"),
    ("ble", "ble_connectivity"),
    ("lan", "lan_connectivity"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GoveeConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Govee binary sensors from a config entry."""
    coordinator: GoveeCoordinator = entry.runtime_data

    entities: list[BinarySensorEntity] = []

    # Water-tank-full sensor for dehumidifiers — always exposed since it
    # maps to a real device event and there's one per device, not 3×N. The
    # H7150's status-frame bucket flag (account login) drives the same sensor;
    # it is still created on the event capability, which every H7150 seen so
    # far lists, so an API-key-only setup never gets one nothing can write.
    for device in coordinator.devices.values():
        if device.is_group:
            continue
        if device.supports_water_full_event:
            entities.append(GoveeWaterFullBinarySensor(coordinator, device))
        # Pump-fault sensor for pump-model dehumidifiers (H7152 "Max") — a
        # separate alert from water-tank-full, reached via a decoded AWS IoT
        # status frame rather than a capability (see GoveePumpStateBinarySensor).
        if device.supports_pump_state:
            entities.append(GoveePumpStateBinarySensor(coordinator, device))
        # Standalone water-leak detectors (H5054) that surface in the developer
        # device list with a bodyAppearedEvent capability — issue #62. Presence
        # sensors (H5127) share that instance but are excluded here (they get an
        # occupancy sensor below instead of a moisture one) — issue #124.
        # Hub-attached sensors (H5058 via H5043) expose the same capability but
        # already get a moisture entity from the BFF/multiSync path, which
        # arrived first on the trips measured so far — skip them rather than
        # duplicate. Fails open by design: an empty roster (API-key-only setup,
        # or a BFF outage at boot) creates the entity rather than leaving the
        # sensor blind — see test_outage_leaves_a_working_moisture_entity.
        # The cost is accepted knowingly: a row seeded during an outage is
        # suppressed on the next healthy boot, and the repairs notice reports
        # it. A stale row the user is told about beats a blind leak sensor.
        if device.supports_water_leak_event and not coordinator.is_bff_leak_sensor(device.device_id):
            entities.append(GoveeWaterLeakBinarySensor(coordinator, device))
        # mmWave presence/occupancy sensors (H5127) — issue #124. They expose
        # the generic bodyAppearedEvent capability with Presence/Absence
        # options, so they were previously mis-created as moisture sensors.
        if device.supports_presence_event:
            entities.append(GoveeOccupancyBinarySensor(coordinator, device))
        # H6604 HDMI input signal, read locally over Bluetooth while the owner
        # has turned on the HDMI signal option.
        if coordinator.supports_hdmi_signal(device.device_id) is True:
            entities.append(GoveeHdmiSignalBinarySensor(coordinator, device))
        # Overall per-device connectivity (one entity, always exposed) — carries
        # the full per-transport last-received / last-sent breakdown as
        # attributes. The granular per-transport entities below stay opt-in.
        entities.append(GoveeDeviceConnectivity(coordinator, device))
        # What the account data says about a BFF thermometer, which the
        # transport-based connectivity above does not show (#258).
        if coordinator.is_bff_thermometer(device.device_id):
            entities.append(GoveeReportedOnlineBinarySensor(coordinator, device))

    # Transport connectivity entities are opt-in to avoid creating 3×N
    # diagnostic entities by default.
    if entry.options.get(CONF_EXPOSE_TRANSPORT_ENTITIES, DEFAULT_EXPOSE_TRANSPORT_ENTITIES):
        for device in coordinator.devices.values():
            if device.is_group:
                continue
            for kind, translation_key in _TRANSPORT_SPECS:
                entities.append(
                    GoveeTransportConnectivity(
                        coordinator=coordinator,
                        device=device,
                        transport=kind,
                        translation_key=translation_key,
                    )
                )
    else:
        _LOGGER.debug("Transport connectivity entities disabled via options; skipping")

    entities.extend(kettle_binary_sensors(coordinator))
    entities.extend(ice_maker_binary_sensors(coordinator))

    # Leak sensor entities — always exposed when leak sensors are discovered.
    # Register hub devices first so leak sensors' `via_device` link resolves
    # (must run after orphan-cleanup in __init__.py, hence here, not in
    # the coordinator's _async_setup).
    coordinator.register_leak_hubs()
    seen_hubs: set[str] = set()
    for sensor in coordinator.leak_sensors.values():
        entities.append(GoveeLeakBinarySensor(coordinator, sensor))
        entities.append(GoveeLeakOnlineSensor(coordinator, sensor))
        if sensor.sku.upper() in LEAK_DUAL_PROBE_SKUS:
            entities.append(GoveeLeakProbeBinarySensor(coordinator, sensor, "upper"))
            entities.append(GoveeLeakProbeBinarySensor(coordinator, sensor, "lower"))
        if sensor.hub_device_id and sensor.hub_device_id not in seen_hubs:
            seen_hubs.add(sensor.hub_device_id)
            entities.append(GoveeLeakHubOnlineSensor(coordinator, sensor.hub_device_id))

    if entities:
        async_add_entities(entities)
        _LOGGER.debug("Set up %d binary sensor entities", len(entities))


class GoveeWaterFullBinarySensor(GoveeEntity, BinarySensorEntity, RestoreEntity):
    """Binary sensor reporting the water-tank-full event for dehumidifiers.

    Latch semantics (issue #118): a ``waterFullEvent`` value=1 push latches
    the sensor to Problem — it fires when the tank is full OR the bucket is
    pulled out. Govee sends no "cleared" counterpart (confirmed live across
    two pull→re-insert cycles), so the latch persists until the paired
    Clear Water Alert button is pressed. RestoreEntity keeps an active alert
    across HA restarts instead of silently clearing it to unknown. The
    ``changed_at`` attribute carries the time of the last event or manual
    clear for custom automations.

    The H7150 also reports its bucket switch as a live flag in every AWS IoT
    status push (``aa 17`` byte 5, see
    :meth:`GoveeDeviceState.update_water_full_from_frames`, account login
    required), so on that model the sensor turns off by itself once the bucket
    is back in place and turns on even when the event push never arrives.
    ``changed_at`` then marks each flag change and survives restarts. The
    sensor still needs the ``waterFullEvent`` capability to be created.
    """

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "govee_water_full"

    def __init__(
        self,
        coordinator: GoveeCoordinator,
        device: Any,
    ) -> None:
        """Initialize the water-full binary sensor."""
        super().__init__(coordinator, device)
        self._attr_unique_id = f"{device.device_id}_water_full"

    async def async_added_to_hass(self) -> None:
        """Restore the latched alert across HA restarts (#118).

        Previously a restart silently cleared an active alert to unknown —
        a false "OK" while the tank was still full. The coordinator only
        applies the restored snapshot when no live event has landed first.
        """
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is None or last_state.state not in ("on", "off"):
            return
        raw_ts = last_state.attributes.get("changed_at")
        changed_at = dt_util.parse_datetime(raw_ts) if isinstance(raw_ts, str) else None
        self.coordinator.restore_water_full(self._device_id, last_state.state == "on", changed_at)

    @property
    def is_on(self) -> bool | None:
        """Return True when the water tank is full."""
        state = self.device_state
        return state.water_full if state else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Merge ``changed_at`` (last event or manual clear) into base attrs."""
        attrs = dict(super().extra_state_attributes)
        changed = self.coordinator.water_full_changed_at(self._device_id)
        if changed is not None:
            attrs["changed_at"] = changed.isoformat()
        return attrs


class GoveePumpStateBinarySensor(GoveeEntity, BinarySensorEntity):
    """Pump-fault sensor for pump-model dehumidifiers (H7152 "Max"), issue #114 follow-up.

    Separate from :class:`GoveeWaterFullBinarySensor` — the app treats a
    pump fault (e.g. a clogged drain hose) and "Water Tank Full" as distinct
    alerts, and this one is reachable through a completely different channel:
    it has no capability entry, no OpenAPI event, and no flat MQTT ``state``
    key (all three confirmed empty during a live fault) — only a bit in the
    AWS IoT status push's BLE-format ``op.command`` frames, decoded in
    :meth:`GoveeDeviceState.update_pump_state_from_frames`.

    Unlike ``waterFullEvent``, this is a live/level flag: it clears on its own
    once the device reports the fault gone, so no clear-alert button/latch is
    needed here.
    """

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "govee_pump_state"

    def __init__(self, coordinator: GoveeCoordinator, device: Any) -> None:
        """Initialize the pump-abnormal binary sensor."""
        super().__init__(coordinator, device)
        self._attr_unique_id = f"{device.device_id}_pump_state"

    @property
    def is_on(self) -> bool | None:
        """Return True while the pump-fault flag is set."""
        state = self.device_state
        return state.pump_state if state else None


class GoveeWaterLeakBinarySensor(GoveeEntity, BinarySensorEntity):
    """Binary sensor reporting a water-leak trip for standalone detectors (H5054).

    Detected via the ``bodyAppearedEvent`` capability on the developer-API
    device, but the trip itself never reaches the developer API or AWS IoT —
    H5054 is a 433 MHz RF-only sensor bridged to the cloud by an H5040 gateway
    (issue #62). The coordinator polls the account ``warnMessage`` history for
    the leak state and writes it to ``state.water_leak``.
    """

    _attr_device_class = BinarySensorDeviceClass.MOISTURE
    _attr_translation_key = "govee_water_leak"

    def __init__(
        self,
        coordinator: GoveeCoordinator,
        device: Any,
    ) -> None:
        """Initialize the water-leak binary sensor."""
        super().__init__(coordinator, device)
        self._attr_unique_id = f"{device.device_id}_water_leak"

    @property
    def available(self) -> bool:
        """Available whenever the coordinator is — not gated on device online.

        H5054 water detectors are sleepy battery devices that report
        ``online: false`` at poll time (they wake only to push an event). The
        base ``GoveeEntity.available`` gates on ``state.online``, which would
        render the leak sensor permanently unavailable — the device shows up
        with an error and a real leak could never surface. Report availability
        from the coordinator instead, like the connectivity sensors do.
        """
        return self.coordinator.last_update_success

    @property
    def is_on(self) -> bool:
        """Return True when water is detected, else dry.

        ``state.water_leak`` is ``None`` until the account ``warnMessage`` poll
        first resolves the sensor's status. A moisture sensor with no known trip
        is dry, so report ``False`` in that window rather than surfacing an
        "Unknown" state (issue #145) — a real leak flips it to ``True`` on the
        next poll or MQTT push.
        """
        state = self.device_state
        return bool(state.water_leak) if state else False


class GoveeOccupancyBinarySensor(GoveeEntity, BinarySensorEntity):
    """Occupancy sensor for mmWave presence detectors (H5127) — issue #124.

    The H5127 reports presence via the generic ``bodyAppearedEvent`` capability
    (the same instance the H5054 water detector uses); the two are told apart by
    SKU (``PRESENCE_SENSOR_SKUS``). It was previously mis-classified as a
    moisture/water-leak sensor that could false-alarm; this surfaces it
    correctly as an OCCUPANCY entity and stops the pointless warnMessage leak
    polling.

    Live presence arrives via an MQTT ``status`` push carrying ``triSta``
    (1=present, 0=absent), parsed in ``update_from_mqtt`` and preserved across
    developer polls (which return only ``online`` for this SKU). Until the first
    push the entity reads ``unknown`` — its correct state — rather than the false
    "dry" a moisture sensor showed before.
    """

    _attr_device_class = BinarySensorDeviceClass.OCCUPANCY
    _attr_translation_key = "govee_occupancy"

    def __init__(self, coordinator: GoveeCoordinator, device: Any) -> None:
        """Initialize the occupancy binary sensor."""
        super().__init__(coordinator, device)
        self._attr_unique_id = f"{device.device_id}_occupancy"

    @property
    def available(self) -> bool:
        """Available whenever the coordinator is — not gated on device online.

        Like the H5054 leak sensor, the H5127 is a sleepy device that reports
        ``online: false`` between pushes, which would otherwise hide it.
        """
        return self.coordinator.last_update_success

    @property
    def is_on(self) -> bool | None:
        """Return True when a body is present."""
        state = self.device_state
        return state.presence if state else None


class GoveeHdmiSignalBinarySensor(GoveeEntity, BinarySensorEntity):
    """Whether an H6604's selected HDMI input has a picture.

    The box stays powered on and in video mode when its source stops, and
    goes dark by itself, so power and DreamView can't tell a lit box from a
    dark one. This is the flag the Govee app uses for its "HDMI port is not
    connected to the playback source" notice. It is read over Bluetooth on the
    poll cadence and updated at once from the box's own notification while a
    link is open. ``None`` until the first reply.
    """

    _attr_translation_key = "hdmi_signal"

    def __init__(self, coordinator: GoveeCoordinator, device: Any) -> None:
        """Initialize the HDMI signal binary sensor."""
        super().__init__(coordinator, device)
        self._attr_unique_id = f"{device.device_id}_hdmi_signal"

    @property
    def available(self) -> bool:
        """Follow Bluetooth and the reading's age only; the cloud can't confirm it."""
        return self.coordinator.hdmi_signal_available(self._device_id)

    @property
    def is_on(self) -> bool | None:
        """Return True while the selected HDMI input has a picture."""
        return self.coordinator.hdmi_signal(self._device_id)


class GoveeReportedOnlineBinarySensor(GoveeEntity, BinarySensorEntity):
    """The account data's own online flag for a BFF thermometer (#258).

    The thermometer's availability and its Connectivity diagnostic follow the
    transports and ignore this flag, which flaps between uploads (#97). This
    shows it as is: off when Govee says the sensor is offline, rather than
    the entity going unavailable.
    """

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "reported_online"

    def __init__(self, coordinator: GoveeCoordinator, device: Any) -> None:
        """Initialize the reported-online binary sensor."""
        super().__init__(coordinator, device)
        self._attr_unique_id = f"{device.device_id}_reported_online"

    @property
    def available(self) -> bool:
        """Available whenever the coordinator is and a state exists."""
        return self.coordinator.last_update_success and self.device_state is not None

    @property
    def is_on(self) -> bool | None:
        """Return the online flag from the account data."""
        state = self.device_state
        return None if state is None else state.online


class GoveeDeviceConnectivity(GoveeEntity, BinarySensorEntity):
    """Overall per-device connectivity (one entity per device, always exposed).

    ``is_on`` reflects whether any transport can currently reach the device.
    The full directional breakdown — per-transport last received / last sent /
    last failure — rides along as attributes so users get "last MQTT push /
    receive, last API push / receive" at a glance without enabling the
    granular per-transport entities.
    """

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "device_connectivity"

    def __init__(self, coordinator: GoveeCoordinator, device: Any) -> None:
        """Initialize the overall connectivity binary sensor."""
        super().__init__(coordinator, device)
        self._attr_unique_id = f"{device.device_id}_connectivity"

    @property
    def available(self) -> bool:
        """Available whenever the coordinator is — reports its own on/off.

        Like the per-transport sensors, it must not inherit the device's
        online flag, or an offline device would hide the very diagnostic
        needed to understand why it is offline.
        """
        return self.coordinator.last_update_success

    @property
    def is_on(self) -> bool | None:
        """Return True when any transport is currently usable for this device."""
        if self._device.is_group:
            return True
        any_tracked = False
        for kind in TRANSPORT_KINDS:
            health = self.coordinator.get_transport_health(self._device_id, kind)
            if health is None:
                continue
            any_tracked = True
            if health.is_available:
                return True
        if not any_tracked:
            return None
        return False

    def _last_received(self, kind: TransportKind, health: Any) -> Any:
        """Receive timestamp for a transport (per-device MQTT preferred)."""
        if kind == "mqtt":
            per_device = self.coordinator.mqtt_last_receive_for(self._device_id)
            if per_device is not None:
                return per_device
        return health.last_success_ts

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Per-transport directional freshness breakdown."""
        attrs: dict[str, Any] = {}
        for kind in TRANSPORT_KINDS:
            health = self.coordinator.get_transport_health(self._device_id, kind)
            if health is None:
                continue
            received = self._last_received(kind, health)
            if received is not None:
                attrs[f"{kind}_last_received"] = received.isoformat()
            if health.last_send_ts is not None:
                attrs[f"{kind}_last_sent"] = health.last_send_ts.isoformat()
            if health.last_failure_reason is not None:
                attrs[f"{kind}_last_failure_reason"] = health.last_failure_reason
            attrs[f"{kind}_available"] = health.is_available
        return attrs


class GoveeTransportConnectivity(GoveeEntity, BinarySensorEntity):
    """Per-device connectivity status for a single transport."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: GoveeCoordinator,
        device: Any,
        transport: TransportKind,
        translation_key: str,
    ) -> None:
        """Initialize the connectivity binary sensor."""
        super().__init__(coordinator, device)
        self._transport = transport
        self._attr_translation_key = translation_key
        self._attr_unique_id = f"{device.device_id}_{transport}_connectivity"

    @property
    def is_on(self) -> bool | None:
        """Return True when the transport is currently usable for this device."""
        health = self.coordinator.get_transport_health(self._device_id, self._transport)
        if health is None:
            return None
        return health.is_available

    @property
    def available(self) -> bool:
        """Connectivity sensors are available whenever the coordinator is.

        They report their own state (on/off) rather than inheriting the
        main device's online flag — otherwise an offline device would
        hide the very diagnostic needed to understand why.
        """
        return self.coordinator.last_update_success

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return timestamps and failure reason for this transport."""
        health = self.coordinator.get_transport_health(self._device_id, self._transport)
        if health is None:
            return {}
        attrs: dict[str, Any] = {}
        # Receive direction: last_success_ts is the inbound stamp (poll read or
        # inbound MQTT message). For mqtt, prefer the per-device receive
        # timestamp when present (the hub scalar covers all devices).
        last_received = health.last_success_ts
        if self._transport == "mqtt":
            per_device = self.coordinator.mqtt_last_receive_for(self._device_id)
            if per_device is not None:
                last_received = per_device
        if last_received is not None:
            attrs["last_received"] = last_received.isoformat()
            # Back-compat alias (deprecated, one release) — last_success was the
            # pre-directional combined stamp; now equals the receive timestamp.
            attrs["last_success"] = last_received.isoformat()
        if health.last_send_ts is not None:
            attrs["last_sent"] = health.last_send_ts.isoformat()
        if health.last_failure_ts is not None:
            attrs["last_failure"] = health.last_failure_ts.isoformat()
        if health.last_failure_reason is not None:
            attrs["last_failure_reason"] = health.last_failure_reason
        return attrs


class GoveeLeakBinarySensor(BinarySensorEntity):
    """Binary sensor for Govee leak detection (MQTT real-time).

    Subscribes to the leak-specific dispatcher signal rather than the
    coordinator's generic update to avoid churning unrelated entities.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_device_class = BinarySensorDeviceClass.MOISTURE

    def __init__(self, coordinator: GoveeCoordinator, sensor: GoveeLeakSensor) -> None:
        self._coordinator = coordinator
        self._sensor = sensor
        self._attr_unique_id = f"{sensor.device_id}_leak"
        # name=None → entity uses the device name directly (e.g. "Water heater")
        self._attr_name = None

    @property
    def device_info(self) -> DeviceInfo:
        return leak_sensor_device_info(
            self._sensor,
            DOMAIN,
            hub_link_info(self.hass, (DOMAIN, self._sensor.hub_device_id), self._coordinator._config_entry.entry_id),
        )

    @property
    def is_on(self) -> bool | None:
        state = self._coordinator.leak_states.get(self._sensor.device_id)
        return state.is_wet if state else None

    @property
    def available(self) -> bool:
        return self._sensor.device_id in self._coordinator.leak_states

    async def async_added_to_hass(self) -> None:
        """Subscribe to leak-specific dispatcher signal."""
        self.async_on_remove(async_dispatcher_connect(self.hass, f"{DOMAIN}_leak_update", self._handle_leak_update))

    @callback
    def _handle_leak_update(self) -> None:
        """Handle leak-specific update signal."""
        self.async_write_ha_state()


class GoveeLeakProbeBinarySensor(BinarySensorEntity):
    """Binary sensor for one dual-probe moisture reading (H5059 only, #224).

    The H5059 reports two independent probes (upper/lower) rather than a
    single moisture reading; the aggregate stays on ``GoveeLeakBinarySensor``.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_device_class = BinarySensorDeviceClass.MOISTURE

    def __init__(
        self, coordinator: GoveeCoordinator, sensor: GoveeLeakSensor, probe: Literal["upper", "lower"]
    ) -> None:
        self._coordinator = coordinator
        self._sensor = sensor
        self._probe = probe
        self._attr_unique_id = f"{sensor.device_id}_leak_{probe}_probe"
        self._attr_translation_key = f"leak_{probe}_probe"

    @property
    def device_info(self) -> DeviceInfo:
        return leak_sensor_device_info(
            self._sensor,
            DOMAIN,
            hub_link_info(self.hass, (DOMAIN, self._sensor.hub_device_id), self._coordinator._config_entry.entry_id),
        )

    @property
    def is_on(self) -> bool | None:
        state = self._coordinator.leak_states.get(self._sensor.device_id)
        if state is None:
            return None
        return state.upper_probe_wet if self._probe == "upper" else state.lower_probe_wet

    @property
    def available(self) -> bool:
        return self._sensor.device_id in self._coordinator.leak_states

    async def async_added_to_hass(self) -> None:
        """Subscribe to leak-specific dispatcher signal."""
        self.async_on_remove(async_dispatcher_connect(self.hass, f"{DOMAIN}_leak_update", self._handle_leak_update))

    @callback
    def _handle_leak_update(self) -> None:
        """Handle leak-specific update signal."""
        self.async_write_ha_state()


class GoveeLeakOnlineSensor(BinarySensorEntity):
    """Binary sensor for the LoRa link between the leak sensor and its hub."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "leak_online"

    def __init__(self, coordinator: GoveeCoordinator, sensor: GoveeLeakSensor) -> None:
        self._coordinator = coordinator
        self._sensor = sensor
        self._attr_unique_id = f"{sensor.device_id}_online"

    @property
    def device_info(self) -> DeviceInfo:
        return leak_sensor_device_info(
            self._sensor,
            DOMAIN,
            hub_link_info(self.hass, (DOMAIN, self._sensor.hub_device_id), self._coordinator._config_entry.entry_id),
        )

    @property
    def is_on(self) -> bool | None:
        state = self._coordinator.leak_states.get(self._sensor.device_id)
        return state.online if state else None

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, f"{DOMAIN}_leak_update", self._handle_leak_update))

    @callback
    def _handle_leak_update(self) -> None:
        self.async_write_ha_state()


class GoveeLeakHubOnlineSensor(BinarySensorEntity):
    """Binary sensor for the leak sensor hub's cloud connectivity.

    One entity per hub. State is derived from the ``gateway_online`` field
    of any child leak sensor (all sensors on the same hub share the same
    cloud-connection state).
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_translation_key = "leak_hub_online"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: GoveeCoordinator, hub_device_id: str) -> None:
        self._coordinator = coordinator
        self._hub_device_id = hub_device_id
        self._attr_unique_id = f"{hub_device_id}_hub_online"

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(identifiers={(DOMAIN, self._hub_device_id)})

    @property
    def is_on(self) -> bool | None:
        for sensor in self._coordinator.leak_sensors.values():
            if sensor.hub_device_id != self._hub_device_id:
                continue
            state = self._coordinator.leak_states.get(sensor.device_id)
            if state is not None:
                return state.gateway_online
        return None

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, f"{DOMAIN}_leak_update", self._handle_leak_update))

    @callback
    def _handle_leak_update(self) -> None:
        self.async_write_ha_state()
