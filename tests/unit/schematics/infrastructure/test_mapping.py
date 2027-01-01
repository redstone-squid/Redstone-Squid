"""Tests for persisted schematic row decoding."""

from collections.abc import Callable

import pytest

from squid.core.errors import DataIntegrityError
from squid.core.schematics.domain.doors.detection import DoorCycle
from squid.core.schematics.domain.simulation import ControlUse
from squid.core.schematics.infrastructure.mapping import door_cycle_to_json, to_row_values, to_stored_schematic
from squid.core.schematics.models import BuildSchematic, SchematicSimulation


def row() -> BuildSchematic:
    return BuildSchematic(
        build_id=7,
        file_sha256="0" * 64,
        is_primary=True,
        original_filename="door.litematic",
        width=3,
        height=4,
        length=5,
        allocated_width=3,
        allocated_height=4,
        allocated_length=5,
        block_count=42,
        bounding_volume=60,
        entity_count=0,
        palette_size=3,
        region_names=["Main"],
        signs=[],
        analyzer_version="nucleation-test",
        analysis_schema_version=1,
    )


def simulation(result: dict[str, object]) -> SchematicSimulation:
    return SchematicSimulation(kind="door", engine="nucleation", engine_version="nucleation-test", result=result)


def lattice() -> dict[str, object]:
    return {
        "mode": "1d",
        "vectors": [[1, 0, 0]],
        "coverage": 0.75,
        "cell_min": [0, 0, 0],
        "cell_max": [1, 1, 1],
        "region_min": [0, 0, 0],
        "region_max": [4, 4, 4],
        "label": "repeat",
    }


@pytest.mark.parametrize(
    ("source_format", "mutate"),
    [
        ("unknown", lambda _row: None),
        ("litematic", lambda stored: setattr(stored, "visibility", "world_readable")),
        ("litematic", lambda stored: setattr(stored, "signs", [{"x": 1}])),
        ("litematic", lambda stored: setattr(stored, "lattice", {"mode": "1d"})),
        ("litematic", lambda stored: stored.simulations.append(simulation({"uses": "never"}))),
    ],
)
def test_corrupt_persisted_values_raise_structured_error(
    source_format: str, mutate: Callable[[BuildSchematic], None]
) -> None:
    stored = row()
    mutate(stored)
    stored.id = 19

    with pytest.raises(DataIntegrityError) as raised:
        to_stored_schematic(stored, source_format=source_format, byte_size=256)

    assert raised.value.context == {"schematic_id": 19}


def test_valid_persisted_json_is_decoded_without_coercion() -> None:
    stored = row()
    stored.id = 29
    stored.region_names = ["Main", "Control"]
    stored.signs = [{"x": 1, "y": 2, "z": 3, "text": "open"}]
    stored.lattice = lattice()
    cycle: dict[str, object] = {"uses": [{"tick": 0, "position": [1, 2, 3]}], "opening_time": 6, "closing_time": None}
    stored.simulations = [simulation(cycle)]

    decoded = to_stored_schematic(stored, source_format="litematic", byte_size=256)

    assert decoded.analysis.metrics.region_names == ("Main", "Control")
    assert decoded.analysis.metrics.signs[0].text == "open"
    assert decoded.analysis.lattice is not None
    assert decoded.analysis.lattice.mode == "1d"
    assert decoded.door_cycle is not None
    assert decoded.door_cycle == DoorCycle((ControlUse(0, (1, 2, 3)),), opening_time=6)

    assert to_row_values(decoded.analysis)["lattice"] == lattice()
    assert door_cycle_to_json(decoded.door_cycle) == cycle
