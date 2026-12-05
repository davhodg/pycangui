# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""The badges on the README and the PyPI page, checked against what they
claim to describe, and the classifiers PyPI shows beside them.

A badge is a fact stated somewhere nobody will think to update. The static
ones -- the Python floor and the licence -- are read back from pyproject.toml
here; the CI and release badges are fetched live from GitHub and only need to
be present.

The release badge asks for pre-releases too. Without that, a repository with
no releases reads "no releases or repo not found", which looks like a fault
rather than the plain fact that nothing is tagged yet.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
#: What PyPI shows as the project's page, which carries the same badges.
PYPI = (ROOT / "PYPI.md").read_text(encoding="utf-8")
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
PAGES = pytest.mark.parametrize("page", [README, PYPI], ids=["README", "PyPI"])


def badge(label: str, page: str = README) -> str:
    """The message part of ``![label](.../badge/label-message-colour)``."""
    # Greedy, and the colour anchors the end: a message can itself contain a
    # dash, which shields writes doubled -- "Apache--2.0".
    found = re.search(rf"!\[{label}\]\(https://img\.shields\.io/badge/{label}-(.+)-[a-z]+\)", page)
    assert found, f"no {label} badge on the page"
    return found.group(1)


@PAGES
def test_the_python_badge_is_the_floor_the_project_declares(page):
    floor = PROJECT["requires-python"].lstrip(">=").strip()
    assert badge("python", page) == f"{floor}+"


@PAGES
def test_the_licence_badge_is_the_licence(page):
    """The badge names pycangui's licence, which is the first term of the
    expression. The MIT-0 after it covers the templates copied into a
    workspace, and the MIT the icons shipped from Microsoft's Fluent set --
    both more permissive, so leaving them off the badge understates nothing
    anybody could rely on."""
    main, *rest = PROJECT["license"].split(" AND ")
    assert badge("license", page).replace("--", "-") == main
    assert sorted(rest) == ["MIT", "MIT-0"], "a new licence term needs a decision about the badge"


def test_the_ci_badge_is_the_live_one():
    """A public repository's Actions badge can be fetched by GitHub's image
    proxy, so a static "passing" is now the badge that could lie."""
    live = "[![CI](https://github.com/davhodg/pycangui/actions/workflows/ci.yml/badge.svg)]"
    assert live in README
    assert "img.shields.io/badge/tests-" not in README


def test_the_release_badge_is_live():
    """Live rather than a static version number: until something is tagged it
    says so, and after that it cannot disagree with the releases page."""
    live = "https://img.shields.io/github/v/release/davhodg/pycangui?include_prereleases"
    assert f"[![release]({live})](https://github.com/davhodg/pycangui/releases)" in README
    assert "img.shields.io/badge/version-" not in README


@PAGES
def test_both_pages_carry_the_live_badges(page):
    assert "[![CI](https://github.com/davhodg/pycangui/actions/workflows/ci.yml/badge.svg)]" in page
    assert "https://img.shields.io/pypi/v/pycangui" in page


def test_every_classifier_is_one_pypi_knows():
    """PyPI refuses an upload with a classifier it does not know, and the
    upload is the last step of a release: better found here."""
    trove = pytest.importorskip("trove_classifiers")
    unknown = [c for c in PROJECT["classifiers"] if c not in trove.classifiers]
    assert unknown == []


def test_the_python_classifiers_start_at_the_floor():
    """The versions listed are the ones requires-python allows, from its floor up."""
    floor = PROJECT["requires-python"].lstrip(">=").strip()
    listed = [
        c.rsplit(" :: ", 1)[1]
        for c in PROJECT["classifiers"]
        if re.fullmatch(r"Programming Language :: Python :: 3\.\d+", c)
    ]
    assert listed and listed[0] == floor
    assert "Programming Language :: Python :: 3 :: Only" in PROJECT["classifiers"]


#: Each of python-can's interfaces, and the name the pages list it by.
ADAPTER_NAMES = {
    "canalystii": "CANalyst-II",
    "candle": "candleLight",  # python-can-candle, installed up to Python 3.14
    "cansub": "CANsub",
    "cantact": "CANtact",
    "etas": "ETAS",
    "gs_usb": "gs_usb",
    "iscan": "isCAN",
    "ixxat": "IXXAT",
    "kvaser": "Kvaser",
    "neousys": "Neousys",
    "neovi": "neoVI",
    "nican": "NI-CAN",
    "nixnet": "NI-XNET",
    "pcan": "PCAN",
    "robotell": "Robotell",
    "seeedstudio": "Seeed Studio",
    "serial": "serial adapters",
    "slcan": "SLCAN",
    "socketcan": "SocketCAN",
    "socketcan_vcan": "socketcan_vcan",
    "socketcand": "socketcand",
    "systec": "SYS TEC",
    "udp_multicast": "UDP multicast",
    "usb2can": "USB2CAN",
    "vector": "Vector",
    "virtual": "virtual bus",
}

#: Listed in the manual's table of adapters, but not on the pages: CANtact's
#: package is published for Python 3.12 and older only, so pycangui cannot
#: include it, and a front page should name only what comes installed.
ONLY_IN_THE_MANUAL = {"cantact"}


@PAGES
def test_every_adapter_python_can_supports_is_listed(page):
    """The pages list the adapters by name, so a new python-can interface
    has to be added to them, and to ADAPTER_NAMES above, to pass this."""
    import can

    unnamed = sorted(set(can.interfaces.BACKENDS) - set(ADAPTER_NAMES))
    assert not unnamed, f"python-can has interfaces the pages do not list: {unnamed}"
    missing = [
        name
        for interface, name in ADAPTER_NAMES.items()
        if interface not in ONLY_IN_THE_MANUAL and name not in page
    ]
    assert not missing, f"not on the page: {missing}"


def test_the_manual_says_which_interface_each_adapter_is_on_each_system():
    """Every python-can interface, by the name picked in the toolbar."""
    import can

    table = (ROOT / "pycangui" / "help" / "adapters.md").read_text(encoding="utf-8")
    missing = sorted(name for name in can.interfaces.BACKENDS if f"`{name}`" not in table)
    assert not missing, f"not in the manual's table of adapters: {missing}"


# --- the two pages say the same things ------------------------------------------------------
def what_it_does(page: str) -> list[str]:
    """The feature list under *What it does*: one entry a line."""
    section = re.search(r"^## What it does\n(.*?)(?=^## )", page.replace("\r\n", "\n"), re.M | re.S)
    assert section, "no What it does section on the page"
    return [line for line in section.group(1).split("\n") if line.startswith("- ")]


def test_the_feature_list_is_the_same_on_github_and_on_pypi():
    """Two files, because PyPI wants absolute links and a shorter page; one
    list of features, kept in both, and edited in one is how it stops being
    the same list."""
    readme, pypi = what_it_does(README), what_it_does(PYPI)
    assert readme, "the README has a feature list"
    only_readme = [line[:60] for line in readme if line not in pypi]
    only_pypi = [line[:60] for line in pypi if line not in readme]
    assert not only_readme and not only_pypi, (only_readme, only_pypi)
    assert readme == pypi, "the same entries, in the same order"
