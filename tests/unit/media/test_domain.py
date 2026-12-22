import pytest

from squid.core.media.domain import (
    MediaArtifact,
    MediaBatchTotals,
    MediaLimitMeasure,
    MediaLimits,
    VideoEmbed,
)
from squid.core.media.errors import MediaLimitExceededError


def test_batch_violations_use_a_stable_priority() -> None:
    limits = MediaLimits()
    totals = MediaBatchTotals(image_count=11, video_count=4, source_bytes=limits.max_source_bytes + 1)

    violations = limits.batch_violations(totals)

    assert [violation.measure for violation in violations] == [
        MediaLimitMeasure.IMAGE_COUNT,
        MediaLimitMeasure.VIDEO_COUNT,
        MediaLimitMeasure.SOURCE_BYTES,
    ]
    assert [(violation.actual, violation.limit) for violation in violations] == [
        (11, 10),
        (4, 3),
        (limits.max_source_bytes + 1, limits.max_source_bytes),
    ]


def test_limit_error_exposes_every_measure_and_limit_without_attacker_derived_actuals() -> None:
    limits = MediaLimits(max_images=1, max_videos=1)
    violations = limits.batch_violations(MediaBatchTotals(image_count=3, video_count=2))

    error = MediaLimitExceededError(violations)

    assert error.public_context == {
        "reason": "limit_exceeded",
        "violations": [
            {"measure": "image_count", "limit": 1},
            {"measure": "video_count", "limit": 1},
        ],
    }
    assert error.context == {
        "reason": "limit_exceeded",
        "violations": [
            {"measure": "image_count", "actual": 3, "limit": 1},
            {"measure": "video_count", "actual": 2, "limit": 1},
        ],
    }
    assert "actual" not in str(error.public_context)


def test_artifact_digest_must_be_canonical_sha256() -> None:
    with pytest.raises(ValueError, match="SHA-256"):
        MediaArtifact(content_type="image/png", byte_size=1, sha256="ABC", width=1, height=1)


@pytest.mark.parametrize(
    ("url", "player"),
    [
        ("https://youtu.be/8j1c4iGM3yI", "https://www.youtube-nocookie.com/embed/8j1c4iGM3yI"),
        (
            "https://www.youtube.com/watch?v=8j1c4iGM3yI&t=1m30s",
            "https://www.youtube-nocookie.com/embed/8j1c4iGM3yI?start=90",
        ),
        ("https://m.youtube.com/shorts/8j1c4iGM3yI", "https://www.youtube-nocookie.com/embed/8j1c4iGM3yI"),
        ("https://youtu.be/8j1c4iGM3yI?t=75", "https://www.youtube-nocookie.com/embed/8j1c4iGM3yI?start=75"),
    ],
)
def test_youtube_links_become_privacy_enhanced_players(url: str, player: str) -> None:
    embed = VideoEmbed.from_url(url)

    assert embed == VideoEmbed(player, "https://i.ytimg.com/vi/8j1c4iGM3yI/hqdefault.jpg")


@pytest.mark.parametrize(
    ("url", "query"),
    [
        ("https://www.bilibili.com/video/BV1xx411c7mD/?spm_id_from=333", "bvid=BV1xx411c7mD&autoplay=0"),
        ("https://b23.tv/BV1xx411c7mD", "bvid=BV1xx411c7mD&autoplay=0"),
        ("https://m.bilibili.com/video/av170001?p=2&t=75", "aid=170001&autoplay=0&p=2&t=75"),
    ],
)
def test_bilibili_links_become_paused_players(url: str, query: str) -> None:
    assert VideoEmbed.from_url(url) == VideoEmbed(f"https://player.bilibili.com/player.html?{query}")


@pytest.mark.parametrize(
    "url",
    [
        "https://youtube.com.evil.example/watch?v=8j1c4iGM3yI",
        "https://www.youtube.com/watch?v=short",
        "https://www.youtube.com/@channel",
        "javascript://youtu.be/8j1c4iGM3yI",
        "https://www.bilibili.com/video/BVshort",
        "https://b23.tv/a1B2c3D",
        "https://example.com/build.mp4",
    ],
)
def test_other_links_have_no_player(url: str) -> None:
    assert VideoEmbed.from_url(url) is None
