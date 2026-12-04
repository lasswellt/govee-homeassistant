"""Owner-watched H6604 BLE test; requires explicit --execute (flashes twice).

No Home Assistant required. Install bleak, bleak-retry-connector and cryptography
in a local venv. Imports this checkout's real BLE modules, not the reference
library. --dry-run imports those modules and prints the video frame without
scanning, connecting or writing. Never run --execute unattended.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import sys
import time
from collections.abc import Awaitable
from pathlib import Path
from types import ModuleType
from typing import TypeVar

from bleak import BleakClient, BleakScanner

NAME_PREFIX = "Govee_H6604_"
_T = TypeVar("_T")


def load_modules() -> tuple[ModuleType, ModuleType]:
    """Load API modules under a private namespace, bypassing HA entrypoints.

    Only package parents are supplied here: const.py, models/state.py and every
    ble*.py dependency execute unmodified from this checkout. This keeps the
    hardware test usable with only the BLE dependencies installed.
    """
    root = Path(__file__).resolve().parents[1] / "custom_components/govee"
    for suffix, path in (("", root), (".api", root / "api"), (".models", root / "models")):
        name = "_govee_hw" + suffix
        package = ModuleType(name)
        package.__path__ = [str(path)]
        sys.modules[name] = package
    return importlib.import_module("_govee_hw.api.ble"), importlib.import_module("_govee_hw.api.ble_crypto_v1")


async def timed(label: str, operation: Awaitable[_T]) -> _T:
    """Print elapsed monotonic time for success or failure without frame/key data."""
    start = time.monotonic()
    try:
        result = await operation
    except BaseException:
        print(f"{label}: FAILED after {time.monotonic() - start:.3f} s", flush=True)
        raise
    print(f"{label}: {time.monotonic() - start:.3f} s", flush=True)
    return result


def matches(name: str | None, wanted: str | None) -> bool:
    """Match the exact local name when given, else any H6604 advertisement."""
    if not name:
        return False
    return name == wanted if wanted else name.startswith(NAME_PREFIX)


async def run_test(name: str | None = None) -> None:
    """Scan by local name, negotiate once, run the watched steps and disconnect.

    Args:
        name: Exact local name (e.g. ``Govee_H6604_1A2B``); first H6604 found if None.
    """
    ble, crypto = load_modules()
    found = await timed(
        "scan",
        BleakScanner.find_device_by_filter(
            lambda device, adv: matches(adv.local_name or device.name, name), timeout=30.0
        ),
    )
    if found is None:
        raise RuntimeError(f"{name or NAME_PREFIX + '*'} not found within 30 s")
    wrapper = ble.GoveeBLEDevice(found, sku="H6604")
    client = BleakClient(found, timeout=60.0)
    try:
        await timed("connect", client.connect())
        # Inject the directly connected client; all commands below still run
        # the production wrapper's encoding, lock, ack and idle-timer logic.
        wrapper._client = client
        wrapper._session = await timed(
            "v1 handshake",
            crypto.async_establish_v1_session(client, ble.WRITE_CHARACTERISTIC_UUID, ble.READ_CHARACTERISTIC_UUID),
        )
        for label, rgb in (("red ack", (255, 0, 0)), ("green ack", (0, 255, 0))):
            await timed(label, wrapper.set_rgb(*rgb))
            await asyncio.sleep(3.0)
        print("Flash burst: 2 on/off cycles; target 0.6 s between sends (acks may extend it)", flush=True)
        for cycle in range(1, 3):
            for label, action in (("on", wrapper.turn_on), ("off", wrapper.turn_off)):
                start = time.monotonic()
                await timed(f"flash {cycle} {label} ack", action())
                await asyncio.sleep(max(0.0, 0.6 - (time.monotonic() - start)))
        # The burst finishes off. Turn back on before asking the owner to
        # confirm that video mode follows the live HDMI picture.
        await timed("power on after burst ack", wrapper.turn_on())
        await timed("video mode ack", wrapper.set_video_mode())
        print("Verify visually: lights follow the TV picture, not solid green", flush=True)
        await asyncio.sleep(3.0)
    finally:
        try:
            await wrapper.stop()
        finally:
            # Also covers connect/handshake failure before wrapper owns a link.
            await client.disconnect()
        print("Disconnected", flush=True)


def main() -> None:
    """Require an explicit physical-test flag; dry-run is radio-free."""
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--execute", action="store_true", help="Operate the box (owner watching; flashes twice)")
    modes.add_argument("--dry-run", action="store_true", help="Import and print the frame; no Bluetooth I/O")
    parser.add_argument("--name", help="Exact local name, e.g. Govee_H6604_1A2B (default: first H6604 found)")
    args = parser.parse_args()
    if args.dry_run:
        ble, _ = load_modules()
        print("H6604 video frame:", ble.build_dreamview_packet("H6604").hex())
        print("Home Assistant imported:", any(name.startswith("homeassistant") for name in sys.modules))
        return
    try:
        asyncio.run(run_test(args.name))
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except Exception as err:
        # Do not print arbitrary library exceptions that might include frames.
        print(f"Hardware test failed: {type(err).__name__}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
