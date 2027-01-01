# pyright: reportPrivateUsage=false
"""Nucleation adapter contract tests."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from pytest_mock import MockerFixture

pytest.importorskip("nucleation")

import nucleation

from squid.core.schematics.application.commands import RenderRequest
from squid.core.schematics.application.video import VideoRenderRequest
from squid.core.schematics.domain.doors.detection import detect_cycle
from squid.core.schematics.domain.models import SchematicFormat, Vector3
from squid.core.schematics.domain.values import VerifiedResourcePack
from squid.core.schematics.errors import InvalidSchematicError
from squid.core.schematics.infrastructure import nucleation_adapter
from squid.core.tags.illustrations import ILLUSTRATED_PATTERNS, REFERENCE_DIRECTORY


class RecordingRenderConfig:
    """Record the native configuration calls without requiring a GPU render."""

    calls: list[tuple[str, tuple[object, ...]]] = []

    @classmethod
    def create(cls, width: int, height: int) -> RecordingRenderConfig:
        cls.calls.append(("create", (width, height)))
        return cls()

    def set_isometric(self) -> None:
        self.calls.append(("set_isometric", ()))

    def set_orthographic(self, orthographic: bool) -> None:
        self.calls.append(("set_orthographic", (orthographic,)))

    def set_sphere_fit(self, sphere_fit: bool) -> None:
        self.calls.append(("set_sphere_fit", (sphere_fit,)))

    def set_yaw(self, yaw: float) -> None:
        self.calls.append(("set_yaw", (yaw,)))

    def set_pitch(self, pitch: float) -> None:
        self.calls.append(("set_pitch", (pitch,)))

    def set_zoom(self, zoom: float) -> None:
        self.calls.append(("set_zoom", (zoom,)))

    def set_background(self, red: float, green: float, blue: float, alpha: float) -> None:
        self.calls.append(("set_background", (red, green, blue, alpha)))


def test_render_config_matches_the_pinned_native_api() -> None:
    """The native object is enough to catch constructor and method signature drift."""
    config = nucleation_adapter._render_config(RenderRequest())

    assert config is not None


def test_analysis_rejects_an_unresolved_source_format(mocker: MockerFixture) -> None:
    schematic = mocker.Mock()
    schematic.tight_dimensions.return_value = mocker.Mock(x=1, y=1, z=1)

    with pytest.raises(InvalidSchematicError, match="source format"):
        nucleation_adapter._metrics(schematic, b"not a recognised container", source_format=None)


def test_required_metadata_failures_are_not_hidden(mocker: MockerFixture) -> None:
    schematic = mocker.Mock()
    dimensions = mocker.Mock(x=1, y=1, z=1)
    schematic.tight_dimensions.return_value = dimensions
    schematic.dimensions.return_value = dimensions
    schematic.block_count.return_value = 1
    schematic.entity_count.return_value = 0
    schematic.palette_json.return_value = '["minecraft:air","minecraft:stone"]'
    schematic.region_names_json.return_value = '["Main"]'
    schematic.count_blocks_json.return_value = '{"minecraft:stone":1}'
    schematic.source_data_version.return_value = -1
    schematic.name.return_value = "demo"
    schematic.author.side_effect = RuntimeError("unexpected metadata failure")

    with pytest.raises(RuntimeError, match="unexpected metadata failure"):
        nucleation_adapter._metrics(schematic, b"data", source_format=SchematicFormat.LITEMATIC)


def test_optional_sign_engine_failure_drops_only_sign_evidence(mocker: MockerFixture) -> None:
    schematic = mocker.Mock()
    schematic.get_all_block_entities_json.side_effect = Exception("NucleationError.NotFound")

    assert nucleation_adapter._signs(schematic) == ()


def test_failed_export_is_a_stable_application_error(mocker: MockerFixture) -> None:
    schematic = mocker.Mock()
    schematic.save_as_b64.side_effect = RuntimeError("private exporter detail")

    with pytest.raises(InvalidSchematicError) as raised:
        nucleation_adapter._export(schematic, SchematicFormat.LITEMATIC)

    assert "private exporter detail" not in raised.value.public_detail()
    assert raised.value.context["engine_error"] == "private exporter detail"


def test_video_failure_preserves_a_bounded_renderer_log(tmp_path: Path, mocker: MockerFixture) -> None:
    mocker.patch.object(nucleation_adapter.shutil, "which", return_value="/bin/helper")
    mocker.patch.object(nucleation_adapter, "_load", return_value=object())
    mocker.patch.object(nucleation_adapter, "_guard_allocated_volume")
    simulation = mocker.patch.object(nucleation_adapter.nucleation, "TickSimulation")
    simulation.gametest_snbt.return_value = "{}"

    def fail_render(*args: object, **kwargs: object) -> Mock:
        (tmp_path / "renderer.log").write_bytes(b"x" * 10000 + b"encoder failed")
        return Mock(returncode=1)

    mocker.patch.object(nucleation_adapter.subprocess, "run", side_effect=fail_render)
    with pytest.raises(InvalidSchematicError) as failure:
        nucleation_adapter.render_video(
            b"schematic",
            request=VideoRenderRequest(simulation_enabled=False, interactions=()),
            resource_pack=VerifiedResourcePack.from_bytes(b"pack"),
            scratch=tmp_path,
            helper="helper",
        )
    assert failure.value.context["exit_code"] == 1
    diagnostics = failure.value.context["renderer_log"]
    assert isinstance(diagnostics, str)
    assert len(diagnostics) == 8192
    assert diagnostics.endswith("encoder failed")


def reference_blocks(pattern: str, phase: str) -> dict[Vector3, str]:
    data = (REFERENCE_DIRECTORY / pattern / f"{phase}.schem").read_bytes()
    blocks = json.loads(nucleation.Schematic.from_data(data).get_non_air_blocks_json())
    return {(block["x"], block["y"], block["z"]): block["name"] for block in blocks}


@pytest.mark.parametrize("pattern", sorted(ILLUSTRATED_PATTERNS))
def test_reference_schematics_match_their_own_pattern(pattern: str) -> None:
    opened, closed = reference_blocks(pattern, "open"), reference_blocks(pattern, "closed")
    (door,) = detect_cycle(opened, closed, opened, {*opened.values(), *closed.values()}).candidates
    # The Sand door also has the quartz-like hallway of a Hidden Sand door.
    assert door.patterns
    assert all(pattern in match.pattern_keys for match in door.patterns)
