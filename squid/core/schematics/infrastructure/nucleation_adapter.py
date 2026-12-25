"""Translate native engine calls into application values.

Operations are synchronous and process-local. Importing this module loads the native extension,
so only worker subprocesses do.

Each operation reloads the schematic from bytes. A native handle can retain simulation state,
so sharing it between requests would let one operation affect another. Resource-pack handles
are cached separately because they are reusable rendering inputs.
"""

import base64
import binascii
import hashlib
import json
import logging
import os
import shutil
import subprocess
from collections.abc import Callable, Mapping, Sequence
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Annotated, Any, Literal, cast

import nucleation
from pydantic import BaseModel, ConfigDict, Field, StrictInt, TypeAdapter, ValidationError

from squid.core.schematics.application.commands import RenderRequest, SimulationRequest
from squid.core.schematics.application.video import VideoRenderRequest
from squid.core.schematics.domain.doors.detection import MAX_WORLD_VOLUME, DoorDetection, detect_cycle
from squid.core.schematics.domain.formats import sniff_schematic_format
from squid.core.schematics.domain.models import (
    AnalyzerCapabilities,
    AutostackLattice,
    FingerprintPreset,
    SchematicAnalysis,
    SchematicComparison,
    SchematicDimensions,
    SchematicFingerprints,
    SchematicFormat,
    SchematicLimits,
    SchematicMetrics,
    SchematicSign,
    SimulationResult,
    SimulationSample,
    Vector3,
    VersionLossEntry,
)
from squid.core.schematics.domain.values import VerifiedResourcePack
from squid.core.schematics.errors import (
    AmbiguousSimulationInputError,
    InvalidSchematicError,
    SchematicSupportUnavailableError,
    SchematicTooLargeError,
)
from squid.core.schematics.infrastructure.java_structure import (
    decode_java_structure,
    snbt,
)
from squid.core.schematics.infrastructure.legacy_schematic import LegacyBlock, decode_legacy_blocks

logger = logging.getLogger(__name__)

ANALYSIS_SCHEMA_VERSION = 4
"""Bumped whenever the set of facts we derive changes, independently of the engine version."""

_UNKNOWN_DATA_VERSION = -1
"""What the engine reports for a schematic that declares no source data version."""

_OLDEST_DATA_VERSION = 99
"""The version the engine's converter gives data saved before Minecraft recorded data versions."""

# The engine calls its Sponge exporter "schematic". Legacy MCEdit and binary Java
# structure formats are accepted as inputs but have no exporter in this adapter.
_EXPORTERS: Mapping[SchematicFormat, str] = {
    SchematicFormat.LITEMATIC: "litematic",
    SchematicFormat.SPONGE_SCHEM: "schematic",
    SchematicFormat.MCSTRUCTURE: "mcstructure",
}

_RESOURCE_PACK_CACHE: dict[str, Any] = {}
"""Engine resource-pack handles cached per persistent worker process by content digest."""


class _EngineRecord(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True, frozen=True)


class _LossWire(_EngineRecord):
    version: int
    kind: str
    severity: Literal["loss", "approximated"]
    path: str
    detail: str


class _ConversionWire(_EngineRecord):
    data_b64: str
    loss: list[_LossWire]


class _SnapshotBlock(_EngineRecord):
    pos: Vector3
    state: str


class _SimulationEvent(_EngineRecord):
    tick: int
    piston: int = 0
    redstone: int = 0


class _BlockEntityAudit(_EngineRecord):
    missing_total: int = 0


_PositionWire = Annotated[list[StrictInt], Field(min_length=3, max_length=3)]


class _LatticeWire(_EngineRecord):
    mode: Literal["1d", "2d"]
    vectors: list[_PositionWire]
    cell_min: _PositionWire
    cell_max: _PositionWire
    region_min: _PositionWire
    region_max: _PositionWire
    coverage: float = Field(ge=0, le=1, allow_inf_nan=False)
    label: str | None = None


_CONVERSION_WIRE = TypeAdapter(_ConversionWire)
_BOUNDS_WIRE = TypeAdapter(tuple[int, int, int, int, int, int])
_SNAPSHOT_WIRE = TypeAdapter(list[_SnapshotBlock])
_EVENTS_WIRE = TypeAdapter(list[_SimulationEvent])
_AUDIT_WIRE = TypeAdapter(_BlockEntityAudit)
_PROBES_WIRE = TypeAdapter(list[str])
_BLOCK_COUNTS_WIRE = TypeAdapter(dict[str, Annotated[StrictInt, Field(ge=0)]])
_REGION_NAMES_WIRE = TypeAdapter(list[str])
_LOSSES_WIRE = TypeAdapter(list[_LossWire])


def analyzer_version() -> str:
    """Return the identifier stamped onto every fingerprint this process produces.

    Fingerprints are not comparable across engine versions, so this value is persisted beside
    them and every duplicate lookup filters on it.
    """
    try:
        return f"nucleation-{version('nucleation')}"
    except PackageNotFoundError:  # pragma: no cover - only when running from a source tree
        return "nucleation-unknown"


def capabilities() -> AnalyzerCapabilities:
    """Report what this engine build can do, having already imported it successfully."""
    return AnalyzerCapabilities(
        available=True,
        analyzer_version=analyzer_version(),
        can_render=hasattr(nucleation, "Renderer"),
        can_simulate=hasattr(nucleation, "TickSimulation"),
    )


