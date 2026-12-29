from squid.core.accounts.domain import PRIVACY_NOTICE_VERSION
from squid.core.i18n import localized_document


def test_the_notice_names_everything_it_is_consent_to() -> None:
    """Check the notice covers each data use while allowing its surrounding wording to change."""
    notice = localized_document("privacy", "en").casefold()

    assert "discord user id" in notice  # what is stored
    assert "minecraft uuid" in notice
    assert "submitting a build publishes it" in notice  # what submitting does
    assert "public catalogue" in notice
    assert "licence" in notice  # deferred to the per-submission choice, but named
    assert "creator page is public" in notice  # what is published about you
    assert "ai provider" in notice  # who else receives it
    assert "off by default" in notice
    assert "delete your account" in notice


def test_the_version_is_an_iso_date() -> None:
    year, month, day = PRIVACY_NOTICE_VERSION.split("-")
    assert (len(year), len(month), len(day)) == (4, 2, 2)
    assert PRIVACY_NOTICE_VERSION.replace("-", "").isdigit()
