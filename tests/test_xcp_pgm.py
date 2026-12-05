# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""What a slave says of its programming (GET_PGM_PROCESSOR_INFO and
GET_SECTOR_INFO), a flash driver downloaded after PROGRAM_PREPARE, data in
the format PROGRAM_FORMAT names, and GET_ID of every kind -- the A2L file
itself too."""

from __future__ import annotations

import struct
import zlib

import pytest
from PySide6.QtCore import QCoreApplication
from test_xcp_slaves import FakeSlave, engine_for
from test_xcp_transfer import (  # noqa: F401  (xcp is a fixture)
    APPLICATION,
    HEADER,
    _areas,
    _firmware,
    _run,
    _tab,
    wait_until,
    xcp,
)

from pycangui import resources
from pycangui.nodes import xcp_slave
from pycangui.uds import images
from pycangui.uds.images import Image, Segment
from pycangui.xcp import (
    ID_EPK,
    ID_TEXT,
    PGM_ABSOLUTE,
    PGM_COMPRESSION,
    PGM_ENCRYPTION_REQUIRED,
    PGM_FUNCTIONAL,
    VERIFY_ALL,
    VERIFY_CAL_AREAS,
    VERIFY_CODE_AREAS,
    PgmProcessor,
    ProgramFormat,
)
from pycangui.xcp.a2l import A2l, Area
from pycangui.xcp.manager import VERIFY_NONE, FlashOptions

GET_PGM_PROCESSOR_INFO, GET_SECTOR_INFO = 0xCE, 0xCD
PROGRAM_PREPARE, PROGRAM_FORMAT, PROGRAM, SET_MTA = 0xCC, 0xCB, 0xD0, 0xF6
PROGRAM_VERIFY = 0xC8


class PgmSlave(FakeSlave):
    """Two named sectors, PROGRAM_PREPARE and PROGRAM_FORMAT taken."""

    SECTORS = ((b"boot", 0x100, 0x80, 0, 1, 0x00), (b"app", 0x200, 0x100, 1, 0, 0x81))

    def __init__(self) -> None:
        super().__init__()
        self.properties = PGM_ABSOLUTE | PGM_COMPRESSION

    def answer(self, data: bytes) -> bytes:
        if data[0] == GET_PGM_PROCESSOR_INFO and data[0] not in self.unknown:
            return bytes([0xFF, self.properties, len(self.SECTORS)])
        if data[0] == GET_SECTOR_INFO:
            mode, number = data[1], data[2]
            name, address, size, clear, program, method = self.SECTORS[number]
            if mode == 2:
                self.mta = 0xE00
                self.memory[0xE00 : 0xE00 + len(name)] = name
                return bytes([0xFF, len(name)])
            info = address if mode == 0 else size
            return bytes([0xFF, clear, program, method]) + struct.pack("<I", info)
        if data[0] in (PROGRAM_PREPARE, PROGRAM_FORMAT, PROGRAM_VERIFY):
            return bytes([0xFF])
        if data[0] == PROGRAM:
            return bytes([0xFF])
        return super().answer(data)


def connected(slave=None):
    slave = slave or PgmSlave()
    engine = engine_for(slave)
    engine._pgm_block = (False, 0, 0)
    engine.connect()
    slave.sent.clear()
    return slave, engine


# --- the protocol layer -----------------------------------------------------------------------
def test_get_pgm_processor_info_says_the_modes_and_how_many_sectors():
    _slave, engine = connected()
    pgm = engine.pgm_processor()
    assert pgm == PgmProcessor(PGM_ABSOLUTE | PGM_COMPRESSION, 2)
    assert pgm.absolute and pgm.required() == []


def test_a_slave_without_get_pgm_processor_info_says_nothing():
    slave = PgmSlave()
    slave.unknown.add(GET_PGM_PROCESSOR_INFO)
    _slave, engine = connected(slave)
    assert engine.pgm_processor() is None


def test_what_a_slave_requires_and_whether_it_takes_physical_addresses():
    assert not PgmProcessor(PGM_FUNCTIONAL).absolute
    assert PgmProcessor(0).absolute, "naming neither mode is taken as absolute"
    assert PgmProcessor(PGM_ABSOLUTE | PGM_ENCRYPTION_REQUIRED).required() == ["encrypted"]


def test_a_sector_is_its_address_length_orders_method_and_name():
    _slave, engine = connected()
    sector = engine.sector(1)
    assert (sector.name, sector.address, sector.size) == ("app", 0x200, 0x100)
    assert (sector.clear_order, sector.program_order, sector.method) == (1, 0, 0x81)


def test_program_prepare_sets_the_mta_and_gives_the_size_in_elements():
    slave, engine = connected()
    engine.program_prepare(0x300, 0x40)
    assert slave.sent[0][0] == SET_MTA and slave.mta == 0x300
    assert slave.sent[1][:4] == bytes([PROGRAM_PREPARE, 0, 0x40, 0])
    with pytest.raises(ValueError):
        engine.program_prepare(0x300, 0x10000)


def test_program_format_comes_after_set_mta_and_before_program():
    slave, engine = connected()
    engine.set_program_format(ProgramFormat(compression=0x81, encryption=0x82))
    engine.program(0x200, b"\x01\x02\x03")
    assert [frame[0] for frame in slave.sent] == [SET_MTA, PROGRAM_FORMAT, PROGRAM]
    assert slave.sent[1][1:5] == bytes([0x81, 0x82, 0, 0])
    slave.sent.clear()
    engine.set_program_format(ProgramFormat())
    engine.program(0x200, b"\x01")
    assert PROGRAM_FORMAT not in [frame[0] for frame in slave.sent], "plain is not said"


def test_program_verify_sends_the_mode_the_type_and_the_value():
    slave, engine = connected()
    engine.program_verify(VERIFY_CODE_AREAS, 0x12345678)
    assert slave.sent[0][:8] == bytes([PROGRAM_VERIFY, 1, 2, 0, 0x78, 0x56, 0x34, 0x12])
    engine.program_verify(VERIFY_ALL)
    assert slave.sent[1][:8] == bytes([PROGRAM_VERIFY, 0, 4, 0, 0, 0, 0, 0]), "its own check"


def test_get_id_gives_the_bytes_of_any_kind():
    _slave, engine = connected()
    assert engine.get_id_bytes(1) == b"fake.a2l"


# --- the A2L ----------------------------------------------------------------------------------
A2L = """
/begin PROJECT p ""
/begin MODULE m ""
/begin MOD_PAR ""
  /begin MEMORY_SEGMENT code "" CODE FLASH INTERN 0x4000 0x4000 -1 -1 -1 -1 -1
    /begin IF_DATA XCP
      /begin SEGMENT 0 1 0 0x81 0x82
      /end SEGMENT
    /end IF_DATA
  /end MEMORY_SEGMENT