def analyze(
    data: bytes,
    *,
    limits: SchematicLimits,
    with_lattice: bool = False,
    source_format: SchematicFormat | None = None,
    lattice_max_block_count: int = 200_000,
) -> SchematicAnalysis:
    """Read every fact we persist about one schematic file.

    `source_format` is what the caller's content sniff concluded, including any filename hint
    it had. When omitted the bytes are sniffed again here without a hint.
    """
    schematic = _load(data, limits=limits, source_format=source_format)
    _guard_allocated_volume(schematic, limits)

    metrics = _metrics(schematic, data, source_format=source_format)
    lattice = None
    if with_lattice and metrics.block_count <= lattice_max_block_count:
        lattice = _detect_lattice(schematic)

    return SchematicAnalysis(
        metrics=metrics,
        fingerprints=_fingerprints(schematic),
        analyzer_version=analyzer_version(),
        analysis_schema_version=ANALYSIS_SCHEMA_VERSION,
        lattice=lattice,
    )


def convert(
    data: bytes, *, target: SchematicFormat, data_version: int | None = None
) -> tuple[bytes, tuple[VersionLossEntry, ...]]:
    """Re-encode a schematic, optionally retargeting it at another Minecraft data version.

    Only the litematic writer reports fidelity losses alongside its output. For the other
    formats a data-version retarget is applied to the loaded schematic first, and that step's
    loss report is returned with the re-encoded bytes.
    """
    schematic = _load(data)

    if data_version is None:
        return _export(schematic, target), ()

    if target is SchematicFormat.LITEMATIC:
        payload = _engine_json(
            schematic.to_litematic_for_version_json(data_version), _CONVERSION_WIRE, "conversion result"
        )
        return _base64_bytes(payload.data_b64, "converted schematic data"), _loss_entries(payload.loss)

    # Unlike convert_to_data_version, this also changes the version written to the exported file.
    losses = _loss_entries(_json_value(schematic.convert_to_version(data_version)))
    return _export(schematic, target), losses


def compare(left: bytes, right: bytes, *, preset: FingerprintPreset) -> SchematicComparison:
    """Rank how close two schematics are under one equivalence preset."""
    first, second = _load(left), _load(right)
    diff = nucleation.Diff.compute(first, second, preset.value)
    summary = diff.summary_json()
    return SchematicComparison(
        preset=preset,
        identical=nucleation.Fingerprint.is_duplicate(first, second, preset.value),
        footprint_distance=float(nucleation.Fingerprint.footprint_distance(first, second, preset.value)),
        # `added`/`removed`/`changed` each hand back a whole `Schematic` of the differing
        # blocks rather than a count, so the scalar the engine already computed is the one to
        # use.
        edit_distance=diff.distance(),
        support=float(diff.support()),
        summary=summary if isinstance(summary, str) else None,
    )


def render(data: bytes, *, request: RenderRequest, resource_pack: VerifiedResourcePack) -> bytes:
    """Render a schematic to PNG bytes using a cached resource pack."""
    schematic = _load(data)
    config = _render_config(request)
    pack = _RESOURCE_PACK_CACHE.get(resource_pack.sha256)
    if pack is None:
        pack = nucleation.ResourcePack.from_bytes(resource_pack.data)
        _RESOURCE_PACK_CACHE[resource_pack.sha256] = pack
    rendered = nucleation.Renderer.render_png_b64_with_pack(schematic, pack, config)
    return _base64_bytes(rendered, "rendered PNG")


def _render_config(request: RenderRequest) -> Any:
    """Translate an application render request to Nucleation's camera API."""
    config = nucleation.RenderConfig.create(request.width, request.height)
    config.set_isometric()
    config.set_orthographic(request.projection == "orthographic")
    config.set_sphere_fit(request.sphere_fit)
    if request.yaw is not None:
        config.set_yaw(request.yaw)
    if request.pitch is not None:
        config.set_pitch(request.pitch)
    if request.zoom is not None:
        config.set_zoom(request.zoom)
    config.set_background(*request.background)
    return config


def _tick_simulation(schematic: nucleation.Schematic, origin: Vector3) -> nucleation.TickSimulation:
    try:
        return nucleation.TickSimulation.from_schematic(
            schematic,
            nucleation.TickSettleMode.InWorld,
            *origin,
            "",
        )
    except Exception as exc:
        detail = _optional_engine_evidence(nucleation.TickSimulation.last_error_detail, "tick error")
        msg = detail or str(exc) or "The tick engine could not load this schematic."
        raise InvalidSchematicError(
            context={"engine_error": msg},
            developer_action="Inspect the schematic worker logs for the native tick-engine rejection.",
        ) from exc


def _world_snapshot(simulation: nucleation.TickSimulation, origin: Vector3) -> dict[Vector3, str]:
    """Translate simulation-local block positions back into the uploaded schematic."""
    ox, oy, oz = origin
    rows = _engine_json(simulation.world_snapshot_json(), _SNAPSHOT_WIRE, "simulation snapshot")
    return {(row.pos[0] + ox, row.pos[1] + oy, row.pos[2] + oz): row.state for row in rows}


