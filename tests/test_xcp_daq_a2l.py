# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""What an A2L says of a slave's DAQ, for a slave that will not say itself:
its XCP DAQ block read as the slave's own answers would be, and the
identifiers its DAQ lists come on besides the response's."""

from __future__ import annotations

import pytest

from pycangui.xcp import daq
from pycangui.xcp.a2l import A2l

DAQ_BLOCK = """
/begin PROJECT p ""
/begin MODULE m ""
/begin IF_DATA XCP
  /begin DAQ STATIC 3 2 1 OPTIMISATION_TYPE_DEFAULT ADDRESS_EXTENSION_FREE
      IDENTIFICATION_FIELD_TYPE_RELATIVE_BYTE GRANULARITY_ODT_ENTRY_SIZE_DAQ_WORD 0x10
      OVERLOAD_INDICATION_PID PRESCALER_SUPPORTED
      /begin TIMESTAMP_SUPPORTED 10 SIZE_WORD UNIT_1US TIMESTAMP_FIXED
      /end TIMESTAMP_SUPPORTED
      /begin DAQ_LIST 0 DAQ_LIST_TYPE DAQ MAX_ODT 2 MAX_ODT_ENTRIES 4
          /begin PREDEFINED
          /end PREDEFINED
      /end DAQ_LIST
      /begin DAQ_LIST 1 DAQ_LIST_TYPE DAQ MAX_ODT 5 MAX_ODT_ENTRIES 7
      /end DAQ_LIST
      /begin DAQ_LIST 2 DAQ_LIST_TYPE DAQ MAX_ODT 3 MAX_ODT_ENTRIES 6 EVENT_FIXED 1
      /end DAQ_LIST
  /end DAQ
  /begin XCP_ON_CAN 0x0105
      CAN_ID_MASTER 0x7A0
      CAN_ID_SLAVE 0x7A1
      /begin DAQ_LIST_CAN_ID 1 FIXED 0x7C0
      /end DAQ_LIST_CAN_ID
      /begin DAQ_LIST_CAN_ID 2 VARIABLE
      /end DAQ_LIST_CAN_ID
      /begin EVENT_CAN_ID_LIST 0 FIXED 0x7C1 FIXED 0x80001234
      /end EVENT_CAN_ID_LIST
  /end XCP_ON_CAN
/end IF_DATA
/end MODULE
/end PROJECT
"""


def test_the_daq_block_is_read_as_the_slave_would_say_it():
    processor = A2l.parse(DAQ_BLOCK).daq_processor
    assert not processor.dynamic
    assert (processor.max_daq, processor.max_events, processor.min_daq) == (3, 2, 1)
    assert processor.id_field == daq.ID_RELATIVE_BYTE
    assert (processor.entry_granularity, processor.max_entry_size) == (2, 0x10)
    assert processor.overload_msb and processor.prescaler
    assert processor.timestamp_size == 2
    assert processor.timestamp_tick == pytest.approx(10e-6)
    assert processor.timestamp_fixed


def test_its_lists_are_read_with_their_limits():
    lists = {each.number: each for each in A2l.parse(DAQ_BLOCK).daq_lists}
    assert lists[0].predefined and not lists[1].predefined
    assert (lists[1].max_odt, lists[1].max_entries, lists[1].fixed_event) == (5, 7, None)
    assert lists[2].fixed_event == 1


def test_xcp_on_cans_own_daq_block_is_the_one_read():
    text = DAQ_BLOCK.replace(
        "  /end XCP_ON_CAN",
        "      /begin DAQ DYNAMIC 8 2 0 OPTIMISATION_TYPE_DEFAULT ADDRESS_EXTENSION_FREE\n"
        "          IDENTIFICATION_FIELD_TYPE_ABSOLUTE GRANULARITY_ODT_ENTRY_SIZE_DAQ_BYTE 7\n"
        "          NO_OVERLOAD_INDICATION\n"
        "      /end DAQ\n"
        "  /end XCP_ON_CAN",
    )
    processor = A2l.parse(text).daq_processor
    assert processor.dynamic and processor.max_daq == 8


def test_an_a2l_without_a_daq_block_says_nothing():
    a2l = A2l.parse('/begin PROJECT p ""\n/begin MODULE m ""\n/end MODULE\n/end PROJECT')
    assert a2l.daq_processor is None and a2l.daq_lists == []


def test_the_fixed_identifiers_of_lists_and_events_are_listened_for():
    ids = A2l.parse(DAQ_BLOCK).xcp_on_can.daq_ids
    assert set(ids) == {(0x7C0, False), (0x7C1, False), (0x1234, True)}, "VARIABLE gives none"


def test_the_daq_blocks_limits_on_extensions_events_and_lists_are_read():
    text = DAQ_BLOCK.replace("ADDRESS_EXTENSION_FREE", "ADDRESS_EXTENSION_ODT").replace(
        "DAQ_LIST 1 DAQ_LIST_TYPE DAQ", "DAQ_LIST 1 DAQ_LIST_TYPE STIM"
    )
    text = text.replace(
        "  /end DAQ\n",
        '      /begin EVENT "10 ms" "10ms" 0 DAQ 1 10 6 0\n      /end EVENT\n  /end DAQ\n',
    )
    a2l = A2l.parse(text)
    assert a2l.daq_processor.address_extension == daq.EXTENSION_ODT
    assert [e.daq for e in a2l.daq_lists] == [True, False, True]
    assert a2l.daq_events[0].max_lists == 1
