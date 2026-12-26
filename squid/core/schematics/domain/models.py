"""Immutable values returned by schematic analysis.

Infrastructure adapters translate native handles into these Python values before returning
them to application and transport code.
"""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

from squid.core.i18n import tr
from squid.core.schematics.domain.doors.detection import DoorDetection
from squid.core.schematics.domain.values import Vector3 as Vector3
from squid_i18n import Text

SCHEMATIC_FILE_SCHEMA_MAX_BYTES = 16 * 1024 * 1024
"""Fixed compressed-byte ceiling encoded in the database schema."""

ANALYSIS_SCHEMA_VERSION = 4
"""Raise this when the same engine would now give a stored file a different analysis."""

PREVIEW_RENDER_WIDTH = 1280
"""The default width of a build's preview render; its height follows `PREVIEW_RATIO`."""


class SchematicFormat(StrEnum):
    """A schematic container format this application can read."""

    LITEMATIC = "litematic"
    SPONGE_SCHEM = "schem"
    LEGACY_SCHEMATIC = "schematic"
    STRUCTURE_NBT = "nbt"
    MCSTRUCTURE = "mcstructure"


class FingerprintPreset(StrEnum):
    """A structural-equivalence preset understood by the fingerprint and diff engines.

    `STRUCTURAL` and `SHAPE` are translation-invariant, so two copies of one build placed at
    different coordinates share a fingerprint. `SHAPE` is additionally orientation-blind.
    `EXACT` is material- and orientation-sensitive.
    """

    STRUCTURAL = "structural"
    SHAPE = "shape"
    EXACT = "exact"


class SchematicVisibility(StrEnum):
    """Explicit publication choice for one build attachment."""

    LEGACY_UNVERIFIED = "legacy_unverified"
    REVIEWER_ONLY = "reviewer_only"
    PUBLIC_VIEW = "public_view"
    """Anyone can explore it in 3D, but the file is not offered and carries no license."""
    PUBLIC_DOWNLOAD = "public_download"


class SchematicLicense(StrEnum):
    """Terms a submitter may publish a schematic under."""

    CC_BY_4_0 = "cc_by_4_0"
    CC_BY_NC_4_0 = "cc_by_nc_4_0"
    CC0_1_0 = "cc0_1_0"
    ALL_RIGHTS_RESERVED = "all_rights_reserved"
    """Anyone can view and download the file here, but gets no license to share or change it."""

    @property
    def label(self) -> Text:
        match self:
            case SchematicLicense.CC_BY_4_0:
                return tr(t"submissions-application-forms-cc-by = CC BY 4.0")
            case SchematicLicense.CC_BY_NC_4_0:
                return tr(t"submissions-cc-by-nc = CC BY-NC 4.0")
            case SchematicLicense.CC0_1_0:
                return tr(t"submissions-application-forms-cc = CC0 1.0")
            case SchematicLicense.ALL_RIGHTS_RESERVED:
                return tr(t"schematics-all-rights-reserved = All rights reserved")

    @property
    def choice_label(self) -> Text:
        """Return what the license allows in plain words, followed by its name."""
        match self:
            case SchematicLicense.CC_BY_4_0:
                return tr(t"schematics-license-credit = Anyone can use it, with credit (CC BY 4.0)")
            case SchematicLicense.CC_BY_NC_4_0:
                return tr(t"schematics-license-non-commercial = Non-commercial use only, with credit (CC BY-NC 4.0)")
            case SchematicLicense.CC0_1_0:
                return tr(t"schematics-license-no-credit = Anyone can use it, no credit needed (CC0 1.0)")
            case SchematicLicense.ALL_RIGHTS_RESERVED:
                return tr(t"schematics-license-reserved = View and download only (All rights reserved)")

    @property
    def uri(self) -> str | None:
        """Return the canonical Creative Commons deed URI, or None when all rights are reserved."""
        if self is SchematicLicense.ALL_RIGHTS_RESERVED:
            return None
        code = self.value.replace("_", "-")
        if self is SchematicLicense.CC0_1_0:
            return "https://creativecommons.org/publicdomain/zero/1.0/"
        family, major, minor = code.removeprefix("cc-").rsplit("-", 2)
        return f"https://creativecommons.org/licenses/{family}/{major}.{minor}/"


@dataclass(frozen=True, slots=True)
class SchematicLimits:
    """Budgets used when accepting and processing schematic uploads.

    Callers bound downloads with max_upload_bytes. Ingestion checks the upload and decompressed
    sizes; the native adapter checks allocated volume and axis lengths after loading. These values
    do not enforce themselves, and max_sniff_bytes only limits format detection.
    """

    max_upload_bytes: int = SCHEMATIC_FILE_SCHEMA_MAX_BYTES
    max_inflated_bytes: int = 64 * 1024 * 1024
    max_allocated_volume: int = 20_000_000
    max_axis_length: int = 512
    max_sniff_bytes: int = 64 * 1024


