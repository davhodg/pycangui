# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Which system and processor compiled code is built for, and a plugin's lib/
refused when it has compiled code this Python cannot load."""

from __future__ import annotations

import importlib.util
import shutil
import struct
import sys

import pytest

from pycangui.core import binaries, plugin_needs
from pycangui.core.binaries import ARM64, LINUX, MACOS, WINDOWS, X64, X86
from pycangui.core.plugins import Plugins

PE = {X86: 0x014C, X64: 0x8664, ARM64: 0xAA64}
ELF = {X86: 3, X64: 62, ARM64: 183}
MACHO = {X86: 7, X64: 0x01000007, ARM64: 0x0100000C}


def pe(arch: str) -> bytes:
    head = bytearray(0x200)
    head[:2] = b"MZ"
    struct.pack_into("<I", head, 0x3C, 0x80)
    head[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<H", head, 0x84, PE[arch])
    return bytes(head)


def elf(arch: str) -> bytes:
    head = bytearray(64)
    head[:7] = b"\x7fELF\x02\x01\x01"
    struct.pack_into("<H", head, 18, ELF[arch])
    return bytes(head)


def macho(*arches: str) -> bytes:
    if len(arches) == 1:
        return struct.pack("<II", 0xFEEDFACF, MACHO[arches[0]]) + bytes(56)
    fat = struct.pack(">II", 0xCAFEBABE, len(arches))
    for arch in arches:
        fat += struct.pack(">IIIII", MACHO[arch], 0, 0, 0, 0)
    return fat + bytes(64)


BUILDERS = {WINDOWS: pe, LINUX: elf, MACOS: macho}


def another(arch: str) -> str:
    return ARM64 if arch != ARM64 else X64


@pytest.mark.parametrize("arch", [X86, X64, ARM64])
@pytest.mark.parametrize("system", [WINDOWS, LINUX, MACOS])
def test_the_header_says_the_system_and_processor(tmp_path, system, arch):
    path = tmp_path / "built"
    path.write_bytes(BUILDERS[system](arch))
    assert binaries.read(path) == (system, frozenset({arch}))


def test_a_universal_binary_holds_each_of_its_processors(tmp_path):
    path = tmp_path / "universal"
    path.write_bytes(macho(X64, ARM64))
    assert binaries.read(path) == (MACOS, frozenset({X64, ARM64}))


def test_what_is_not_a_binary_is_nothing(tmp_path):
    text = tmp_path / "text"
    text.write_text("not a program", encoding="utf-8")
    java = tmp_path / "Thing.class"
    java.write_bytes(struct.pack(">II", 0xCAFEBABE, 0x00000034) + bytes(16))
    for path in (text, java, tmp_path / "absent", tmp_path):
        assert binaries.read(path) == ("", frozenset())
        assert binaries.unfit(path) == ""


def test_this_python_is_built_for_this_computer():
    system, arches = binaries.read(sys.executable)
    assert system == binaries.host_system()
    assert binaries.host() in arches


def test_a_library_must_be_built_for_this_pythons_processor(tmp_path):
    build = BUILDERS[binaries.host_system()]
    ours, theirs = tmp_path / "ours", tmp_path / "theirs"
    ours.write_bytes(build(binaries.host()))
    theirs.write_bytes(build(another(binaries.host())))
    assert binaries.unfit(ours) == ""
    assert binaries.unfit(theirs)


def test_one_for_another_system_does_not_fit_whatever_its_processor(tmp_path):
    other = next(s for s in BUILDERS if s != binaries.host_system())
    path = tmp_path / "elsewhere"
    path.write_bytes(BUILDERS[other](binaries.host()))
    assert binaries.unfit(path)
    assert binaries.unfit(path, program=True)


def test_a_program_this_computer_emulates_will_do_and_a_library_will_not(tmp_path, monkeypatch):
    """x64 on Windows on ARM: it runs as a program, but no ARM64 process loads it."""
    monkeypatch.setattr(binaries, "host", lambda: ARM64)
    monkeypatch.setattr(binaries, "native", lambda: ARM64)
    monkeypatch.setattr(binaries, "emulated", lambda: frozenset({X64}))
    path = tmp_path / "x64"
    path.write_bytes(BUILDERS[binaries.host_system()](X64))
    assert binaries.unfit(path, program=True) == ""
    assert binaries.unfit(path)
    path.write_bytes(BUILDERS[binaries.host_system()](ARM64))
    assert binaries.unfit(path) == ""


def test_only_an_arm_computer_emulates_anything(monkeypatch):
    monkeypatch.setattr(binaries, "native", lambda: X64)
    assert binaries.emulated() == frozenset()


def test_this_computers_own_processor_is_known():
    assert binaries.native() in (X86, X64, ARM64)


def test_an_emulated_python_still_runs_a_program_for_the_computers_own(tmp_path, monkeypatch):
    """x64 pycangui on Windows on ARM: an ARM64 helper runs, and no ARM64 library loads."""
    monkeypatch.setattr(binaries, "host", lambda: X64)
    monkeypatch.setattr(binaries, "native", lambda: ARM64)
    path = tmp_path / "arm64"
    path.write_bytes(BUILDERS[binaries.host_system()](ARM64))
    assert binaries.unfit(path, program=True) == ""
    assert binaries.unfit(path)


# --- a plugin's lib/ ----------------------------------------------------------------------------
def a_real_extension():
    """An extension module this Python loads, from its own standard library."""
    for name in ("_ctypes", "_socket", "select", "_hashlib"):
        spec = importlib.util.find_spec(name)
        origin = getattr(spec, "origin", None) or ""
        if origin.endswith((".pyd", ".so")):
            return origin
    pytest.skip("this Python's standard library has no extension module as a file")


def test_an_extension_this_python_loads_is_accepted(tmp_path):
    lib = tmp_path / "lib" / "pkg"
    lib.mkdir(parents=True)
    origin = a_real_extension()
    shutil.copy(origin, lib)
    assert plugin_needs.unloadable(tmp_path / "lib") == ""


def test_an_extension_for_another_python_version_is_refused(tmp_path):
    lib = tmp_path / "lib" / "pkg"
    lib.mkdir(parents=True)
    origin = a_real_extension()
    shutil.copy(origin, lib / f"_x.cpython-30-nothing{origin[origin.rindex('.') :]}")
    assert plugin_needs.unloadable(tmp_path / "lib")


@pytest.mark.parametrize("name", ["_x.pyd", "_x.so", "helper.dll", "libthing.so.1"])
def test_compiled_code_for_another_processor_is_refused(tmp_path, name):
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / name).write_bytes(BUILDERS[binaries.host_system()](another(binaries.host())))
    (lib / "fine.py").write_text("", encoding="utf-8")
    assert plugin_needs.unloadable(lib)


class FakeApp:
    def remove_all(self) -> None:
        pass


def test_a_plugin_whose_lib_cannot_be_loaded_is_not_run(tmp_path):
    where = tmp_path / "carrier"
    (where / "lib" / "pkg").mkdir(parents=True)
    (where / "plugin.py").write_text(
        'NAME = "Carrier"\nAPI_VERSION = 3\n\n\ndef register(app):\n    pass\n',
        encoding="utf-8",
    )
    wrong = BUILDERS[binaries.host_system()](another(binaries.host()))
    (where / "lib" / "pkg" / "_speed.pyd").write_bytes(wrong)
    loaded = Plugins(folder=tmp_path, make_app=lambda _name: FakeApp(), warn=lambda _s: None)
    try:
        loaded.load_all()
        record = loaded.loaded["carrier"]
        assert not record.ok
        assert not any(path.endswith("lib") and "carrier" in path for path in sys.path)
    finally:
        loaded.unload_all()
