# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""The USB adapters python-can drives through pyusb: candleLight, CANalyst-II."""

from __future__ import annotations

import sys

import pytest

from pycangui.core import detect, usb_adapters

try:
    from can.interfaces.gs_usb import GsUsbBus
    from gs_usb.gs_usb import GsUsb
except ImportError:  # not installed on Linux, whose kernel drives these adapters
    GsUsbBus = GsUsb = None

needs_gs_usb = pytest.mark.skipif(GsUsb is None, reason="gs_usb is not installed on Linux")


class FakeUsb:
    """The pyusb device under a GsUsb."""

    def __init__(self, product="USB2CAN v1", fails=False):
        self._product, self.fails = product, fails

    @property
    def product(self):
        if self.fails:
            raise ValueError("The device has no langid")
        return self._product


class FakeGsUsb:
    def __init__(self, serial, fails=False):
        self._serial, self.gs_usb = serial, FakeUsb(fails=fails)

    @property
    def serial_number(self):
        if self.gs_usb.fails:
            raise ValueError("The device has no langid")
        return self._serial


@pytest.fixture
def released(monkeypatch):
    """The pyusb devices let go of, in order, with libusb taken as loaded."""
    let_go = []
    monkeypatch.setattr(usb_adapters, "release", let_go.append)
    monkeypatch.setattr(usb_adapters, "load_libusb", lambda: True)
    return let_go


@pytest.fixture
def patched(monkeypatch):
    """A fresh patch of GsUsbBus, undone afterwards."""
    monkeypatch.setattr(usb_adapters, "_gs_usb_patched", False)
    monkeypatch.setattr(GsUsbBus, "shutdown", GsUsbBus.__dict__["shutdown"])
    # Inherited until patched, so put back as it was rather than by monkeypatch,
    # which would leave the inherited function on the class unwrapped.
    own = GsUsbBus.__dict__.get("_detect_available_configs")
    yield
    if own is None:
        if "_detect_available_configs" in GsUsbBus.__dict__:
            del GsUsbBus._detect_available_configs
    else:
        GsUsbBus._detect_available_configs = own


@needs_gs_usb
def test_each_adapter_is_listed_by_its_place_with_what_tells_it_apart(monkeypatch, released):
    devices = [FakeGsUsb("AAA"), FakeGsUsb("BBB")]
    monkeypatch.setattr(GsUsb, "scan", classmethod(lambda cls: devices))
    configs = usb_adapters.gs_usb_configs()
    assert [c["channel"] for c in configs] == [0, 1], "the backend opens by place in the scan"
    assert [c["serial"] for c in configs] == ["AAA", "BBB"]
    assert all(c["interface"] == "gs_usb" and c["device"] == "USB2CAN v1" for c in configs)


@needs_gs_usb
def test_every_adapter_scanned_is_let_go_of(monkeypatch, released):
    """Otherwise, on Windows, the next scan or connection cannot open it."""
    devices = [FakeGsUsb("AAA"), FakeGsUsb("BBB", fails=True)]
    monkeypatch.setattr(GsUsb, "scan", classmethod(lambda cls: devices))
    usb_adapters.gs_usb_configs()
    assert released == [d.gs_usb for d in devices]


@needs_gs_usb
def test_an_adapter_that_cannot_be_read_is_still_offered(monkeypatch, released):
    """One in use elsewhere answers no string requests, but is still there."""
    monkeypatch.setattr(GsUsb, "scan", classmethod(lambda cls: [FakeGsUsb("X", fails=True)]))
    assert usb_adapters.gs_usb_configs() == [{"interface": "gs_usb", "channel": 0}]


@needs_gs_usb
def test_a_failed_scan_offers_nothing(monkeypatch, released):
    def scan(cls):
        raise OSError("no backend")

    monkeypatch.setattr(GsUsb, "scan", classmethod(scan))
    assert usb_adapters.gs_usb_configs() == []


@needs_gs_usb
def test_no_libusb_offers_nothing(monkeypatch):
    monkeypatch.setattr(usb_adapters, "load_libusb", lambda: False)
    monkeypatch.setattr(GsUsb, "scan", classmethod(lambda cls: pytest.fail("scanned")))
    assert usb_adapters.gs_usb_configs() == []


@needs_gs_usb
def test_the_port_list_shows_the_adapters_attached(monkeypatch, released, patched):
    monkeypatch.setattr(GsUsb, "scan", classmethod(lambda cls: [FakeGsUsb("AAA")]))
    channels = detect.channels_for("gs_usb")
    assert [c.config for c in channels] == [{"channel": 0, "serial": "AAA", "device": "USB2CAN v1"}]


@needs_gs_usb
def test_closing_a_gs_usb_bus_lets_go_of_the_adapter(monkeypatch, released, patched):
    closed = []
    monkeypatch.setattr(GsUsbBus, "shutdown", lambda self: closed.append(self))
    usb_adapters._patch_gs_usb()
    bus = object.__new__(GsUsbBus)
    bus.gs_usb = FakeGsUsb("AAA")
    GsUsbBus.shutdown(bus)
    assert closed == [bus], "python-can's own shutdown still runs"
    assert released == [bus.gs_usb.gs_usb]


@needs_gs_usb
def test_it_lets_go_even_when_the_shutdown_fails(monkeypatch, released, patched):
    def shutdown(self):
        raise OSError("unplugged")

    monkeypatch.setattr(GsUsbBus, "shutdown", shutdown)
    usb_adapters._patch_gs_usb()
    bus = object.__new__(GsUsbBus)
    bus.gs_usb = FakeGsUsb("AAA")
    with pytest.raises(OSError):
        GsUsbBus.shutdown(bus)
    assert released == [bus.gs_usb.gs_usb]


def test_other_interfaces_are_left_alone(monkeypatch):
    monkeypatch.setattr(usb_adapters, "load_libusb", lambda: pytest.fail("loaded libusb"))
    usb_adapters.prepare("pcan")
    usb_adapters.prepare("virtual")


def test_libusb_package_is_handed_to_pyusb(monkeypatch):
    import usb.backend.libusb1 as libusb1

    libusb_package = pytest.importorskip("libusb_package")
    asked = []
    monkeypatch.setattr(
        libusb1, "get_backend", lambda find_library=None: asked.append(find_library) or object()
    )
    monkeypatch.setattr(usb_adapters, "_libusb_loaded", False)
    assert usb_adapters.load_libusb()
    assert asked == [libusb_package.find_library]


def test_without_libusb_package_the_system_libusb_is_used(monkeypatch):
    import usb.backend.libusb1 as libusb1

    asked = []
    monkeypatch.setitem(sys.modules, "libusb_package", None)  # import fails
    monkeypatch.setattr(
        libusb1, "get_backend", lambda find_library=None: asked.append(find_library)
    )
    monkeypatch.setattr(usb_adapters, "_libusb_loaded", False)
    assert not usb_adapters.load_libusb(), "no libusb anywhere"
    assert asked == [None]
