# pyright: reportPrivateUsage=false
"""Worker frame and value-encoding tests.

These run without the native engine: the point of the wire format is that the parent process
never has to load it.
"""

import asyncio
import json

import pytest

from squid.core.schematics.application.commands import RenderRequest
from squid.core.schematics.domain.models import (
    AutostackLattice,
    SchematicSign,
    SimulationResult,
    SimulationSample,
)
from squid.core.schematics.domain.values import RgbaColor
from squid.core.schematics.infrastructure import wire
from squid.core.schematics.infrastructure.wire import Frame, FrameStreamClosed
from tests.unit.schematics.fakes import make_analysis


async def read_back(frame: Frame) -> Frame:
    """Round-trip a frame through a real asyncio stream, as the supervisor would."""
    reader = asyncio.StreamReader()
    reader.feed_data(frame.encode())
    reader.feed_eof()
    return await wire.read_frame(reader)


async def read_raw_frame(data: bytes) -> Frame:
    """Read exact bytes so malformed headers can bypass `Frame.encode` validation."""
    reader = asyncio.StreamReader()
    reader.feed_data(data)
    reader.feed_eof()
    return await wire.read_frame(reader)


def raw_frame(header: object, body: bytes = b"", *, body_length: int | None = None) -> bytes:
    header_bytes = json.dumps(header, separators=(",", ":")).encode()
    declared_body_length = len(body) if body_length is None else body_length
    return len(header_bytes).to_bytes(4, "big") + declared_body_length.to_bytes(4, "big") + header_bytes + body


async def test_a_frame_round_trips_its_header_and_every_payload() -> None:
    frame = Frame({"id": 3, "op": "compare"}, (b"left-bytes", b"right"))

    decoded = await read_back(frame)

    assert decoded.header["id"] == 3
    assert decoded.header["op"] == "compare"
    assert decoded.payloads == (b"left-bytes", b"right")


async def test_a_truncated_stream_reports_the_peer_closing_rather_than_hanging() -> None:
    reader = asyncio.StreamReader()
    reader.feed_data(Frame({"op": "analyze"}, (b"body",)).encode()[:6])
    reader.feed_eof()

    with pytest.raises(FrameStreamClosed):
        await wire.read_frame(reader)


@pytest.mark.parametrize(
    "header",
    [
        [],
        {"parts": None},
        {"parts": [-1]},
        {"parts": [True]},
        {"parts": [wire.MAX_FRAME_BYTES + 1]},
        {"parts": [0] * (wire.MAX_FRAME_PARTS + 1)},
    ],
)
async def test_malformed_frame_headers_are_rejected_before_body_slicing(header: object) -> None:
    with pytest.raises(FrameStreamClosed):
        await read_raw_frame(raw_frame(header))


async def test_payload_part_totals_must_equal_the_declared_body() -> None:
    with pytest.raises(FrameStreamClosed, match="do not equal"):
        await read_raw_frame(raw_frame({"parts": [1]}, body_length=2))


@pytest.mark.parametrize(
    ("operation", "arity"),
    [
        ("capabilities", 0),
        ("analyze", 1),
        ("convert", 1),
        ("compare", 2),
        ("render", 1),
        ("simulate", 1),
        ("autostack", 1),
    ],
)
def test_every_worker_request_operation_enforces_its_payload_arity(operation: wire.Operation, arity: int) -> None:
    payloads = (b"payload",) * arity
    decoded = wire.WorkerRequest.from_frame(Frame({"id": 1, "op": operation, "params": {}}, payloads))
    assert decoded.operation == operation

    with pytest.raises(FrameStreamClosed, match="payload"):
        wire.WorkerRequest.from_frame(Frame({"id": 1, "op": operation, "params": {}}, (*payloads, b"extra")))
    if payloads:
        with pytest.raises(FrameStreamClosed, match="payload"):
            wire.WorkerRequest.from_frame(Frame({"id": 1, "op": operation, "params": {}}, payloads[:-1]))


@pytest.mark.parametrize(
    ("operation", "arity"),
    [
        ("capabilities", 0),
        ("analyze", 0),
        ("convert", 1),
        ("compare", 0),
        ("render", 1),
        ("simulate", 0),
        ("autostack", 1),
    ],
)
def test_every_worker_response_operation_enforces_its_payload_arity(operation: wire.Operation, arity: int) -> None:
    payloads = (b"payload",) * arity
    wire.validate_worker_response(
        Frame({"id": 1, "ok": True, "result": {}}, payloads),
        request_id=1,
        operation=operation,
    )

    with pytest.raises(FrameStreamClosed, match="payload"):
        wire.validate_worker_response(
            Frame({"id": 1, "ok": True, "result": {}}, (*payloads, b"extra")),
            request_id=1,
            operation=operation,
        )
    if payloads:
        with pytest.raises(FrameStreamClosed, match="payload"):
            wire.validate_worker_response(
                Frame({"id": 1, "ok": True, "result": {}}, payloads[:-1]),
                request_id=1,
                operation=operation,
            )


def test_an_analysis_survives_encoding_and_decoding() -> None:
    lattice = AutostackLattice(
        mode="2d",
        vectors=((4, 0, 0), (0, 2, 0)),
        coverage=0.66,
        cell_min=(8, 0, 0),
        cell_max=(11, 1, 0),
        region_min=(0, 0, 0),
        region_max=(20, 2, 0),
        label="2D array",
    )
    analysis = make_analysis(lattice=lattice, signs=(SchematicSign(1, 2, 3, "line one\nline two"),))

    assert wire.decode_analysis(json.loads(json.dumps(wire.encode_analysis(analysis)))) == analysis


def test_render_requests_keep_the_rgba_json_array_shape() -> None:
    request = RenderRequest(
        width=640,
        height=480,
        projection="perspective",
        sphere_fit=False,
        yaw=45.0,
        pitch=20.0,
        zoom=1.5,
        background=RgbaColor(0.1, 0.2, 0.3, 1.0),
    )

    encoded = wire.encode_render_request(request)
    round_tripped = json.loads(json.dumps(encoded))

    assert round_tripped["background"] == [0.1, 0.2, 0.3, 1.0]
    assert wire.decode_render_request(round_tripped) == request


def test_a_simulation_result_survives_encoding_and_decoding() -> None:
    result = SimulationResult(
        ticks_run=40,
        settled_tick=32,
        input_position=(1, 2, 3),
        input_source="insign",
        last_piston_tick=9,
        block_changes=51,
        piston_events=12,
        redstone_events=24,
        trustworthy=True,
        samples=(SimulationSample(tick=4, x=1, y=2, z=3, powered=True, signal_strength=15),),
        notes=("capture-backed",),
    )

    assert wire.decode_simulation(json.loads(json.dumps(wire.encode_simulation(result)))) == result
