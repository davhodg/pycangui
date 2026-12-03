# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 davhodg
"""A2L 1.7's structures: a TYPEDEF for a type and an INSTANCE of it at an
address, read as the measurements, characteristics and axes they stand for."""

import pytest

from pycangui.xcp.a2l import A2l

FILE = """
ASAP2_VERSION 1 71
/begin PROJECT P ""
  /begin MODULE M ""
    /begin RECORD_LAYOUT RL_UWORD FNC_VALUES 1 UWORD ROW_DIR DIRECT /end RECORD_LAYOUT
    /begin RECORD_LAYOUT RL_AXIS AXIS_PTS_X 1 UWORD INDEX_INCR DIRECT /end RECORD_LAYOUT
    /begin COMPU_METHOD rpm "" LINEAR "%6.1" "rpm" COEFFS_LINEAR 2 0 /end COMPU_METHOD
    /begin COMPU_METHOD volts "" LINEAR "%5.2" "V" COEFFS_LINEAR 0.01 0 /end COMPU_METHOD

    /begin TYPEDEF_MEASUREMENT T_Speed "engine speed" UWORD rpm 0 0 0 8000 /end TYPEDEF_MEASUREMENT
    /begin TYPEDEF_MEASUREMENT T_Raw "raw" UBYTE NO_COMPU_METHOD 0 0 0 255 /end TYPEDEF_MEASUREMENT
    /begin TYPEDEF_CHARACTERISTIC T_Limit "a limit" VALUE RL_UWORD 0 rpm 0 8000
    /end TYPEDEF_CHARACTERISTIC
    /begin TYPEDEF_AXIS T_Axis "speeds" NO_INPUT_QUANTITY RL_AXIS 0 rpm 4 0 8000
    /end TYPEDEF_AXIS
    /begin TYPEDEF_CHARACTERISTIC T_Curve "a curve" CURVE RL_UWORD 0 NO_COMPU_METHOD 0 100
      /begin AXIS_DESCR COM_AXIS NO_INPUT_QUANTITY rpm 4 0 8000 AXIS_PTS_REF axis
      /end AXIS_DESCR
    /end TYPEDEF_CHARACTERISTIC

    /begin TYPEDEF_STRUCTURE T_Inner "inside" 4
      /begin STRUCTURE_COMPONENT a T_Raw 0 /end STRUCTURE_COMPONENT
      /begin STRUCTURE_COMPONENT b T_Raw 1 MATRIX_DIM 3 /end STRUCTURE_COMPONENT
    /end TYPEDEF_STRUCTURE
    /begin TYPEDEF_STRUCTURE T_Engine "an engine" 16
      /begin STRUCTURE_COMPONENT speed T_Speed 0 /end STRUCTURE_COMPONENT
      /begin STRUCTURE_COMPONENT limit T_Limit 2 /end STRUCTURE_COMPONENT
      /begin STRUCTURE_COMPONENT inner T_Inner 4 /end STRUCTURE_COMPONENT
      /begin STRUCTURE_COMPONENT gears T_Limit 8 MATRIX_DIM 4 /end STRUCTURE_COMPONENT
    /end TYPEDEF_STRUCTURE
    /begin TYPEDEF_STRUCTURE T_Idle "idle" 16
      /begin STRUCTURE_COMPONENT axis T_Axis 0 /end STRUCTURE_COMPONENT
      /begin STRUCTURE_COMPONENT curve T_Curve 8 /end STRUCTURE_COMPONENT
    /end TYPEDEF_STRUCTURE

    /begin INSTANCE Speed "the speed" T_Speed 0x1000 /end INSTANCE
    /begin INSTANCE Engine "the engine" T_Engine 0x2000 ECU_ADDRESS_EXTENSION 1
    /end INSTANCE
    /begin INSTANCE Engines "two more" T_Engine 0x3000 MATRIX_DIM 2 /end INSTANCE
    /begin INSTANCE Idle "" T_Idle 0x4000 /end INSTANCE
    /begin INSTANCE Idles "" T_Idle 0x4100 MATRIX_DIM 2 /end INSTANCE
    /begin INSTANCE Battery "" T_Speed 0x5000
      /begin OVERWRITE Battery 0 CONVERSION volts LIMITS 0 20 PHYS_UNIT "Volt" /end OVERWRITE
    /end INSTANCE
    /begin INSTANCE Lost "" T_Nowhere 0x6000 /end INSTANCE
    /begin INSTANCE Pointed "" T_Engine 0x7000 ADDRESS_TYPE PLONG /end INSTANCE

    /begin GROUP G "" /begin REF_MEASUREMENT Engine Speed /end REF_MEASUREMENT /end GROUP
  /end MODULE
/end PROJECT
"""