def detect_door(data: bytes, *, source_format: SchematicFormat) -> DoorDetection:
    """Operate one control twice to observe the two settled layouts of a door.

    Native snapshots contain only non-air states. GameTest import subtracts the
    schematic minimum on every axis, including for negative-coordinate regions.
    Restore that offset before reporting any geometry. The origin supplied to
    the engine controls world-position hashing.

    Each use gets a bounded settling interval. An unresolved control or an
    unfinished transition leaves the original static analysis available.
    """
    schematic = _load(data, source_format=source_format)
    bounds = _engine_json(schematic.bounding_box_json(), _BOUNDS_WIRE, "schematic bounds")
    ox, oy, oz, xmax, ymax, zmax = bounds
    if (xmax - ox + 1) * (ymax - oy + 1) * (zmax - oz + 1) > MAX_WORLD_VOLUME:
        return DoorDetection(reason="Schematic exceeds the hallway search volume.")
    origin = ox, oy, oz
    simulation = _tick_simulation(schematic, origin)
    budget = SimulationRequest().max_ticks
    if not simulation.run_until_quiescent(budget):
        return DoorDetection(reason="The starting state did not settle.")
    initial = _world_snapshot(simulation, origin)
    controls = [
        _SnapshotBlock(pos=(x - ox, y - oy, z - oz), state=s)
        for (x, y, z), s in initial.items()
        if s.partition("[")[0].endswith((":lever", "_button"))
    ]
    if not controls:
        return DoorDetection(reason="No supported door control was found.")
    try:
        control, _ = _resolve_simulation_input(schematic, controls, None)
    except AmbiguousSimulationInputError:
        return DoorDetection(reason="Several possible door controls were found.")
    endpoints = []
    for _ in range(2):
        simulation.use_block(*control)
        if not simulation.run_until_quiescent(budget):
            return DoorDetection(reason="The input cycle did not settle.")
        endpoints.append(_world_snapshot(simulation, origin))
    if simulation.piston_retract_contacts():
        return DoorDetection(reason="The engine reported unsupported piston/entity contacts.")
    actuated, returned = endpoints
    if initial == actuated:
        return DoorDetection(reason="Actuating the control did not change the settled layout.")
    # Blockpedia describes model geometry by block ID. Partial or unknown
    # geometry can contribute evidence to a pattern, but cannot prove a seal.
    states = set(initial.values()) | set(actuated.values())
    full_names: set[str] = set()
    for name in {state.partition("[")[0] for state in states}:
        try:
            facts = nucleation.Blocks.get_json(name)
        except Exception:
            continue
        if _json_object(facts, "block geometry").get("full_cube") is True:
            full_names.add(name)
    full_states = {state for state in states if state.partition("[")[0] in full_names}
    return detect_cycle(initial, actuated, returned, full_states)


def simulate(data: bytes, *, request: SimulationRequest) -> SimulationResult:
    """Actuate one input in a quiescent schematic and collect piston timing evidence.

    InWorld loading treats blocks as already placed, avoiding observer pulses caused by placing
    the schematic itself. Reject a world that is already changing, actuate the selected input,
    then run until it settles or reaches max_ticks. With watched positions, collect a sample after
    each step. Mark evidence trustworthy only when it settles, has piston events, and reports neither
    missing block entities nor unsupported piston/entity contacts.
    """
    schematic = _load(data)
    simulation = _tick_simulation(schematic, (0, 0, 0))

    if simulation.changes_count() != 0 or not simulation.is_quiescent():
        msg = "This schematic was already active when loaded, so a timing would be unreliable."
        raise InvalidSchematicError(msg, end_user_action="Save the build while it is completely at rest.")

    # Start timing from the chosen input, after confirming the saved circuit is at rest.
    snapshot = _engine_json(simulation.world_snapshot_json(), _SNAPSHOT_WIRE, "simulation snapshot")
    input_position, input_source = _resolve_simulation_input(schematic, snapshot, request.input_position)
    simulation.use_block(*input_position)
    samples: list[SimulationSample] = []
    if request.watch_positions:
        settled = False
        for _ in range(request.max_ticks):
            simulation.step()
            samples.extend(_simulation_samples(simulation, request.watch_positions))
            if simulation.is_quiescent():
                settled = True
                break
    else:
        settled = simulation.run_until_quiescent(request.max_ticks)

    # Audit the run before presenting its piston timing as usable evidence.
    event_rows = _engine_json(simulation.events_summary_json(), _EVENTS_WIRE, "simulation event summary")
    piston_ticks = [row.tick for row in event_rows if row.piston > 0]
    audit = _engine_json(
        nucleation.TickSimulation.block_entity_audit_json(schematic), _AUDIT_WIRE, "block entity audit"
    )
    missing_block_entities = audit.missing_total
    unsupported_contacts = simulation.piston_retract_contacts()
    notes: list[str] = []
    if not settled:
        notes.append(f"The build did not settle within the {request.max_ticks} gt budget.")
    if missing_block_entities:
        notes.append(f"The file is missing {missing_block_entities} block entity record(s).")
    if unsupported_contacts:
        notes.append(f"The run encountered {unsupported_contacts} unsupported piston/entity contact(s).")

    return SimulationResult(
        ticks_run=simulation.tick_count(),
        settled_tick=simulation.tick_count() if settled else None,
        input_position=input_position,
        input_source=input_source,
        last_piston_tick=max(piston_ticks) if piston_ticks else None,
        block_changes=simulation.changes_count(),
        piston_events=sum(row.piston for row in event_rows),
        redstone_events=sum(row.redstone for row in event_rows),
        trustworthy=settled and missing_block_entities == 0 and unsupported_contacts == 0 and bool(piston_ticks),
        samples=tuple(samples),
        notes=tuple(notes),
    )


