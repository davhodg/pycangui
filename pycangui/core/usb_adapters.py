# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""The adapters python-can drives through pyusb: candleLight and CANalyst-II.

pyusb looks for libusb only where the system keeps it, which on Windows and
macOS is usually nowhere, and then finds no adapter at all. libusb-package
carries a libusb of its own; loading it into pyusb once is enough, because
pyusb keeps the first backend it loads and hands it to every later caller --
gs_usb and canalystii included, which ask for the default themselves.

python-can's gs_usb backend also has two gaps, filled here:

- it cannot list its adapters, so the Port list would stay empty;
- on Windows its shutdown leaves the USB device claimed, so the next scan or
  connection in the same session fails until pycangui is restarted.

Everything is done on first use, not at start-up, and only for these
interfaces: nobody without such an adapter pays for loading libusb.
"""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)

#: The python-can interfaces that reach their adapter through pyusb.
INTERFACES = frozenset({"gs_usb", "canalystii"})

_libusb_loaded = False
_gs_usb_patched = False


def load_libusb() -> bool:
    """Give pyusb libusb-package's libusb, if pyusb has none yet; whether it has one."""
    global _libusb_loaded
    if _libusb_loaded:
        return True
    try:
        import usb.backend.libusb1 as libusb1
    except ImportError:
        return False
    try:
        import libusb_package
    except ImportError:  # not installed here, as on Windows ARM: the system's, if any
        _libusb_loaded = libusb1.get_backend() is not None
        return _libusb_loaded
    _libusb_loaded = (
        libusb1.get_backend(find_library=libusb_package.find_library) is not None
        or libusb1.get_backend() is not None
    )
    return _libusb_loaded


def release(device) -> None:
    """Let go of a pyusb device, so the next one to open it can."""
    try:
        import usb.util

        usb.util.dispose_resources(device)
    except Exception:  # already gone, unplugged: nothing left to release
        pass


def gs_usb_configs() -> list[dict]:
    """The gs_usb adapters attached, as python-can's detection would report them.

    The channel is the adapter's place in the scan, which is what the backend
    opens by. The serial number and product name are only for telling two
    adapters apart in the list.
    """
    if not load_libusb():
        return []
    try:
        from gs_usb.gs_usb import GsUsb

        devices = GsUsb.scan()
    except Exception:  # pyusb's own failures: no adapter to offer
        log.debug("gs_usb scan failed", exc_info=True)
        return []
    configs = []
    for index, device in enumerate(devices):
        config: dict = {"interface": "gs_usb", "channel": index}
        try:
            config["serial"] = device.serial_number
            config["device"] = device.gs_usb.product
        except Exception:  # in use elsewhere: it can still be offered, unnamed
            pass
        finally:
            release(device.gs_usb)
        configs.append(config)
    return configs


def _patch_gs_usb() -> None:
    """Teach python-can's gs_usb backend to list its adapters and let go of them."""
    global _gs_usb_patched
    if _gs_usb_patched:
        return
    _gs_usb_patched = True
    try:
        from can.interfaces.gs_usb import GsUsbBus
    except Exception:  # gs_usb or pyusb missing: the backend will say so itself
        return
    original = GsUsbBus.shutdown

    def shutdown(self) -> None:
        try:
            original(self)
        finally:
            if getattr(self, "gs_usb", None) is not None:
                release(self.gs_usb.gs_usb)

    GsUsbBus.shutdown = shutdown
    GsUsbBus._detect_available_configs = staticmethod(gs_usb_configs)


def prepare(interface: str) -> None:
    """Before python-can is asked to open or list this interface."""
    if interface not in INTERFACES:
        return
    load_libusb()
    if interface == "gs_usb":
        _patch_gs_usb()
