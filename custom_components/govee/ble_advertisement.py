"""BLE advertisement subscription + correlation handler.

Extracted from coordinator.py for cohesion (audit H1). Holds the BLE
subscription bookkeeping and the correlation logic that maps an
incoming advertisement to a known cloud device, then enrolls the device
for BLE command dispatch when the SKU is on the verified allowlist.

The handler holds a reference to the coordinator and operates on its
mutable state (``_devices``, ``_ble_devices``, ``_states``, transport
tracker). This is code organization, not coupling reduction —
extracting LOC from the 1697-line monolith without redesigning the
data flow.
"""

from __future__ import annotations

import dataclasses
import logging
from functools import partial
from typing import TYPE_CHECKING, Any

try:
    from homeassistant.components import bluetooth
    from homeassistant.components import bluetooth as bt_component
    from homeassistant.components.bluetooth import (
        BluetoothCallbackMatcher,
        BluetoothScanningMode,
    )
    from .api.ble import BLE_COMMAND_SUPPORTED_MODELS, GoveeBLEDevice, SEGMENTED_MODELS

    HAS_BLUETOOTH = True
except ImportError:  # pragma: no cover — HA installs without Bluetooth
    HAS_BLUETOOTH = False

from homeassistant.core import HomeAssistant, callback

from .const import BLE_ADDRESS_PLUS_ONE_SKUS, BLE_COLOR_VIDEO_ONLY_SKUS, GOVEE_BLE_MANUFACTURER_IDS

if TYPE_CHECKING:
    from .coordinator import GoveeCoordinator

_LOGGER = logging.getLogger(__name__)

# BLE advertising name prefixes used by Govee devices.
_BLE_NAME_PREFIXES = ("Govee_*", "ihoment_*", "GBK_*")


def parse_ble_only_devices(raw: str) -> list[str]:
    """Parse the Bluetooth-only devices option into normalised device IDs.

    The options form rejects a malformed entry instead of silently ignoring it.

    Args:
        raw: Comma-separated Govee device IDs (8 octets) or BLE MACs (6 octets).

    Returns:
        Upper-case IDs in entry order, without blanks or duplicates.

    Raises:
        ValueError: If an entry is not a 6- or 8-octet colon-separated hex ID.
    """
    ids: list[str] = []
    for entry in raw.split(","):
        value = entry.strip().upper()
        if not value:
            continue
        parts = value.split(":")
        if len(parts) not in (6, 8) or any(len(p) != 2 or any(c not in "0123456789ABCDEF" for c in p) for p in parts):
            raise ValueError(f"Not a BLE MAC or Govee device ID: {entry.strip()}")
        if value not in ids:
            ids.append(value)
    return ids


def ble_address_present(hass: HomeAssistant, address: str) -> bool:
    """Return True if Home Assistant's Bluetooth manager still hears an address.

    Home Assistant only dispatches advertisement callbacks when the data
    changes, so a device with a constant advertisement (H6604) stops producing
    callbacks while it is still in range.

    Args:
        hass: Home Assistant instance.
        address: BLE MAC address.

    Returns:
        True if a connectable scanner currently sees the address.
    """
    if not HAS_BLUETOOTH:
        return False
    try:
        return bool(bt_component.async_address_present(hass, address, connectable=True))
    except Exception:  # pragma: no cover - defensive: Bluetooth not set up
        return False


def sku_from_ble_name(name: str | None) -> str | None:
    """Extract SKU from a BLE advertising name like ``Govee_H6072_754B``.

    Govee BLE lights advertise with names following the pattern
    ``<Prefix>_<SKU>_<Suffix>`` where the SKU starts with ``H`` followed
    by 3+ alphanumeric characters. Returns ``None`` if no SKU can be
    parsed.
    """
    if not name:
        return None
    for part in name.split("_"):
        if part.startswith("H") and len(part) >= 4 and part[1:].isalnum():
            return part
    return None


def ble_address_from_device_id(device_id: str, sku: str) -> str | None:
    """Derive the BLE MAC from a cloud device ID.

    Cloud IDs carry the BLE MAC with two extra leading octets, e.g.
    ``11:66:C0:EB:32:C1:19:FC`` for MAC ``C0:EB:32:C1:19:FC``. SKUs in
    ``BLE_ADDRESS_PLUS_ONE_SKUS`` advertise from the address after that one.
    """
    parts = device_id.split(":")
    if len(parts) < 6:
        return None
    if sku in BLE_ADDRESS_PLUS_ONE_SKUS:
        address = int("".join(parts[-6:]), 16) + 1
        return address.to_bytes(6, "big").hex(":").upper()
    return ":".join(parts[-6:]).upper()