def autostack(data: bytes, *, lattice: AutostackLattice, counts: tuple[int, ...]) -> bytes:
    """Repeat a detected unit cell along its period vectors and re-encode the result."""
    schematic = _load(data)
    if lattice.mode == "1d" and len(lattice.vectors) == 1 and len(counts) == 1:
        x, y, z = lattice.vectors[0]
        resized = nucleation.Autostack.resize_1d(schematic, x, y, z, counts[0])
    elif lattice.mode == "2d" and len(lattice.vectors) == 2 and len(counts) == 2:
        (x1, y1, z1), (x2, y2, z2) = lattice.vectors
        resized = nucleation.Autostack.resize_2d(schematic, x1, y1, z1, x2, y2, z2, counts[0], counts[1])
    else:
        msg = "Autostack repeat counts must match the detected lattice dimensions."
        raise InvalidSchematicError(msg)
    return _export(resized, SchematicFormat.LITEMATIC)


_INPUT_BLOCK_NAMES = ("lever", "_button")


def _simulation_samples(
    simulation: nucleation.TickSimulation, watch_positions: Sequence[Vector3]
) -> tuple[SimulationSample, ...]:
    """Read every requested observation after the simulation's current tick."""
    payload = _engine_json(
        simulation.read_probes(json.dumps([list(position) for position in watch_positions])),
        _PROBES_WIRE,
        "simulation probes",
    )
    if len(payload) != len(watch_positions):
        msg = "The engine returned the wrong number of simulation probes."
        raise InvalidSchematicError(
            msg,
            context={"expected": len(watch_positions), "actual": len(payload)},
        )
    tick = simulation.tick_count()
    return tuple(
        _simulation_sample(tick, position, state) for position, state in zip(watch_positions, payload, strict=True)
    )


def _simulation_sample(tick: int, position: Vector3, state: str) -> SimulationSample:
    properties: dict[str, str] = {}
    if "[" in state and state.endswith("]"):
        raw_properties = state.partition("[")[2][:-1]
        for item in raw_properties.split(","):
            key, separator, value = item.partition("=")
            if separator:
                properties[key] = value
    raw_signal = properties.get("power", "0")
    try:
        signal_strength = int(raw_signal)
    except ValueError:
        signal_strength = 0
    if not 0 <= signal_strength <= 15:
        signal_strength = 0
    powered = signal_strength > 0 or properties.get("powered") == "true" or properties.get("lit") == "true"
    if powered and signal_strength == 0:
        signal_strength = 15
    return SimulationSample(
        tick=tick,
        x=position[0],
        y=position[1],
        z=position[2],
        powered=powered,
        signal_strength=signal_strength,
    )


def _resolve_simulation_input(
    schematic: nucleation.Schematic,
    snapshot: Sequence[_SnapshotBlock],
    manual: Vector3 | None,
) -> tuple[Vector3, Literal["insign", "heuristic", "manual"]]:
    """Choose one actuator without ever guessing between ambiguous controls.

    The snapshot, `manual`, and the result count from the schematic's lowest corner, as the simulator does.
    """
    controls: dict[Vector3, str] = {}
    for entry in snapshot:
        state = entry.state
        position = entry.pos
        if any(name in state.partition("[")[0] for name in _INPUT_BLOCK_NAMES):
            controls[position] = state

    # An explicit coordinate takes precedence over annotations so we measure the requested circuit.
    if manual is not None:
        if manual not in controls:
            raise AmbiguousSimulationInputError(candidates=controls, rejected=manual)
        return manual, "manual"

    # The compiler rejects the whole schematic when any sign has an "@" that is not an annotation.
    # https://github.com/Schem-at/Nucleation/issues/81
    signs = nucleation.Schematic.create("")
    for sign in _signs(schematic):
        signs.set_block_entity(
            sign.x, sign.y, sign.z, "minecraft:sign", snbt({"Text1": json.dumps({"text": sign.text})})
        )
    raw = _optional_engine_evidence(signs.compile_insign_json, "Insign annotation")
    compiled = {} if raw is None else _json_object(raw, "Insign annotations")
    ox, oy, oz, *_ = _engine_json(schematic.bounding_box_json(), _BOUNDS_WIRE, "schematic bounds")
    annotated = {(x - ox, y - oy, z - oz) for x, y, z in _insign_input_positions(compiled)}
    annotated_controls = sorted(annotated & controls.keys())
    if len(annotated_controls) == 1:
        return annotated_controls[0], "insign"
    if len(controls) == 1:
        return next(iter(controls)), "heuristic"
    raise AmbiguousSimulationInputError(candidates=controls)


