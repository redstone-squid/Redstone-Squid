"""Runtime policy validation at the settings boundary."""

import pytest
from pydantic import ValidationError

from squid.core.settings.domain.runtime import RuntimeSettings


@pytest.mark.parametrize(
    "changes",
    [
        {"welcome_forward_chance": -0.1},
        {"build_vote_pass_threshold": 0},
        {"notification_retention_days": 0},
        {"unknown_setting": True},
    ],
)
def test_invalid_runtime_settings_are_rejected(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        RuntimeSettings.model_validate(changes)
