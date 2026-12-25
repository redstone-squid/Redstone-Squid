"""Where a picture's previews look: its content inside any flat border, and the busiest part of it."""

import math
from dataclasses import dataclass
from fractions import Fraction
from itertools import accumulate

SAMPLE_SIZE = 128
"""The long edge of the downscaled copy `PreviewFraming.analyse` reads."""

PREVIEW_RATIO = Fraction(8, 5)
"""The shape of the website's build preview frame, which medium previews and schematic renders fill.

The website sizes the frame with `PREVIEW_FRAME` in `web/src/features/catalogue/builds/preview-frame.ts`;
change both together. Stored previews and renders keep the old shape until they are regenerated:
raise `PREVIEW_VERSION` and re-queue schematic renders in a migration.
"""

# A medium preview crops content whose ratio is within this factor of `PREVIEW_RATIO`, losing at
# most a sixth of it; anything further is letterboxed, since cropping would cut into the build.
_CROP_TOLERANCE = 1.2
# Channel distance within which a pixel matches the border colour, loose enough for JPEG noise.
_BORDER_TOLERANCE = 32
# The fraction of the content's long edge kept as margin, so a trimmed build does not touch the frame.
_MARGIN = 0.04


@dataclass(frozen=True, slots=True)
class Box:
    """A rectangle in source pixels. A letterboxed region may extend past the source."""

    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class Raster:
    """Straight RGBA pixels, row by row."""

    width: int
    height: int
    pixels: bytes


@dataclass(frozen=True, slots=True)
class PreviewFraming:
    """The source regions a picture's square and medium previews show.

    `content` drops a border of one flat colour or transparency, such as the empty space around
    a render. The square crops the busiest part of the content, judged by edges and saturation.
    The medium region has the `PREVIEW_RATIO` ratio: it crops the content the same way when the
    content is already close to that ratio, and otherwise encloses it to be letterboxed.
    """

    content: Box
    square: Box
    medium: Box
    transparent: bool
    """Whether the border is transparent, so letterboxing should stay transparent too."""

    @property
    def letterboxed(self) -> bool:
        return self.medium.width > self.content.width or self.medium.height > self.content.height

    @classmethod
    def analyse(cls, width: int, height: int, sample: Raster) -> PreviewFraming:
        """Frame a `width` by `height` source from `sample`, a copy downscaled to fit `SAMPLE_SIZE`."""
        analysis = _Analysis(sample)
        left, top, right, bottom = analysis.content()
        scale_x, scale_y = width / sample.width, height / sample.height
        x, y = math.floor(left * scale_x), math.floor(top * scale_y)
        content = Box(x, y, min(width, math.ceil(right * scale_x)) - x, min(height, math.ceil(bottom * scale_y)) - y)

        def crop(ratio: Fraction) -> Box:
            """The busiest `ratio` window spanning the content's short axis."""
            if content.width > content.height * ratio:
                size = max(1, min(content.width, round(content.height * ratio)))
                offset = analysis.busiest((left, right), (top, bottom), size / scale_x, columns=True)
                x = min(content.x + round(offset * scale_x), content.x + content.width - size)
                return Box(x, content.y, size, content.height)
            size = max(1, min(content.height, round(content.width / ratio)))
            offset = analysis.busiest((top, bottom), (left, right), size / scale_y, columns=False)
            y = min(content.y + round(offset * scale_y), content.y + content.height - size)
            return Box(content.x, y, content.width, size)

        mismatch = Fraction(content.width, content.height) / PREVIEW_RATIO
        if 1 / _CROP_TOLERANCE <= mismatch <= _CROP_TOLERANCE:
            medium = crop(PREVIEW_RATIO)
        elif mismatch > 1:
            band = round(content.width / PREVIEW_RATIO)
            medium = Box(content.x, content.y - (band - content.height) // 2, content.width, band)
        else:
            band = round(content.height * PREVIEW_RATIO)
            medium = Box(content.x - (band - content.width) // 2, content.y, band, content.height)
        return cls(content, crop(Fraction(1)), medium, analysis.transparent)


class _Analysis:
    """Border detection and per-pixel interest over a downscaled sample."""

    def __init__(self, sample: Raster) -> None:
        self.width, self.height = sample.width, sample.height
        px = sample.pixels
        corners = [
            px[i : i + 4]
            for i in (0, (self.width - 1) * 4, (self.height - 1) * self.width * 4, (self.width * self.height - 1) * 4)
        ]
        count = self.width * self.height
        self.transparent = all(c[3] < 16 for c in corners)
        self.inside = [True] * count
        if self.transparent:
            self.inside = [px[i * 4 + 3] >= 16 for i in range(count)]
        # Four opaque corners of about the same colour make a flat border.
        elif all(c[3] >= 240 for c in corners) and all(
            max(abs(c[i] - corners[0][i]) for c in corners) <= _BORDER_TOLERANCE // 2 for i in range(3)
        ):
            r, g, b = (sum(c[i] for c in corners) // 4 for i in range(3))
            self.inside = [
                max(abs(px[i * 4] - r), abs(px[i * 4 + 1] - g), abs(px[i * 4 + 2] - b)) > _BORDER_TOLERANCE
                for i in range(count)
            ]
        luma = [(px[i] * 299 + px[i + 1] * 587 + px[i + 2] * 114) // 1000 for i in range(0, count * 4, 4)]
        self.interest = [0] * count
        for i in range(count):
            if not self.inside[i]:
                continue
            x = i % self.width
            here = luma[i]
            edge = (abs(here - luma[i + 1]) if x + 1 < self.width else 0) + (
                abs(here - luma[i + self.width]) if i + self.width < count else 0
            )
            rgb = px[i * 4 : i * 4 + 3]
            self.interest[i] = edge + (max(rgb) - min(rgb)) // 4

    def content(self) -> tuple[int, int, int, int]:
        """The left, top, right and bottom sample edges of the content, with a margin."""
        # A line needs a few content pixels, so JPEG specks and stray marks do not stop the trim.
        rows = [
            y
            for y in range(self.height)
            if sum(self.inside[y * self.width : (y + 1) * self.width]) >= max(1, self.width // 64)
        ]
        columns = [x for x in range(self.width) if sum(self.inside[x :: self.width]) >= max(1, self.height // 64)]
        if not rows or not columns:
            return 0, 0, self.width, self.height
        left, top, right, bottom = columns[0], rows[0], columns[-1] + 1, rows[-1] + 1
        margin = max(1, round(max(right - left, bottom - top) * _MARGIN))
        return (
            max(0, left - margin),
            max(0, top - margin),
            min(self.width, right + margin),
            min(self.height, bottom + margin),
        )

    def busiest(self, span: tuple[int, int], across: tuple[int, int], length: float, *, columns: bool) -> int:
        """The offset into `span` of the most interesting window of `length` sample pixels.

        Columns (or rows) are summed over `across`. Close scores favour the centre, so a flat
        picture crops its middle.
        """
        start, end = span
        if columns:
            profile = [sum(self.interest[y * self.width + x] for y in range(*across)) for x in range(start, end)]
        else:
            profile = [
                sum(self.interest[y * self.width + across[0] : y * self.width + across[1]]) for y in range(start, end)
            ]
        window = min(len(profile), max(1, round(length)))
        sums = [0, *accumulate(profile)]
        last = len(profile) - window
        if last <= 0:
            return 0
        middle = last / 2
        return max(
            range(last + 1),
            key=lambda offset: (
                (sums[offset + window] - sums[offset]) * (1 - 0.2 * abs(offset - middle) / middle),
                -abs(offset - middle),
            ),
        )