def _insign_input_positions(compiled: Mapping[str, Any]) -> set[Vector3]:
    positions: set[Vector3] = set()
    for name, raw_region in compiled.items():
        if not name.startswith("io.") or not isinstance(raw_region, dict):
            continue
        region = cast(Mapping[str, Any], raw_region)
        metadata = region.get("metadata")
        if not isinstance(metadata, dict) or str(metadata.get("type", "")).lower() != "input":
            continue
        for raw_position in cast(Sequence[object], region.get("positions", ())):
            position = _vector(raw_position)
            if position is not None:
                positions.add(position)
        for raw_box in cast(Sequence[object], region.get("bounding_boxes", ())):
            if not isinstance(raw_box, list) or len(raw_box) != 2:
                continue
            low, high = _vector(raw_box[0]), _vector(raw_box[1])
            if low is None or high is None:
                continue
            for x in range(min(low[0], high[0]), max(low[0], high[0]) + 1):
                for y in range(min(low[1], high[1]), max(low[1], high[1]) + 1):
                    for z in range(min(low[2], high[2]), max(low[2], high[2]) + 1):
                        positions.add((x, y, z))
    return positions


def _load(
    data: bytes,
    *,
    limits: SchematicLimits | None = None,
    source_format: SchematicFormat | None = None,
) -> nucleation.Schematic:
    """Create a fresh native handle, translating load failures into InvalidSchematicError.

    Binary Java structures use the local decoder; other formats use the engine's from_data constructor.
    Blocks from a file without a data version follow the engine's canonical version, and exports say so.
    """
    limits = limits or SchematicLimits()
    # The caller sniffed a short prefix, and guesses from the filename when a palette comes after every block.
    resolved_format = sniff_schematic_format(data, max_sniff_bytes=limits.max_inflated_bytes) or source_format
    if resolved_format is SchematicFormat.STRUCTURE_NBT:
        return _load_java_structure(data, limits)
    try:
        schematic = nucleation.Schematic.from_data(data)
        if resolved_format is SchematicFormat.LEGACY_SCHEMATIC:
            _restore_legacy_blocks(schematic, decode_legacy_blocks(data, limits))
        if schematic.source_data_version() == _UNKNOWN_DATA_VERSION:
            schematic.set_mc_version(schematic.canonical_data_version())
    except Exception as exc:
        raise InvalidSchematicError(context={"engine_error": str(exc)}) from exc
    else:
        return schematic


def _restore_legacy_blocks(schematic: nucleation.Schematic, cells: Mapping[LegacyBlock, Sequence[int]]) -> None:
    """Replace the blocks the engine guessed for a pre-1.13 file, and update its containers and signs.

    Nucleation 0.12.2 reads repeaters, comparators, observers, droppers and every other ID missing from
    its importer's short list as stone, and drops most orientations. Its version converter does know every
    numeric ID, but only applies them to falling blocks, so convert one falling block for each distinct ID.
    https://github.com/Schem-at/Nucleation/issues/83
    """
    canonical = schematic.canonical_data_version()
    schematic.convert_to_data_version(canonical, _OLDEST_DATA_VERSION)
    # Setting a block discards the block entity already there.
    block_entities = cast(
        list[dict[str, Any]], _json_array(schematic.get_all_block_entities_snbt_json(), "block entities")
    )

    falling = nucleation.Schematic.create("")
    blocks = list(cells)
    for index, (block_id, value) in enumerate(blocks):
        falling.add_entity_from_snbt(
            f'{{id:"minecraft:falling_block",Pos:[{index}.0d,0.0d,0.0d],TileID:{block_id},Data:{value}b}}'
        )
    falling.convert_to_data_version(canonical, _OLDEST_DATA_VERSION)
    for entity in cast(list[dict[str, Any]], _json_array(falling.get_entities_json(), "falling blocks")):
        state = _plain_nbt(entity["nbt"]["BlockState"])
        name = state["id"]
        # The converter answers air for a modded ID and a placeholder for a skull. Keep the engine's stone there.
        if not name.startswith("minecraft:") or name == "minecraft:air":
            continue
        properties = ",".join(f"{key}={value}" for key, value in state.get("properties", {}).items())
        schematic.set_blocks(cells[blocks[int(entity["position"][0])]], f"{name}[{properties}]" if properties else name)

    for block_entity in block_entities:
        x, y, z = block_entity["position"]
        schematic.set_block_entity(x, y, z, block_entity["id"], block_entity["snbt"])


def _plain_nbt(value: Any) -> Any:
    """Remove the tag name the engine's JSON wraps around every NBT value."""
    [(tag, content)] = value.items()
    match tag:
        case "Compound":
            return {key: _plain_nbt(item) for key, item in content.items()}
        case "List":
            return [_plain_nbt(item) for item in content]
        case _:
            return content