class BleAdvertisementHandler:
    """Subscribe to and correlate Govee BLE advertisements.

    Lifecycle:
        handler = BleAdvertisementHandler(coordinator)
        for unsub in handler.setup_subscriptions():
            entry.async_on_unload(unsub)
    """

    def __init__(self, coordinator: GoveeCoordinator) -> None:
        self._coord = coordinator
        # Devices whose same-SKU advert from another address was already logged.
        self._mac_mismatch_logged: set[str] = set()

    def _supports_commands(self, sku: str) -> bool:
        """Keep unverified H6104 commands behind an explicit options opt-in.

        Advertising alone cannot prove that a light accepts our GATT frames.
        Do not add H6104 to the hardware-verified model allowlist until tested.
        """
        if sku in BLE_COMMAND_SUPPORTED_MODELS or sku in BLE_COLOR_VIDEO_ONLY_SKUS:
            return True
        return sku == "H6104" and self._coord.h6104_ble_enabled

    def setup_subscriptions(self) -> list[Any]:
        """Register name-prefix and manufacturer-ID callbacks.

        No-op when HAS_BLUETOOTH is False. Returns the list of
        unsubscribe callables.
        """
        if not HAS_BLUETOOTH:
            return []

        unsubs: list[Any] = []

        @callback
        def _on_ble_advertisement(service_info: Any, change: Any) -> None:
            self.handle_advertisement(service_info)

        for prefix in _BLE_NAME_PREFIXES:
            unsubs.append(
                bluetooth.async_register_callback(
                    self._coord.hass,
                    _on_ble_advertisement,
                    BluetoothCallbackMatcher(local_name=prefix, connectable=True),
                    BluetoothScanningMode.ACTIVE,
                )
            )

        # Some Govee SKUs (H6053 / H6076 / H6126, issue #58) don't deliver
        # reliably via name-prefix matchers in all HA Bluetooth setups.
        # Manufacturer-ID callback is a complementary path.
        for mfg_id in GOVEE_BLE_MANUFACTURER_IDS:
            unsubs.append(
                bluetooth.async_register_callback(
                    self._coord.hass,
                    _on_ble_advertisement,
                    BluetoothCallbackMatcher(manufacturer_id=mfg_id, connectable=True),
                    BluetoothScanningMode.ACTIVE,
                )
            )

        _LOGGER.debug(
            "BLE advertisement subscription active for names=%s manufacturer_ids=%s",
            _BLE_NAME_PREFIXES,
            GOVEE_BLE_MANUFACTURER_IDS,
        )
        return unsubs

    @callback
    def enroll_from_cache(self) -> None:
        """Enrol eligible devices from Home Assistant's advertisement cache.

        The advertisement callbacks only deliver while a connectable scanner
        is running. Bluetooth proxies are themselves integrations, and they
        usually register their scanners after this one has set up, so at setup
        time the scanner count is zero and every advertisement is refused. The
        device then stays cloud-only until somebody reloads the entry by hand.

        Reading the cache on each refresh closes that gap without depending on
        a fresh advertisement arriving at the right moment.
        """
        if not HAS_BLUETOOTH:
            return

        coord = self._coord
        for device_id, device in list(coord._devices.items()):
            if device_id in coord._ble_devices or device.is_group:
                continue
            if not self._supports_commands(device.sku):
                continue
            address = ble_address_from_device_id(device_id, device.sku)
            if address is None:
                continue
            try:
                info = bt_component.async_last_service_info(coord.hass, address, connectable=True)
            except Exception as err:  # noqa: BLE001 — runs inside the poll
                # Never let a Bluetooth hiccup fail the whole state refresh.
                _LOGGER.debug("BLE cache lookup failed for %s: %s", address, err)
                continue
            if info is not None:
                _LOGGER.debug(
                    "Enrolling %s (%s) from the BLE advertisement cache",
                    device_id,
                    address,
                )
                self.handle_advertisement(info)

    @callback
    def handle_advertisement(self, service_info: Any) -> None:
        """Correlate one BLE advertisement with a known cloud device.

        Matching strategy (see
        ``docs/_research/2026-04-09_multi-transport-single-entity.md``):
          1. Extract SKU from the advertising name.
          2. Find cloud devices with that SKU (ignoring group devices).
          3. If exactly one match → correlate, but only when the advert's
             address equals the one derived from the cloud ID (see
             ``ble_address_from_device_id``). A neighbour's light of the same
             model must never be enrolled in place of the owner's. The bare
             SKU match is kept only for IDs that carry no MAC.
          4. If multiple same-SKU → MAC tiebreaker on the same derived MAC.
          5. If no match or ambiguous → skip.

        An enrolled device is never re-pointed at a different address by a
        later advert.
        """
        coord = self._coord

        ble_sku = sku_from_ble_name(service_info.name)
        if not ble_sku:
            return

        candidates = [(did, dev) for did, dev in coord._devices.items() if dev.sku == ble_sku and not dev.is_group]
        ble_mac = service_info.address.upper()

        matched_id: str | None = None
        if len(candidates) == 1:
            only_id = candidates[0][0]
            expected_mac = ble_address_from_device_id(only_id, ble_sku)
            if expected_mac is None or expected_mac == ble_mac:
                matched_id = only_id
            elif only_id not in self._mac_mismatch_logged:
                self._mac_mismatch_logged.add(only_id)
                _LOGGER.debug(
                    "Ignoring %s BLE advert from %s: this account's device expects %s",
                    ble_sku,
                    ble_mac,
                    expected_mac,
                )
        elif len(candidates) > 1:
            for did, _dev in candidates:
                if ble_address_from_device_id(did, ble_sku) == ble_mac:
                    matched_id = did
                    break

        if matched_id is None:
            return

        if coord._devices[matched_id].supports_ble_local is True:
            # Read and controlled by dehumidifier_ble.py, not enrolled as a light.
            return

        # BLE advertisement visibility != BLE command capability (issue #59).
        # Only enroll verified SKUs or an explicitly opted-in H6104.
        if not self._supports_commands(ble_sku):
            if ble_sku not in coord._ble_ignored_skus_logged:
                coord._ble_ignored_skus_logged.add(ble_sku)
                _LOGGER.info(
                    "%s (SKU=%s) is advertising BLE but is not on the BLE "
                    "command allowlist. Staying cloud-only. If BLE commands "
                    "are known to work for this SKU, please open a GitHub "
                    "issue referencing #59 so it can be added.",
                    coord._devices[matched_id].name,
                    ble_sku,
                )
            return

        # Only wake entities when something actually changed: advertisements
        # arrive unthrottled (often every second per device), so notifying on
        # each one would make every entity of every device write state per
        # frame, and rescheduling the poll from here would starve it entirely.
        changed = False

        # Don't enroll BLE without a connectable adapter (issue #59 follow-up).
        if matched_id not in coord._ble_devices:
            try:
                if bt_component.async_scanner_count(coord.hass, connectable=True) == 0:
                    if ble_sku not in coord._ble_ignored_skus_logged:
                        coord._ble_ignored_skus_logged.add(ble_sku)
                        _LOGGER.info(
                            "%s (SKU=%s) advertising BLE but no connectable "
                            "adapter is available — staying cloud-only. Reload "
                            "the integration after attaching a Bluetooth adapter.",
                            coord._devices[matched_id].name,
                            ble_sku,
                        )
                    return
            except Exception as err:  # pragma: no cover — defensive
                _LOGGER.debug("BLE adapter probe failed: %s", err)

            coord._ble_devices[matched_id] = GoveeBLEDevice(
                service_info.device,
                segmented=ble_sku in SEGMENTED_MODELS,
                legacy_uart=ble_sku == "H6104",
                sku=ble_sku,
            )
            changed = True
            if ble_sku == "H6604":
                coord._ble_devices[matched_id].register_hdmi_signal_callback(
                    partial(coord._apply_h6604_hdmi_signal, matched_id)
                )
            if ble_sku == "H6104":
                coord._ble_devices[matched_id].register_report_callback(
                    partial(coord._apply_h6104_ble_report, matched_id)
                )
                _LOGGER.debug(
                    "H6104 BLE control and experimental status readback enabled for %s",
                    coord._devices[matched_id].name,
                )
            _LOGGER.info(
                "BLE transport available for %s (SKU=%s)",
                coord._devices[matched_id].name,
                ble_sku,
            )
        else:
            if coord._ble_devices[matched_id].address.upper() != ble_mac:
                # Another radio of the same model; keep the enrolled one.
                return
            coord._ble_devices[matched_id].set_ble_device_and_advertisement_data(
                service_info.device,
                service_info.advertisement,
            )

        # Stamp last-seen for the BLE connectivity sensor and notify entities.
        coord._record_transport_success(matched_id, "ble")

        # BLE advertisement is direct proof of life — flip ``online`` back True
        # if a stale ``online: false`` from the cloud is masking a recovered
        # device (issue #68). Use dataclasses.replace so listeners detect the
        # change (audit H2).
        existing_state = coord._states.get(matched_id)
        if existing_state is not None and not existing_state.online:
            _LOGGER.debug(
                "BLE advertisement restored online status for %s (was offline per cloud)",
                coord._devices[matched_id].name,
            )
            coord._states[matched_id] = dataclasses.replace(existing_state, online=True)
            changed = True

        if not changed:
            return

        # Notify listeners without touching the poll schedule
        # (``async_set_updated_data`` would re-arm the refresh timer).
        # Guard for tests that instantiate the coordinator via object.__new__().
        try:
            if coord.data is not None:
                coord.async_update_listeners()
        except AttributeError:
            pass
