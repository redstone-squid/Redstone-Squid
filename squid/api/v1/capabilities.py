"""Public API capability discovery."""

from litestar import Router, get

from squid.api.capabilities import API_FEATURES, API_VERSION, RENDERER_CAPABILITIES, RENDERER_CONTROLS
from squid.api.contract import ANONYMOUS, contract, transport_only
from squid.api.v1.schemas.capabilities import (
    ApiCapabilities,
    ApiFeatureCapabilities,
    ApiVersionCapabilities,
    ProtocolCapabilities,
    ProtocolInterval,
    RendererCapabilities,
    SanitizationCapabilities,
    UploadCapabilities,
)
from squid.core.builds.form import CURRENT_SUBMISSION_PROTOCOL
from squid.core.media.domain import MediaLimits


@get(
    "/capabilities",
    operation_id="capabilities_get",
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def capabilities() -> ApiCapabilities:
    """Publish independently versioned client compatibility and safety limits."""
    limits = MediaLimits()
    protocol = ProtocolInterval(
        minimum=CURRENT_SUBMISSION_PROTOCOL,
        maximum=CURRENT_SUBMISSION_PROTOCOL,
    )
    return ApiCapabilities(
        api=ApiVersionCapabilities(semantic_version=API_VERSION),
        features=ApiFeatureCapabilities(identifiers=tuple(sorted(API_FEATURES))),
        protocols=ProtocolCapabilities(submission=protocol),
        uploads=UploadCapabilities(
            max_images=limits.max_images,
            max_videos=limits.max_videos,
            max_image_bytes=limits.max_image_bytes,
            max_video_bytes=limits.max_video_bytes,
            max_source_bytes=limits.max_source_bytes,
            max_output_bytes=limits.max_output_bytes,
        ),
        renderer=RendererCapabilities(
            controls=RENDERER_CONTROLS,
            capability_identifiers=RENDERER_CAPABILITIES,
        ),
        sanitization=SanitizationCapabilities(),
    )


router = Router(path="/", tags=["capabilities"], route_handlers=[capabilities])