def _load_java_structure(data: bytes, limits: SchematicLimits) -> nucleation.Schematic:
    """Decode binary Java structure NBT locally and populate a new native schematic.

    The pinned engine accepts textual Java structure SNBT, but its from_data constructor does not
    accept binary structure-block NBT. This decoder supplies that additional input format for Squid.
    The decoder applies byte, nesting, value-count, and dimension limits before the mutation API
    receives blocks and entities.
    """
    try:
        structure = decode_java_structure(data, limits)
        schematic = nucleation.Schematic.create("Java Structure")
        schematic.set_source_data_version(structure.data_version)
        # Exporters write this one, and would otherwise claim a version of their own.
        schematic.set_mc_version(structure.data_version)
        # add_entity drops all NBT, and set_block_with_nbt does once any value is not a string, so pass text NBT.
        # https://github.com/Schem-at/Nucleation/issues/79
        for block in structure.blocks:
            schematic.set_block_from_string(*block.position, block.state)
            if block.nbt is not None:
                block_entity_id = block.nbt.get("id")
                if not isinstance(block_entity_id, str):
                    block_entity_id = block.state.partition("[")[0]
                schematic.set_block_entity(*block.position, block_entity_id, snbt(block.nbt))
        for entity in structure.entities:
            # The entity's own Pos is where it stood in the source world.
            schematic.add_entity_from_snbt(snbt({**entity.nbt, "Pos": list(entity.position)}))
    except Exception as exc:
        raise InvalidSchematicError(context={"engine_error": str(exc)}) from exc
    else:
        return schematic


def _guard_allocated_volume(schematic: nucleation.Schematic, limits: SchematicLimits) -> None:
    """Refuse a schematic whose allocated bounds are too large to work with.

    Checked against the *allocated* volume rather than the tight one: a file can declare a
    sparsely populated region orders of magnitude bigger than its blocks, and it is the
    allocation that the engine's later passes have to walk.
    """
    dimensions = _dimensions(schematic.dimensions())
    largest_axis = max(dimensions.width, dimensions.height, dimensions.length)
    if largest_axis > limits.max_axis_length:
        raise SchematicTooLargeError(
            actual=largest_axis,
            limit=limits.max_axis_length,
            measure="allocated axis length",
        )
    volume = schematic.volume()
    if volume > limits.max_allocated_volume:
        raise SchematicTooLargeError(actual=volume, limit=limits.max_allocated_volume, measure="allocated volume")


def _metrics(
    schematic: nucleation.Schematic, data: bytes, *, source_format: SchematicFormat | None
) -> SchematicMetrics:
    resolved_format = source_format or sniff_schematic_format(data)
    if resolved_format is None:
        msg = "The schematic source format could not be resolved."
        raise InvalidSchematicError(
            msg,
            context={"reason": "unresolved source format"},
            developer_action="Pass the format established by bounded content sniffing into analyze().",
        )
    tight = _dimensions(schematic.tight_dimensions())
    block_counts = _engine_json(schematic.count_blocks_json(), _BLOCK_COUNTS_WIRE, "block counts")
    if any("\0" in state for state in block_counts):
        # No Minecraft block is named this way, and PostgreSQL could not store the analysis.
        raise InvalidSchematicError(context={"reason": "NUL character in a block name"})
    return SchematicMetrics(
        source_format=resolved_format,
        byte_size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        dimensions=tight,
        allocated_dimensions=_dimensions(schematic.dimensions()),
        block_count=schematic.block_count(),
        # Materialised rather than derived so a SQL shortlist can range-scan on it. This is
        # the tight bounding box including air, which is *not* the Door Rules cumulative
        # volume: that has hallway, frame, and hitbox exceptions no static read can apply.
        bounding_volume=tight.volume,
        entity_count=schematic.entity_count(),
        palette_size=len(_json_array(schematic.palette_json(), "palette")),
        region_names=tuple(
            name.replace("\0", "")
            for name in _engine_json(schematic.region_names_json(), _REGION_NAMES_WIRE, "region names")
        ),
        source_data_version=_optional_data_version(schematic),
        declared_name=_non_empty(schematic.name()),
        declared_author=_non_empty(schematic.author()),
        signs=_signs(schematic),
        block_counts=block_counts,
    )


def _optional_engine_evidence(read: Callable[[], str], what: str) -> str | None:
    """Read optional evidence, recovering only from the engine call itself."""
    try:
        return read()
    # Nucleation 0.10.14 raises plain `Exception` while its exported `NucleationError` is not
    # an exception class, so there is no narrower catch target: upstream issue #40.
    # https://github.com/Schem-at/Nucleation/issues/40
    except Exception:
        logger.warning("The engine could not provide optional %s evidence; continuing without it.", what, exc_info=True)
        return None


def _fingerprints(schematic: nucleation.Schematic) -> SchematicFingerprints:
    """Compute three fingerprints and the structural signature.

    The structural preset groups candidates coarsely and may match builds with block differences.
    Duplicate classification uses the shape preset for translation- and rotation-invariant matches.
    """
    return SchematicFingerprints(
        structural=nucleation.Fingerprint.compute(schematic, FingerprintPreset.STRUCTURAL.value),
        shape=nucleation.Fingerprint.compute(schematic, FingerprintPreset.SHAPE.value),
        exact=nucleation.Fingerprint.compute(schematic, FingerprintPreset.EXACT.value),
        signature_structural=_non_empty(
            nucleation.Fingerprint.signature_json(schematic, FingerprintPreset.STRUCTURAL.value)
        ),
    )