@pytest.fixture(scope="module")
def a2l():
    return A2l.parse(FILE)


def test_an_instance_of_a_measurement_is_a_measurement(a2l):
    speed = a2l.parameters["Speed"]
    assert (speed.kind, speed.address, speed.datatype) == ("MEASUREMENT", 0x1000, "UWORD")
    assert speed.readable
    assert speed.conversion.to_phys(100) == 200


def test_a_structures_components_are_named_with_its_name(a2l):
    assert a2l.parameters["Engine.speed"].kind == "MEASUREMENT"
    assert a2l.parameters["Engine.speed"].address == 0x2000
    limit = a2l.parameters["Engine.limit"]
    assert (limit.kind, limit.address) == ("CHARACTERISTIC", 0x2002)
    assert limit.writable
    assert "Engine" not in a2l.parameters, "the structure itself is not a parameter"


def test_structures_inside_structures(a2l):
    assert a2l.parameters["Engine.inner.a"].address == 0x2004
    assert a2l.parameters["Engine.inner.b"].address == 0x2005


def test_a_component_with_a_matrix_dim_is_an_array(a2l):
    assert a2l.parameters["Engine.inner.b"].count == 3
    assert a2l.find("Engine.inner.b[2]").address == 0x2007
    gears = a2l.parameters["Engine.gears"]
    assert (gears.count, gears.readable) == (4, True)
    assert a2l.find("Engine.gears[3]").address == 0x2008 + 3 * 2


def test_the_instances_own_keywords_go_with_each_part(a2l):
    assert a2l.parameters["Engine.inner.a"].extension == 1
    assert a2l.parameters["Speed"].extension == 0


def test_an_array_of_structures_is_each_one(a2l):
    assert a2l.parameters["Engines[0].speed"].address == 0x3000
    assert a2l.parameters["Engines[1].speed"].address == 0x3010
    assert a2l.parameters["Engines[1].inner.b"].address == 0x3015


def test_an_axis_and_a_curve_that_uses_it(a2l):
    axis = a2l.parameters["Idle.axis"]
    assert axis.readable and axis.address == 0x4000
    curve = a2l.parameters["Idle.curve"]
    assert curve.readable, curve.unreadable
    assert curve.axes[0].points == "Idle.axis", "the axis beside it in the structure"
    assert a2l.parameters["Idles[1].curve"].axes[0].points == "Idles[1].axis", "each its own"


def test_overwrite_changes_the_conversion_limits_and_unit(a2l):
    battery = a2l.parameters["Battery"]
    assert battery.conversion.name == "volts"
    assert (battery.lower, battery.upper) == (0, 20)
    assert battery.unit == "Volt"
    assert a2l.parameters["Speed"].conversion.name == "rpm", "the type itself is unchanged"


def test_a_group_naming_a_structure_holds_its_parts(a2l):
    members = a2l.members("G")
    assert {"Speed", "Engine.speed", "Engine.limit", "Engine.inner.b"} <= members
    assert "Engine" not in members


def test_what_cannot_be_read_is_listed_with_why(a2l):
    assert not a2l.parameters["Lost"].readable
    assert not a2l.parameters["Pointed.speed"].readable
    unread = {p.name for p in a2l.unreadable()}
    assert {"Lost", "Pointed.speed"} <= unread
    assert "Engine.speed" not in unread


def test_the_demos_structure_is_the_same_memory_as_its_limits():
    from pycangui import resources

    demo = A2l.load(str(resources.path("demo.a2l")))
    assert demo.parameters["Limits.speed"].address == demo.parameters["SpeedLimit"].address
    assert demo.parameters["Limits.idle"].address == demo.parameters["IdleTarget"].address
    assert {"Limits.speed", "Limits.idle"} <= demo.members("Engine")
