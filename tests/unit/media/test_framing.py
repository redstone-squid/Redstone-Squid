from collections.abc import Callable

from squid.core.media.domain.framing import Box, PreviewFraming, Raster

type Pixel = tuple[int, int, int, int]


def raster(width: int, height: int, paint: Callable[[int, int], Pixel]) -> Raster:
    return Raster(width, height, bytes(c for y in range(height) for x in range(width) for c in paint(x, y)))


def test_a_flat_border_is_trimmed_and_tall_content_is_letterboxed() -> None:
    sample = raster(128, 80, lambda x, y: (200, 30, 30, 255) if 50 <= x < 70 and 10 <= y < 70 else (255, 255, 255, 255))

    framing = PreviewFraming.analyse(1280, 800, sample)

    content = framing.content
    assert 440 <= content.x <= 500
    assert 640 <= content.x + content.width <= 760
    assert 40 <= content.y <= 100
    assert 700 <= content.y + content.height <= 760
    assert not framing.transparent
    assert framing.letterboxed
    assert framing.medium.height == content.height
    assert framing.medium.width == round(content.height * 8 / 5)
    assert framing.medium.x + framing.medium.width / 2 == content.x + content.width / 2
    assert framing.square.width == framing.square.height == content.width


def test_a_transparent_border_is_trimmed_and_stays_transparent() -> None:
    sample = raster(64, 64, lambda x, y: (10, 200, 10, 255) if 16 <= y < 48 else (0, 0, 0, 0))

    framing = PreviewFraming.analyse(64, 64, sample)

    assert framing.transparent
    assert framing.content.y < 16
    assert framing.content.y + framing.content.height > 48


def test_close_ratios_crop_to_the_busiest_part_instead_of_letterboxing() -> None:
    # A gradient has no flat border; the noisy right edge is the only detail.
    def paint(x: int, y: int) -> Pixel:
        return (255 * ((x + y) % 2), 0, 0, 255) if x >= 110 else (x, x, x, 255)

    framing = PreviewFraming.analyse(1280, 720, raster(128, 72, paint))

    assert framing.content == Box(0, 0, 1280, 720)
    assert not framing.letterboxed
    assert framing.medium.width == 1152
    assert framing.medium.x >= 100
    assert framing.square.width == 720
    assert framing.square.x >= 500


def test_a_flat_picture_crops_its_middle() -> None:
    framing = PreviewFraming.analyse(300, 100, raster(30, 10, lambda x, y: (90, 90, 90, 255)))

    assert framing.content == Box(0, 0, 300, 100)
    assert framing.square == Box(100, 0, 100, 100)
