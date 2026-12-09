"""Serve the published reference schematic renders."""

from typing import Literal

from litestar import get
from litestar.openapi.datastructures import ResponseSpec
from litestar.params import FromPath
from litestar.response import File

from squid.api.contract import ANONYMOUS, contract, transport_only
from squid.api.errors import responses
from squid.core.errors import NotFoundError
from squid.core.tags.illustrations import ILLUSTRATED_PATTERNS, REFERENCE_DIRECTORY


@get(
    "/illustrations/{pattern:str}/{door_state:str}",
    responses={
        **responses(404, 422),
        200: ResponseSpec(data_container=bytes, media_type="image/png", generate_examples=False),
    },
    media_type="image/png",
    operation_id="tags_illustration",
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def illustration_image(pattern: FromPath[str], door_state: FromPath[Literal["closed", "open"]]) -> File:
    """Return one state of a reference pattern as a PNG."""
    if pattern not in ILLUSTRATED_PATTERNS:
        raise NotFoundError
    return File(
        REFERENCE_DIRECTORY / pattern / f"{door_state}.png",
        media_type="image/png",
        content_disposition_type="inline",
        headers={"Cache-Control": "public, max-age=300"},
    )
