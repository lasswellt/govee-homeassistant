"""Offline acceptance for the standalone hardware test; never open a radio."""

import importlib.util
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch


async def test_script_sequence_and_disconnect() -> None:
    """The owner-operated script uses one session and cleans up after the burst."""
    path = Path(__file__).parents[1] / "scripts/h6604_ble_hw_test.py"
    assert path.exists()
    spec = importlib.util.spec_from_file_location("h6604_hw_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    ble = MagicMock()
    wrapper = ble.GoveeBLEDevice.return_value
    for name in ("set_rgb", "turn_on", "turn_off", "set_video_mode", "stop"):
        setattr(wrapper, name, AsyncMock())
    crypto = MagicMock()
    crypto.async_establish_v1_session = AsyncMock()
    client = MagicMock()
    client.connect = AsyncMock()
    client.disconnect = AsyncMock()
    client.is_connected = True
    with (
        patch.object(module, "load_modules", return_value=(ble, crypto)),
        patch.object(module.BleakScanner, "find_device_by_filter", AsyncMock(return_value=MagicMock())),
        patch.object(module, "BleakClient", return_value=client),
        patch.object(module.asyncio, "sleep", AsyncMock()),
    ):
        await module.run_test()
    assert wrapper.set_rgb.await_count == 2
    assert wrapper.turn_on.await_count == 3
    assert wrapper.turn_off.await_count == 2
    wrapper.set_video_mode.assert_awaited_once()
    wrapper.stop.assert_awaited_once()
    client.disconnect.assert_awaited_once()


def test_script_dry_run_without_homeassistant() -> None:
    """Loading the real fork's API modules must not import Home Assistant."""
    path = Path(__file__).parents[1] / "scripts/h6604_ble_hw_test.py"
    assert path.exists()
    result = subprocess.run([sys.executable, str(path), "--dry-run"], capture_output=True, text=True, check=True)
    assert "3305000164000000000000000000000000000053" in result.stdout
    assert "Home Assistant imported: False" in result.stdout


def test_script_name_matching() -> None:
    """An exact name wins; otherwise any H6604 advertisement matches."""
    path = Path(__file__).parents[1] / "scripts/h6604_ble_hw_test.py"
    spec = importlib.util.spec_from_file_location("h6604_hw_test_names", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.matches("Govee_H6604_1A2B", None)
    assert not module.matches("Govee_H6199_1A2B", None)
    assert not module.matches(None, None)
    assert module.matches("Govee_H6604_1A2B", "Govee_H6604_1A2B")
    assert not module.matches("Govee_H6604_9999", "Govee_H6604_1A2B")
