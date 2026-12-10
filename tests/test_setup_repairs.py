"""Repairs for setup problems that otherwise fail silently (#289, #325).

- ``lan_port_in_use``: another program holds UDP 4002 without sharing it, so
  LAN control is off.
- ``power_monitoring_needs_account``: H5086 power readings need the Govee
  account sign-in, which isn't configured.
"""

from __future__ import annotations

import errno
from typing import Any

import pytest

import custom_components.govee.coordinator as coord_mod
from custom_components.govee.const import CONF_EMAIL, CONF_LAN_TARGETS
from custom_components.govee.models import GoveeCapability, GoveeDevice
from custom_components.govee.models.device import CAPABILITY_ON_OFF, INSTANCE_POWER
from tests.test_cov_coordinator_setup import DEV, _add, _coordinator, _FakeLanClient, _light, _patch_lan

PLUG = "AA:BB:CC:DD:EE:FF:00:86"


def _plug(device_id: str = PLUG, name: str = "Salt Lamp") -> GoveeDevice:
    return GoveeDevice(
        device_id=device_id,
        sku="H5086",
        name=name,
        device_type="devices.types.socket",
        capabilities=(GoveeCapability(type=CAPABILITY_ON_OFF, instance=INSTANCE_POWER, parameters={}),),
    )


class _Issues:
    """Records the repair helpers the coordinator calls."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        for name in (
            "async_create_lan_port_in_use_issue",
            "async_delete_lan_port_in_use_issue",
            "async_create_power_monitoring_issue",
            "async_delete_power_monitoring_issue",
        ):
            monkeypatch.setattr(coord_mod, name, self._recorder(name))

    def _recorder(self, name: str) -> Any:
        def _record(hass: Any, entry: Any, *args: Any) -> None:
            self.calls.append((name, args))

        return _record

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]


class TestLanPortInUse:
    @pytest.mark.asyncio
    async def test_port_held_by_another_program_raises_the_repair(self, monkeypatch):
        issues = _Issues(monkeypatch)
        coord = _coordinator()
        _add(coord, _light(DEV))
        _patch_lan(monkeypatch, scan=OSError(errno.EADDRINUSE, "Address in use"), client=_FakeLanClient())

        await coord._async_setup_lan()

        assert issues.names() == ["async_create_lan_port_in_use_issue"]
        assert coord._lan_client is None

    @pytest.mark.asyncio
    async def test_other_bind_errors_do_not_raise_it(self, monkeypatch):
        issues = _Issues(monkeypatch)
        coord = _coordinator()
        _patch_lan(monkeypatch, scan=OSError(errno.EACCES, "Permission denied"), client=_FakeLanClient())

        await coord._async_setup_lan()

        assert issues.names() == []

    @pytest.mark.asyncio
    async def test_a_successful_bind_clears_it(self, monkeypatch):
        issues = _Issues(monkeypatch)
        coord = _coordinator()
        _add(coord, _light(DEV))
        scan = [{"device": DEV, "ip": "10.0.0.5", "sku": "H6072"}]
        _patch_lan(monkeypatch, scan=scan, client=_FakeLanClient())

        await coord._async_setup_lan()

        assert issues.names() == ["async_delete_lan_port_in_use_issue"]

    @pytest.mark.asyncio
    async def test_turning_lan_off_clears_it(self, monkeypatch):
        issues = _Issues(monkeypatch)
        coord = _coordinator(options={CONF_LAN_TARGETS: " OFF "})

        await coord._async_setup_lan()

        assert issues.names() == ["async_delete_lan_port_in_use_issue"]


class TestPowerMonitoringNeedsAccount:
    def test_plugs_without_an_account_raise_it_with_their_names(self, monkeypatch):
        issues = _Issues(monkeypatch)
        coord = _coordinator()
        _add(coord, _plug(PLUG, "Salt Lamp"))
        _add(coord, _plug("AA:BB:CC:DD:EE:FF:00:87", "Christmas Tree"))
        _add(coord, _light(DEV))

        coord._async_update_power_monitoring_issue()

        assert issues.calls == [("async_create_power_monitoring_issue", ("Christmas Tree, Salt Lamp",))]

    def test_a_configured_account_clears_it(self, monkeypatch):
        issues = _Issues(monkeypatch)
        coord = _coordinator(data={CONF_EMAIL: "user@example.invalid"})
        _add(coord, _plug())

        coord._async_update_power_monitoring_issue()

        assert issues.names() == ["async_delete_power_monitoring_issue"]

    def test_no_power_monitoring_plug_clears_it(self, monkeypatch):
        issues = _Issues(monkeypatch)
        coord = _coordinator()
        _add(coord, _light(DEV))

        coord._async_update_power_monitoring_issue()

        assert issues.names() == ["async_delete_power_monitoring_issue"]


class TestRepairHelpers:
    """The helpers write the expected registry entries."""

    def test_create_and_delete_use_per_entry_ids(self, monkeypatch):
        from custom_components.govee import repairs

        created: list[dict[str, Any]] = []
        deleted: list[str] = []
        monkeypatch.setattr(
            repairs.ir,
            "async_create_issue",
            lambda hass, domain, issue_id, **kw: created.append({"id": issue_id, **kw}),
        )
        monkeypatch.setattr(repairs.ir, "async_delete_issue", lambda hass, domain, issue_id: deleted.append(issue_id))
        entry = _coordinator()._config_entry

        repairs.async_create_lan_port_in_use_issue(None, entry)
        repairs.async_create_power_monitoring_issue(None, entry, "Salt Lamp")
        repairs.async_delete_lan_port_in_use_issue(None, entry)
        repairs.async_delete_power_monitoring_issue(None, entry)

        assert [c["id"] for c in created] == ["lan_port_in_use_cov_entry", "power_monitoring_needs_account_cov_entry"]
        assert created[0]["translation_placeholders"] == {"entry_title": "Govee"}
        assert created[1]["translation_placeholders"] == {"entry_title": "Govee", "devices": "Salt Lamp"}
        assert all(not c["is_fixable"] for c in created)
        assert deleted == ["lan_port_in_use_cov_entry", "power_monitoring_needs_account_cov_entry"]
