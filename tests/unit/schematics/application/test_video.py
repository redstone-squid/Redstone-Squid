"""Video recipes reject requests beyond the worker's finite render budget."""

import pytest
from pydantic import ValidationError

from squid.api.v1.schemas.schematics import VideoCreateRequest
from squid.core.schematics.application.video import VideoInteraction, VideoRenderRequest
from squid.core.schematics.infrastructure.wire import decode_video_request


@pytest.mark.parametrize(
    "overrides",
    [{"width": 641}, {"duration_ticks": 201}, {"yaw": float("nan")}, {"interactions": [{"tick": 5}, {"tick": 4}]}],
)
def test_invalid_video_recipes_are_rejected(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        decode_video_request(overrides)


def test_video_wire_round_trip_preserves_interaction_order() -> None:
    request = VideoRenderRequest(
        interactions=(
            VideoInteraction(tick=20, position=(1, 2, 3)),
            VideoInteraction(tick=20, position=(4, 5, 6)),
            VideoInteraction(tick=80),
        )
    )
    assert decode_video_request(request.model_dump(mode="json")) == request


def test_public_recipe_rejects_out_of_range_interactions() -> None:
    with pytest.raises(ValidationError):
        VideoCreateRequest.model_validate({"duration_ticks": 5})