/end MOD_PAR
/begin IF_DATA XCP
  /begin PGM PGM_MODE_ABSOLUTE_AND_FUNCTIONAL 2 8
    /begin SECTOR "application" 0 0x4000 0x3000 1 0 0x83
    /end SECTOR
    /begin SECTOR "outside" 1 0x9000 0x100 0 1 0x00
    /end SECTOR
  /end PGM
/end IF_DATA
/end MODULE
/end PROJECT
"""


def test_a_sectors_format_is_its_method_and_its_segments_compression_and_encryption():
    a2l = A2l.parse(A2L)
    inside, outside = a2l.flash_areas()
    assert inside.format == ProgramFormat(0x81, 0x82, 0x83)
    assert outside.format.plain, "in no segment, unformatted"
    assert a2l.pgm_processor == PgmProcessor(PGM_ABSOLUTE | PGM_FUNCTIONAL, 2)


def test_a_segments_pgm_verify_value_is_its_sectors():
    text = A2L.replace(
        "/begin SEGMENT 0 1 0 0x81 0x82", "/begin SEGMENT 0 1 0 0x81 0x82 PGM_VERIFY 0xCAFE"
    )
    inside, outside = A2l.parse(text).flash_areas()
    assert inside.pgm_verify == 0xCAFE and outside.pgm_verify is None


def test_the_demo_a2l_says_plain_absolute_programming():
    a2l = A2l.load(str(resources.path("demo.a2l")))
    assert a2l.pgm_processor == PgmProcessor(PGM_ABSOLUTE, 2)
    assert all(area.format.plain for area in a2l.flash_areas())


# --- against the demo slave -------------------------------------------------------------------
def test_the_slaves_sectors_are_the_areas_its_a2l_gives(xcp):  # noqa: F811
    manager, _slave = xcp
    found = []
    manager.sectors_found.connect(found.append)
    manager.read_sectors()
    wait_until(lambda: found)
    expected = [(a.name, a.address, a.size, a.clear_order, a.program_order) for a in _areas()]
    got = [(a.name, a.address, a.size, a.clear_order, a.program_order) for a in found[0]]
    assert got == expected


def test_a_flash_driver_is_downloaded_after_program_prepare(xcp):  # noqa: F811
    manager, slave = xcp
    driver = Image("driver.hex", "Intel HEX", (Segment(xcp_slave.DRIVER_START, b"DRV" * 20),))
    options = FlashOptions(driver=driver)
    assert _run(manager, lambda: manager.flash(_firmware(), _areas(), options))
    at = xcp_slave.DRIVER_START
    assert slave.memory[at : at + 60] == b"DRV" * 20
    assert slave.memory[APPLICATION : APPLICATION + 4] == _firmware().segments[0].data[:4]


def test_a_driver_where_the_slave_will_not_have_one_stops_the_flash(xcp):  # noqa: F811
    manager, slave = xcp
    driver = Image("driver.hex", "Intel HEX", (Segment(0x1000, b"DRV"),))
    assert not _run(
        manager, lambda: manager.flash(_firmware(), _areas(), FlashOptions(driver=driver))
    )
    assert slave.memory[APPLICATION] == 0xFF, "nothing programmed"


def test_an_encrypted_area_is_sent_as_the_file_has_it_for_the_slave_to_decrypt(xcp):  # noqa: F811
    manager, slave = xcp
    plain = bytes(range(64))
    encrypted = Image(
        "fw.hex", "Intel HEX", (Segment(APPLICATION, bytes(b ^ 0xFF for b in plain)),)
    )
    areas = [Area("application", APPLICATION, 0x3000, 0, 0, encryption=xcp_slave.INVERTED)]
    assert _run(manager, lambda: manager.flash(encrypted, areas, FlashOptions()))
    assert slave.memory[APPLICATION : APPLICATION + 64] == plain


def test_a_slave_that_programs_by_block_sequence_only_is_not_programmed(xcp, monkeypatch):  # noqa: F811
    manager, slave = xcp
    monkeypatch.setattr(manager.engine, "pgm_processor", lambda: PgmProcessor(PGM_FUNCTIONAL, 2))
    assert not _run(manager, lambda: manager.flash(_firmware(), _areas(), FlashOptions()))
    assert not slave.programming, "PROGRAM_START never sent"


def test_get_id_of_each_kind_from_the_demo(xcp):  # noqa: F811
    manager, _slave = xcp
    engine = manager.engine
    assert engine.get_id(ID_TEXT).encode() == xcp_slave.IDENT_TEXT
    assert engine.get_id(ID_EPK).encode() == xcp_slave.EPK
    assert engine.get_id(0x80) == "", "a kind the slave has not"


def test_the_slaves_own_a2l_is_uploaded_and_saved(xcp, tmp_path):  # noqa: F811
    manager, _slave = xcp
    path = tmp_path / "from_slave.a2l"
    saved = []
    manager.a2l_fetched.connect(saved.append)
    manager.fetch_a2l(str(path))
    wait_until(lambda: saved, timeout=30.0)
    assert saved == [str(path)]
    assert path.read_bytes() == resources.path("demo.a2l").read_bytes()


# --- the pane ---------------------------------------------------------------------------------
def test_from_slave_fills_the_table_with_the_slaves_sectors(xcp, tmp_path):  # noqa: F811
    manager, _slave = xcp
    _view, tab, _agree = _tab(manager, tmp_path)
    tab._fill([])
    tab.from_slave.click()
    wait_until(lambda: tab.table.rowCount() == 2)
    assert [tab.table.item(r, 0).text() for r in range(2)] == ["application", "header"]
    assert {a.source for a in tab.all_areas()} == {"slave"}


def test_an_areas_format_is_kept_through_the_table_and_the_settings(xcp, tmp_path):  # noqa: F811
    from pycangui.ui.xcp_transfer import _area_to_settings, _areas_from_settings

    manager, _slave = xcp
    _view, tab, _agree = _tab(manager, tmp_path)
    area = Area("a", 0x4000, 0x100, 0, 0, method=1, compression=2, encryption=3)
    tab._fill([area])
    assert tab.all_areas()[0].format == area.format
    (back,), _ticked = _areas_from_settings([_area_to_settings(area)])
    assert back.format == area.format


def test_a_flash_driver_chosen_in_the_tab_goes_with_the_flash(xcp, tmp_path):  # noqa: F811
    manager, slave = xcp
    _view, tab, _agree = _tab(manager, tmp_path, _firmware())
    path = tmp_path / "driver.hex"
    images.write_segments(str(path), [Segment(xcp_slave.DRIVER_START, b"\x5a" * 32)])
    tab.driver.setText(str(path))
    tab.verify.setCurrentIndex(tab.verify.findData(VERIFY_NONE))
    assert _run(manager, tab._start)
    assert slave.memory[xcp_slave.DRIVER_START : xcp_slave.DRIVER_START + 32] == b"\x5a" * 32


def test_the_get_id_menu_is_for_a_connected_xcp_slave(xcp, tmp_path):  # noqa: F811
    manager, _slave = xcp
    view, _unused, _agree = _tab(manager, tmp_path)
    assert view.fetch_a2l_action.isVisible() and view.fetch_a2l_action.isEnabled()
    manager.set_connected(False)
    QCoreApplication.processEvents()
    assert not view.fetch_a2l_action.isEnabled()


def test_the_slaves_a2l_is_loaded_once_fetched(xcp, tmp_path, monkeypatch):  # noqa: F811
    from pycangui.ui import folders, keep_file

    manager, _slave = xcp
    view, _unused, _agree = _tab(manager, tmp_path)
    path = tmp_path / "from_slave.a2l"
    monkeypatch.setattr(folders, "save_file", lambda *a, **k: str(path))
    loaded = []
    monkeypatch.setattr(
        keep_file, "offer_and_load", lambda _p, _c, chosen, _kind, load: loaded.append(chosen)
    )
    view._fetch_a2l()
    wait_until(lambda: loaded, timeout=30.0)
    assert loaded == [str(path)] and path.is_file()


# --- PROGRAM_VERIFY against the demo ---------------------------------------------------------
def test_the_demo_slave_checks_the_header_itself(xcp):  # noqa: F811
    manager, _slave = xcp
    options = FlashOptions(slave_verify=VERIFY_ALL)
    assert _run(manager, lambda: manager.flash(_firmware(), _areas(), options))


def test_the_demo_slave_finds_a_flash_without_its_header_bad(xcp):  # noqa: F811
    manager, slave = xcp
    application = _firmware().segments[0]
    image = Image("fw.hex", "Intel HEX", (application,))
    options = FlashOptions(slave_verify=VERIFY_ALL, verify=VERIFY_NONE)
    assert not _run(manager, lambda: manager.flash(image, _areas(), options))
    assert slave.memory[APPLICATION : APPLICATION + 4] == application.data[:4], "written first"


def test_the_demo_slave_checks_a_crc_sent_it(xcp):  # noqa: F811
    manager, slave = xcp
    image = _firmware()
    application = bytes(image.segments[0].data).ljust(0x3000, b"\xff")
    right = zlib.crc32(application)
    options = FlashOptions(slave_verify=VERIFY_CODE_AREAS, verify_value=right)
    assert _run(manager, lambda: manager.flash(image, _areas(), options))
    options = FlashOptions(slave_verify=VERIFY_CODE_AREAS, verify_value=right ^ 1)
    assert not _run(manager, lambda: manager.flash(image, _areas(), options))
    options = FlashOptions(slave_verify=VERIFY_CAL_AREAS, verify_value=right)
    assert not _run(manager, lambda: manager.flash(image, _areas(), options)), "none in flash"
    assert slave.memory[HEADER : HEADER + 5] == b"VALID"


def test_slave_verifies_in_the_tab_takes_the_a2ls_value_unless_one_is_typed(xcp, tmp_path):  # noqa: F811
    manager, _slave = xcp
    _view, tab, _agree = _tab(manager, tmp_path, _firmware())
    tab._fill([Area("application", APPLICATION, 0x3000, 0, 0, pgm_verify=0xBEEF)])
    tab.slave_verify.setChecked(True)
    assert tab.options().slave_verify == VERIFY_ALL and tab.options().verify_value == 0xBEEF
    tab.verify_value.setText("1234")
    assert tab.options().verify_value == 0x1234
    tab.slave_verify.setChecked(False)
    assert tab.options().slave_verify is None