def _detect_lattice(schematic: nucleation.Schematic) -> AutostackLattice | None:
    """Choose the decoded repeating unit with the highest coverage, or return None.

    Many builds have no repeating unit. A failed engine call or malformed top-level result is also
    treated as absent optional evidence, so these failures do not reject an otherwise usable file.
    """
    raw = _optional_engine_evidence(lambda: nucleation.Autostack.detect_structures(schematic), "lattice")
    if raw is None:
        return None
    try:
        candidates = _json_array(raw, "autostack result")
    except InvalidSchematicError:
        logger.warning("The engine returned malformed optional lattice evidence; continuing without it.", exc_info=True)
        return None

    best: AutostackLattice | None = None
    for candidate in candidates:
        lattice = _lattice(candidate)
        if lattice is not None and (best is None or lattice.coverage > best.coverage):
            best = lattice
    return best


def _lattice(candidate: object) -> AutostackLattice | None:
    try:
        entry = _LatticeWire.model_validate(candidate)
    except ValidationError:
        return None
    if len(entry.vectors) != (1 if entry.mode == "1d" else 2):
        return None
    return AutostackLattice(
        mode=entry.mode,
        vectors=tuple((vector[0], vector[1], vector[2]) for vector in entry.vectors),
        coverage=entry.coverage,
        cell_min=(entry.cell_min[0], entry.cell_min[1], entry.cell_min[2]),
        cell_max=(entry.cell_max[0], entry.cell_max[1], entry.cell_max[2]),
        region_min=(entry.region_min[0], entry.region_min[1], entry.region_min[2]),
        region_max=(entry.region_max[0], entry.region_max[1], entry.region_max[2]),
        label=_non_empty(entry.label),
    )


def _signs(schematic: nucleation.Schematic) -> tuple[SchematicSign, ...]:
    """Read the front text of every sign that has any, ordered by position.

    The engine's own reader only understands lines written as `{"text": ...}`. Minecraft 1.20.3 writes
    plain text as a JSON string, 1.21.5 writes unencoded text, and coloured text sits in nested parts.
    https://github.com/Schem-at/Nucleation/issues/80
    """
    raw = _optional_engine_evidence(schematic.get_all_block_entities_json, "sign")
    if raw is None:
        return ()
    signs: list[SchematicSign] = []
    for entry in cast(list[dict[str, Any]], _json_array(raw, "block entities")):
        if "sign" not in entry["id"]:
            continue
        nbt = {key: _plain_nbt(value) for key, value in entry["nbt"].items()}
        front = nbt.get("front_text")
        messages = (
            front.get("messages") if isinstance(front, dict) else [nbt.get(f"Text{line}") for line in range(1, 5)]
        )
        if not isinstance(messages, list):
            continue
        # PostgreSQL cannot store NUL characters.
        text = "\n".join(filter(None, map(_sign_line, messages))).replace("\0", "")
        if text:
            x, y, z = entry["position"]
            signs.append(SchematicSign(x=x, y=y, z=z, text=text))
    return tuple(sorted(signs, key=lambda sign: (sign.x, sign.y, sign.z)))


def _sign_line(message: object) -> str:
    if not isinstance(message, str):
        return _component_text(message)
    try:
        component = json.loads(message)
        if component is None:
            return ""
        return _component_text(component) if isinstance(component, str | list | dict) else message
    except ValueError, RecursionError:
        return message


def _component_text(component: object) -> str:
    """Join the literal text in a Minecraft text component, whose key is empty inside a mixed NBT list."""
    match component:
        case str():
            return component
        case list():
            return "".join(map(_component_text, component))
        case dict():
            return "".join(_component_text(component.get(key)) for key in ("text", "", "extra"))
        case _:
            return ""


def _export(schematic: nucleation.Schematic, target: SchematicFormat) -> bytes:
    writer = _EXPORTERS.get(target)
    if writer is None:
        msg = f"The engine cannot write {target.value} files."
        raise InvalidSchematicError(
            msg,
            context={"target": target.value},
            public_context={"target": target.value},
            end_user_action=f"Choose one of: {', '.join(sorted(fmt.value for fmt in _EXPORTERS))}.",
        )
    try:
        encoded = schematic.save_as_b64(writer, "", "{}")
    except Exception as exc:
        raise InvalidSchematicError(
            context={"target": target.value, "engine_error": str(exc)},
            public_context={"target": target.value},
        ) from exc
    return _base64_bytes(encoded, f"{target.value} export")


def _loss_entries(payload: object) -> tuple[VersionLossEntry, ...]:
    """Translate the engine's required fidelity-loss report."""
    try:
        records = _LOSSES_WIRE.validate_python(payload, strict=True)
    except ValidationError as exc:
        msg = "The engine returned an unexpected conversion loss payload."
        raise InvalidSchematicError(msg, context={"validation_error": str(exc)}) from exc
    return tuple(
        VersionLossEntry(record.version, record.kind, record.severity, record.path, record.detail) for record in records
    )


def _dimensions(reported: object) -> SchematicDimensions:
    return SchematicDimensions(
        width=int(getattr(reported, "x", 0)),
        height=int(getattr(reported, "y", 0)),
        length=int(getattr(reported, "z", 0)),
    )


def _optional_data_version(schematic: nucleation.Schematic) -> int | None:
    declared = schematic.source_data_version()
    return None if declared == _UNKNOWN_DATA_VERSION else declared


def _vector(value: object) -> Vector3 | None:
    if isinstance(value, Sequence) and not isinstance(value, str | bytes) and len(value) == 3:
        parts = cast(Sequence[object], value)
        try:
            return int(parts[0]), int(parts[1]), int(parts[2])  # type: ignore[arg-type]
        except TypeError, ValueError:
            return None
    return None


