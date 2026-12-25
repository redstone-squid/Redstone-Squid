"""The privacy notice, the version that names it, and the receipt that records it."""

from dataclasses import dataclass

from whenever import Instant

from squid.core.i18n import tr

# The notice itself is `squid/locales/<locale>/privacy.md`, shared by HTTP, Discord and the
# website. Bump this and the file's date whenever its meaning changes, so receipts identify the
# text users accepted.
PRIVACY_NOTICE_VERSION = "2026-12-25"

PRIVACY_NOTICE_TITLE = tr(t"accounts-domain-consent-privacy-notice = Privacy notice")


@dataclass(frozen=True, slots=True)
class PrivacyNoticeReceipt:
    """Evidence that an account accepted a particular privacy notice."""

    version: str
    granted_at: Instant

    @classmethod
    def grant_current(cls) -> PrivacyNoticeReceipt:
        """Create a receipt for the currently published privacy notice."""
        return cls(version=PRIVACY_NOTICE_VERSION, granted_at=Instant.now())
