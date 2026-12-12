"""Media subprocess cleanup and probe parsing, using Python children without requiring FFmpeg."""

import asyncio
import json
import sys
from collections.abc import AsyncIterator
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from anyio import CancelScope, create_task_group, fail_after, sleep

from squid.core.media.application.commands import MediaProcessingRequest
from squid.core.media.domain.models import MediaKind, MediaLimits, MediaProbe
from squid.core.media.errors import (
    InvalidMediaError,
    MediaFailureReason,
    MediaProcessingTimeoutError,
)
from squid.core.media.infrastructure import FfmpegMediaProcessor, parse_ffprobe_output
from squid.core.media.infrastructure.ffmpeg import _staged_outputs


@pytest.fixture
async def child_processes(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[list[asyncio.subprocess.Process]]:
    """Record real children and reap them even when a lifecycle assertion fails."""
    children: list[asyncio.subprocess.Process] = []
    spawn = asyncio.create_subprocess_exec

    async def record_spawn(*args: str, **kwargs: Any) -> asyncio.subprocess.Process:
        process = await spawn(*args, **kwargs)
        children.append(process)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", record_spawn)
    yield children
    with CancelScope(shield=True):
        for process in children:
            if process.returncode is None:
                process.kill()
            await process.communicate()


async def run_python_tool(script: str, *, timeout_seconds: float = 5) -> bytes:
    return await FfmpegMediaProcessor()._run(
        sys.executable,
        ("-c", script),
        operation="test_tool",
        timeout_seconds=timeout_seconds,
        max_file_bytes=1024 * 1024,
        capture_stdout=True,
    )


async def test_tool_timeout_reaps_child_before_reporting_failure(
    child_processes: list[asyncio.subprocess.Process],
) -> None:
    with pytest.raises(MediaProcessingTimeoutError) as raised:
        await run_python_tool("import time; time.sleep(60)", timeout_seconds=0.05)

    assert raised.value.context["operation"] == "test_tool"
    (child,) = child_processes
    assert child.returncode is not None


def test_ffprobe_json_is_normalized_without_float_rounding() -> None:
    data = json.dumps(
        {
            "streams": [
                {
                    "index": 0,
                    "codec_type": "video",
                    "codec_name": "h264",
                    "width": 1920,
                    "height": 1080,
                    "avg_frame_rate": "30000/1001",
                    "r_frame_rate": "30000/1001",
                    "duration": "1.0001",
                    "nb_frames": "30",
                },
                {"index": 1, "codec_type": "audio", "codec_name": "aac"},
            ],
            "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "2.0"},
        }
    ).encode()

    probe = parse_ffprobe_output(data)

    assert (probe.frame_rate_numerator, probe.frame_rate_denominator) == (30_000, 1_001)
    assert probe.duration_milliseconds == 1_001
    assert probe.frame_count == 30
    assert probe.audio_codec == "aac"
    assert probe.container_names[:2] == ("mov", "mp4")


@pytest.mark.parametrize("data", [b"not-json", b"{}", b'{"streams": []}'])
def test_malformed_probe_output_has_one_stable_reason(data: bytes) -> None:
    with pytest.raises(InvalidMediaError) as raised:
        parse_ffprobe_output(data)

    assert raised.value.reason is MediaFailureReason.PROBE_INVALID
    assert raised.value.public_context == {"reason": "probe_invalid"}


async def test_cancelled_processing_removes_every_staged_output(
    tmp_path: Path, child_processes: list[asyncio.subprocess.Process]
) -> None:
    ready = tmp_path / "poster-started"
    executable = tmp_path / "ffmpeg"
    executable.write_text(
        f"""#!{sys.executable}
import sys
import time
from pathlib import Path
Path(sys.argv[-1]).write_bytes(b'partial poster')
Path({str(ready)!r}).touch()
time.sleep(60)
"""
    )
    executable.chmod(0o755)
    processor = FfmpegMediaProcessor(ffmpeg=str(executable))
    job = tmp_path / "job"
    job.mkdir()
    request = MediaProcessingRequest(
        kind=MediaKind.VIDEO,
        source_path=job / "source",
        output_path=job / "output",
        poster_path=job / "poster",
    )
    probe = MediaProbe(
        container_names=("matroska",),
        video_codec="png",
        width=1,
        height=1,
        frame_rate_numerator=1,
        frame_rate_denominator=1,
        duration_milliseconds=1000,
    )

    request.source_path.write_bytes(b"video")
    process = partial(processor.process, request, probe=probe, source_bytes=5, limits=MediaLimits())
    with fail_after(5):
        async with create_task_group() as tasks:
            tasks.start_soon(process)
            while not ready.exists():
                await sleep(0.001)
            assert len(list(job.glob(".processing-*"))) == 2
            tasks.cancel_scope.cancel()

    (child,) = child_processes
    assert child.returncode is not None
    assert list(job.iterdir()) == [request.source_path]


def test_failed_output_publication_rolls_back_only_owned_files(tmp_path: Path) -> None:
    output = tmp_path / "output.mp4"
    poster = tmp_path / "poster.jpg"

    def publish() -> None:
        with _staged_outputs((output, ".mp4"), (poster, ".jpg")) as staged:
            for temporary in staged:
                temporary.write_bytes(b"normalized")
            # Another writer can claim the destination during processing.
            poster.write_bytes(b"other writer")

    with pytest.raises(InvalidMediaError):
        publish()

    assert not output.exists()
    assert poster.read_bytes() == b"other writer"
    assert list(tmp_path.iterdir()) == [poster]
