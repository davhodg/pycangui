# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""Which system and processor a compiled file is built for, read from its header.

A plugin can bring compiled code: a Python extension module in its ``lib/``,
or a helper program it runs. Either can be built for the wrong machine --
most often an x86-64 build on an ARM computer -- and what then goes wrong
says nothing useful: an ``ImportError`` naming a DLL that is right there, or
"not a valid Win32 application". Reading the header first lets pycangui say
what the file is built for and what this computer would need instead.

Three formats, one per system: PE on Windows, ELF on Linux and Mach-O on
macOS, where one file may hold several processors (a universal binary).
"""

from __future__ import annotations

import platform
import struct
import sys
from pathlib import Path

from pycangui.core.seedkey import ARM64, X64, X86, arch_of_platform, host_arch

#: 32-bit ARM, which pycangui does not run on but a file can be built for.
ARM = "ARM"
#: The formats, by the system they run on.
WINDOWS, LINUX, MACOS = "Windows", "Linux", "macOS"
_PE = {0x014C: X86, 0x8664: X64, 0xAA64: ARM64, 0x01C4: ARM}
_ELF = {3: X86, 62: X64, 183: ARM64, 40: ARM}
_MACHO = {7: X86, 0x01000007: X64, 0x0100000C: ARM64, 12: ARM}
#: Mach-O magic numbers as the first four bytes read little-endian.
_THIN = {0xFEEDFACE, 0xFEEDFACF}
_THIN_SWAPPED = {0xCEFAEDFE, 0xCFFAEDFE}
_FAT, _FAT_64 = 0xCAFEBABE, 0xCAFEBABF


def read(path: Path | str) -> tuple[str, frozenset[str]]:
    """The system a file is built for and the processors it holds code for;
    ``("", frozenset())`` for anything that is not a program or library, or
    cannot be read."""
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
    except OSError:
        return "", frozenset()
    try:
        if head[:2] == b"MZ":
            (offset,) = struct.unpack_from("<I", head, 0x3C)
            if head[offset : offset + 4] != b"PE\0\0":
                return "", frozenset()
            (kind,) = struct.unpack_from("<H", head, offset + 4)
            return WINDOWS, frozenset({_PE.get(kind, f"0x{kind:04X}")})
        if head[:4] == b"\x7fELF":
            order = "<" if head[5] == 1 else ">"
            (kind,) = struct.unpack_from(f"{order}H", head, 18)
            return LINUX, frozenset({_ELF.get(kind, f"machine {kind}")})
        (magic,) = struct.unpack_from("<I", head, 0)
        if magic in _THIN or magic in _THIN_SWAPPED:
            (kind,) = struct.unpack_from("<I" if magic in _THIN else ">I", head, 4)
            return MACOS, frozenset({_MACHO.get(kind, f"CPU {kind}")})
        (magic,) = struct.unpack_from(">I", head, 0)
        if magic in (_FAT, _FAT_64):
            (count,) = struct.unpack_from(">I", head, 4)
            if not 0 < count < 32:  # a Java class file starts the same way
                return "", frozenset()
            size = 32 if magic == _FAT_64 else 20
            kinds = [struct.unpack_from(">I", head, 8 + i * size)[0] for i in range(count)]
            return MACOS, frozenset(_MACHO.get(k, f"CPU {k}") for k in kinds)
    except (struct.error, IndexError):
        pass
    return "", frozenset()


def host_system() -> str:
    """The format this computer runs."""
    if sys.platform == "win32":
        return WINDOWS
    return MACOS if sys.platform == "darwin" else LINUX


def host() -> str:
    """The processor this Python runs as: what its extension modules and DLLs
    must be built for. A universal macOS Python runs as the machine's own, or
    as x86-64 under Rosetta, which ``platform.machine()`` reports."""
    return host_arch() or arch_of_platform(platform.machine())


def emulated() -> frozenset[str]:
    """Processors whose programs this computer runs by emulation: x86 and
    x86-64 on Windows on ARM, x86-64 under Rosetta on an ARM Mac. Only for a
    separate program -- a library has to match the process loading it."""
    if host() != ARM64:
        return frozenset()
    if sys.platform == "win32":
        return frozenset({X86, X64})
    return frozenset({X64}) if sys.platform == "darwin" else frozenset()


def label(arches: frozenset[str] | set[str]) -> str:
    """ "x64", or "x64 and ARM64" for a universal binary."""
    return " and ".join(sorted(arches)) or "an unknown processor"


def unfit(path: Path | str, *, program: bool = False) -> str:
    """Why this file cannot run here, or "" if it can or is not a binary at
    all. A ``program`` runs as its own process, so one this computer emulates
    will do; a library must match this Python."""
    system, arches = read(path)
    if not system:
        return ""
    name = Path(path).name
    if system != host_system():
        return f"{name} is built for {system}, and this is {host_system()}"
    if program:
        runs = {host()} | emulated()
        if not arches & runs:
            return f"{name} is built for {label(arches)}, and this computer runs {label(runs)}"
    elif host() not in arches:
        return f"{name} is built for {label(arches)}, and this Python runs as {host()}"
    return ""
