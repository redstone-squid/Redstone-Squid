import shutil
import subprocess
from pathlib import Path

import pytest

from squid.core.media.application import MediaProcessingRequest, MediaProcessingService
from squid.core.media.domain import MediaKind, MediaProcessingAction
from squid.core.media.errors import InvalidMediaError, MediaFailureReason
from squid.core.media.infrastructure import FfmpegMediaProcessor

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(FFMPEG is None or FFPROBE is None, reason="requires ffmpeg and ffprobe")


async def test_existing_destination_is_never_overwritten(tmp_path: Path) -> None:
    source = tmp_path / "source.gif"
    source.write_bytes(
        bytes.fromhex("47494638396101000100800000000000ffffff21f90400000000002c00000000010001000002024401003b")
    )
    output = tmp_path / "normalized.png"
    output.write_bytes(b"keep-me")
    service = MediaProcessingService(FfmpegMediaProcessor())

    with pytest.raises(InvalidMediaError) as raised:
        await service.process(MediaProcessingRequest(kind=MediaKind.IMAGE, source_path=source, output_path=output))

    assert raised.value.reason is MediaFailureReason.OUTPUT_EXISTS
    assert output.read_bytes() == b"keep-me"


async def test_video_preserves_original_bytes_and_audio(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.mp4"
    _generate_video(source)
    output = tmp_path / "normalized.mp4"
    poster = tmp_path / "poster.jpg"
    service = MediaProcessingService(FfmpegMediaProcessor())

    result = await service.process(
        MediaProcessingRequest(
            kind=MediaKind.VIDEO,
            source_path=source,
            output_path=output,
            poster_path=poster,
        )
    )

    report = result.report
    assert report.output_probe.video_codec == "h264"
    assert report.output_probe.audio_codec == "aac"
    assert (report.output_probe.width, report.output_probe.height) == (320, 180)
    assert (report.output_probe.frame_rate_numerator, report.output_probe.frame_rate_denominator) == (24, 1)
    assert report.poster is not None
    assert poster.read_bytes().startswith(b"\xff\xd8")
    assert MediaProcessingAction.AUDIO_PRESERVED in report.actions

    assert FFPROBE is not None
    metadata = subprocess.run(
        [
            FFPROBE,
            "-v",
            "error",
            "-show_entries",
            "format_tags:stream_tags",
            "-of",
            "json",
            str(output),
        ],
        check=True,
        capture_output=True,
    ).stdout
    assert b"private-marker" in metadata
    assert output.read_bytes() == source.read_bytes()


def _generate_video(destination: Path) -> None:
    assert FFMPEG is not None
    encoders = subprocess.run(
        [FFMPEG, "-hide_banner", "-encoders"],
        check=True,
        capture_output=True,
        text=True,
    )
    if "libx264" not in encoders.stdout:
        pytest.skip("ffmpeg lacks the libx264 encoder")
    process = subprocess.run(
        [
            FFMPEG,
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:rate=24",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000",
            "-t",
            "1",
            "-shortest",
            "-metadata",
            "comment=private-marker",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(destination),
        ],
        check=False,
        capture_output=True,
    )
    if process.returncode != 0:
        pytest.skip("local ffmpeg could not generate the integration fixture")


@pytest.mark.parametrize("extension", ["png", "gif"])
async def test_raster_originals_preserve_bytes_and_animation(tmp_path: Path, extension: str) -> None:
    source = tmp_path / f"source.{extension}"
    subprocess.run(
        [
            FFMPEG or "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=32x24:rate=4",
            "-frames:v",
            "4" if extension == "gif" else "1",
            str(source),
        ],
        check=True,
        capture_output=True,
    )
    result = await MediaProcessingService(FfmpegMediaProcessor()).process(
        MediaProcessingRequest(kind=MediaKind.IMAGE, source_path=source, output_path=tmp_path / "output")
    )
    assert result.output_path.read_bytes() == source.read_bytes()
    assert result.report.actions == ()
    assert result.report.output.content_type == {"jpg": "image/jpeg"}.get(extension, f"image/{extension}")


async def test_unsupported_images_are_rejected_without_conversion(tmp_path: Path) -> None:
    source = tmp_path / "source.ppm"
    source.write_bytes(b"P6\n1 1\n255\n\xff\x00\x00")
    output = tmp_path / "output"
    with pytest.raises(InvalidMediaError) as raised:
        await MediaProcessingService(FfmpegMediaProcessor()).process(
            MediaProcessingRequest(kind=MediaKind.IMAGE, source_path=source, output_path=output)
        )
    assert raised.value.reason is MediaFailureReason.FORMAT_UNSUPPORTED
    assert not output.exists()
