"""Profile field normalization and link validation."""

import pytest

from squid.core.accounts.domain import (
    MAX_DISPLAY_NAME_LENGTH,
    ProfileLink,
    ProfileUpdate,
)
from squid.core.accounts.models import AccountProfile
from squid.core.errors import ValidationError


class TestTextNormalization:
    def test_display_name_is_nfkc_folded_and_trimmed(self) -> None:
        update = ProfileUpdate(display_name="  ﬁsh  ").validated()
        assert update.display_name == "fish"

    def test_overlong_display_name_is_refused(self) -> None:
        with pytest.raises(ValidationError):
            ProfileUpdate(display_name="a" * (MAX_DISPLAY_NAME_LENGTH + 1)).validated()


class TestLinks:
    def test_https_link_survives(self) -> None:
        link = ProfileLink.parse("YouTube", "https://youtube.com/@someone")
        assert link == ProfileLink(label="YouTube", url="https://youtube.com/@someone")

    @pytest.mark.parametrize(
        "url",
        [
            "http://example.com",
            "javascript:alert(1)",
            "data:text/html,<script>",
            "ftp://example.com",
            "https://",
        ],
    )
    def test_non_https_and_hostless_urls_are_refused(self, url: str) -> None:
        with pytest.raises(ValidationError):
            ProfileLink.parse("Site", url)

    def test_credentials_in_the_authority_are_refused(self) -> None:
        with pytest.raises(ValidationError):
            ProfileLink.parse("Site", "https://youtube.com@evil.example/path")


class TestPatchSemantics:
    def test_absent_fields_are_left_alone_and_null_clears(self) -> None:
        profile = AccountProfile(account_id=1, display_name="Kept", bio="Gone")
        applied = ProfileUpdate(bio=None).validated().apply(profile)
        assert applied.display_name == "Kept"
        assert applied.bio is None
