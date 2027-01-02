"""Claim conflicts tell the reviewer who holds the credit and keep the internal account ID in logs."""

from squid.api.errors import _status_for_error
from squid.bot.errors import build_error_notice
from squid.core.accounts.errors import AliasAlreadyClaimedError


def test_a_conflict_names_the_holder_but_not_their_account_id() -> None:
    error = AliasAlreadyClaimedError("Notch", holder_account_id=4242, holder_name="Herobrine")

    assert _status_for_error(error) == 409
    assert error.context["holder_account_id"] == 4242
    for rendered in (build_error_notice(error, "en").detail.resolve(), error.public_detail()):
        assert "Herobrine" in rendered
        assert "4242" not in rendered
    assert error.public_context == {"name": "Notch", "holder_name": "Herobrine"}