@dataclass(frozen=True, slots=True)
class SchematicDimensions:
    """A schematic's extent along each axis."""

    width: int
    height: int
    length: int

    @property
    def volume(self) -> int:
        """Return the bounding-box volume, air included."""
        return self.width * self.height * self.length


@dataclass(frozen=True, slots=True)
class SchematicSign:
    """Text recovered from a sign placed inside a schematic."""

    x: int
    y: int
    z: int
    text: str


@dataclass(frozen=True, slots=True)
class SchematicFingerprints:
    """Canonical structural hashes of one schematic.

    Only comparable against fingerprints produced by the same analyzer version; see
    :attr:`SchematicAnalysis.analyzer_version`.
    """

    structural: str
    shape: str
    exact: str
    signature_structural: str | None = None


@dataclass(frozen=True, slots=True)
class AutostackLattice:
    """A repeating structure detected inside a build.

    `vectors` holds one period vector for a 1D run and two for a 2D array. `coverage` is the
    fraction of the build explained by this period, so a decoder attached to an otherwise
    periodic screen still yields a usable lattice.
    """

    mode: Literal["1d", "2d"]
    vectors: tuple[Vector3, ...]
    coverage: float
    cell_min: Vector3
    cell_max: Vector3
    region_min: Vector3
    region_max: Vector3
    label: str | None = None


@dataclass(frozen=True, slots=True)
class VersionLossEntry:
    """One fidelity loss reported when converting between Minecraft data versions."""

    version: int
    kind: str
    severity: Literal["loss", "approximated"]
    path: str
    detail: str


@dataclass(frozen=True, slots=True)
class SchematicMetrics:
    """Measurements and metadata recovered from one schematic file.

    block_count counts non-air blocks, while bounding_volume includes air inside the tight bounds.
    Neither is the Door Rules cumulative volume, which has hallway, frame, and hitbox exceptions
    that require separate review.
    """

    source_format: SchematicFormat
    byte_size: int
    sha256: str
    dimensions: SchematicDimensions
    allocated_dimensions: SchematicDimensions
    block_count: int
    bounding_volume: int
    entity_count: int
    palette_size: int
    region_names: tuple[str, ...] = ()
    source_data_version: int | None = None
    declared_name: str | None = None
    declared_author: str | None = None
    signs: tuple[SchematicSign, ...] = ()
    block_counts: dict[str, int] | None = None
    """Non-air counts by block ID or state. Counts sum to block_count."""

    def blocks_by_name(self) -> tuple[tuple[str, int], ...] | None:
        """Total block_counts by block name, ignoring states, most common first.

        Return None when the analysis did not record block counts.
        """
        if self.block_counts is None:
            return None
        totals: dict[str, int] = {}
        for state, count in self.block_counts.items():
            name = state.partition("[")[0]
            totals[name] = totals.get(name, 0) + count
        return tuple(sorted(totals.items(), key=lambda item: (-item[1], item[0])))


@dataclass(frozen=True, slots=True)
class SchematicAnalysis:
    """Measurements, fingerprints, and optional lattice evidence from one analysis.

    Compare fingerprints only when analyzer_version matches: an engine upgrade can change them.
    analysis_schema_version identifies the application's analysis format, independently of the
    engine version.
    """

    metrics: SchematicMetrics
    fingerprints: SchematicFingerprints
    analyzer_version: str
    analysis_schema_version: int
    lattice: AutostackLattice | None = None
    door: DoorDetection | None = None


@dataclass(frozen=True, slots=True)
class SchematicComparison:
    """The result of comparing two schematics under one preset."""

    preset: FingerprintPreset
    identical: bool
    footprint_distance: float
    edit_distance: int | None = None
    support: float | None = None
    summary: str | None = None


@dataclass(frozen=True, slots=True)
class SimulationSample:
    """The observed state of one watched position after a given tick."""

    tick: int
    x: int
    y: int
    z: int
    powered: bool
    signal_strength: int


@dataclass(frozen=True, slots=True)
class SimulationResult:
    """Piston timing and observations from one simulated input actuation.

    trustworthy records whether the adapter's checks passed, including settling and unsupported
    simulation features. It is evidence for moderator review, not permission to overwrite a build's
    declared opening or closing time. notes explain limitations encountered during the run.
    """

    ticks_run: int
    settled_tick: int | None
    input_position: Vector3 | None = None
    input_source: Literal["insign", "heuristic", "manual"] | None = None
    last_piston_tick: int | None = None
    block_changes: int = 0
    piston_events: int = 0
    redstone_events: int = 0
    trustworthy: bool = False
    samples: tuple[SimulationSample, ...] = ()
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AnalyzerCapabilities:
    """What the schematic engine on this instance can actually do."""

    available: bool
    analyzer_version: str | None = None
    can_render: bool = False
    can_simulate: bool = False
    render_backends: tuple[str, ...] = field(default_factory=tuple)
    unavailable_reason: str | None = None