def _non_empty(value: object) -> str | None:
    """Return usable text without the NUL characters PostgreSQL cannot store."""
    text = str(value).replace("\0", "") if value is not None else ""
    return text or None


def _json_value(payload: object) -> object:
    if not isinstance(payload, str):
        msg = "The engine returned a non-text JSON payload."
        raise InvalidSchematicError(msg, context={"payload_type": type(payload).__name__})
    try:
        return json.loads(payload)
    except json.JSONDecodeError as exc:
        raise InvalidSchematicError(
            context={"reason": "engine returned malformed JSON"},
            developer_action="The engine's *_json accessors are expected to return valid JSON.",
        ) from exc


def _engine_json[T](payload: str, adapter: TypeAdapter[T], what: str) -> T:
    """Validate one native JSON result and keep parse details in developer context."""
    try:
        return adapter.validate_json(payload, strict=True)
    except ValidationError as exc:
        msg = f"The engine returned an unexpected {what} payload."
        raise InvalidSchematicError(msg, context={"validation_error": str(exc)}) from exc


def _json_array(payload: str, what: str) -> list[object]:
    value = _json_value(payload)
    if not isinstance(value, list):
        msg = f"The engine returned an unexpected {what} payload."
        raise InvalidSchematicError(msg, context={"payload_type": type(value).__name__})
    return cast(list[object], value)


def _json_object(payload: str, what: str) -> Mapping[str, Any]:
    value = _json_value(payload)
    if not isinstance(value, dict):
        msg = f"The engine returned an unexpected {what} payload."
        raise InvalidSchematicError(msg, context={"payload_type": type(value).__name__})
    return cast(Mapping[str, Any], value)


def _base64_bytes(value: object, what: str) -> bytes:
    if not isinstance(value, str) or not value:
        msg = f"The engine returned no {what}."
        raise InvalidSchematicError(msg, context={"payload_type": type(value).__name__})
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        msg = f"The engine returned malformed base64 for {what}."
        raise InvalidSchematicError(msg) from exc


def render_video(
    data: bytes, *, request: VideoRenderRequest, resource_pack: VerifiedResourcePack, scratch: Path, helper: str
) -> bytes:
    """Render through the pinned native helper inside the supervised process group."""
    for executable in (helper, "ffmpeg"):
        if shutil.which(executable) is None:
            msg = f"Required video executable was not found: {executable}"
            raise SchematicSupportUnavailableError(
                msg,
                developer_action="Deploy the runtime-video worker image, or install the helper and FFmpeg on PATH.",
            )
    schematic = _load(data)
    _guard_allocated_volume(schematic, SchematicLimits())
    source = scratch / "source.snbt"
    pack = scratch / "pack.zip"
    output = scratch / "result.mp4"
    source.write_text(nucleation.TickSimulation.gametest_snbt(schematic))
    pack.write_bytes(resource_pack.data)
    args = [helper, str(pack), str(source), str(output), "--in-world"]
    if not request.simulation_enabled:
        args.append("--static")
    for key, value in (
        ("ticks", request.duration_ticks),
        ("width", request.width),
        ("height", request.height),
        ("fps", request.fps),
        ("yaw", request.yaw),
        ("pitch", request.pitch),
        ("zoom", request.zoom),
        ("orbit", request.orbit_degrees),
    ):
        args.extend((f"--{key}", str(value)))
    simulation = None
    for interaction in request.interactions:
        position = interaction.position
        if simulation is None:
            simulation = nucleation.TickSimulation.from_schematic(
                schematic, nucleation.TickSettleMode.InWorld, 0, 0, 0, ""
            )
        simulation.run(interaction.tick - simulation.tick_count())
        snapshot = _engine_json(simulation.world_snapshot_json(), _SNAPSHOT_WIRE, "simulation snapshot")
        position, _ = _resolve_simulation_input(schematic, snapshot, position)
        simulation.use_block(*position)
        args.extend(("--click", f"{position[0]},{position[1]},{position[2]}@{interaction.tick}"))
    # The supervisor enforces the deadline and kills this process group, including FFmpeg.
    # Limit Mesa and Rayon thread stacks to fit the worker address-space budget.
    with (scratch / "renderer.log").open("wb") as log:
        result = subprocess.run(
            args,
            stdout=log,
            stderr=log,
            check=False,
            env={**os.environ, "LP_NUM_THREADS": "2", "RAYON_NUM_THREADS": "2"},
        )
    if result.returncode != 0:
        msg = "The native video renderer failed."
        with (scratch / "renderer.log").open("rb") as log:
            log.seek(0, os.SEEK_END)
            log.seek(max(0, log.tell() - 8192))
            diagnostics = log.read().decode("utf-8", errors="replace")
        raise InvalidSchematicError(msg, context={"exit_code": result.returncode, "renderer_log": diagnostics})
    size = output.stat().st_size
    if size > 64 * 1024 * 1024:
        raise SchematicTooLargeError(actual=size, limit=64 * 1024 * 1024, measure="video bytes")
    content = output.read_bytes()
    if len(content) < 12 or content[4:8] != b"ftyp":
        msg = "The video renderer did not return an MP4 file."
        raise InvalidSchematicError(msg)
    return content
