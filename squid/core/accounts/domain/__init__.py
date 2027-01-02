"""Public account domain API: one account, many identities."""

from squid.core.accounts.domain.models import (
    ACCOUNT_PROOF_MAX_AGE_SECONDS,
    MERGE_CODE_BYTES,
    MERGE_TICKET_TTL_SECONDS,
    AccountMerge,
    ClaimStatus,
    CreditRetention,
    IdentityDetails,
    IdentityProvider,
    IdentityRefresh,
    LinkPreview,
    LinkReservation,
    MergePreview,
    RecentAccountProof,
    VerificationCode,
)
from squid.core.accounts.domain.privacy import (
    PRIVACY_NOTICE_TITLE,
    PRIVACY_NOTICE_VERSION,
    PrivacyNoticeReceipt,
)

__all__ = [
    "ACCOUNT_PROOF_MAX_AGE_SECONDS",
    "MERGE_CODE_BYTES",
    "MERGE_TICKET_TTL_SECONDS",
    "PRIVACY_NOTICE_TITLE",
    "PRIVACY_NOTICE_VERSION",
    "AccountMerge",
    "ClaimStatus",
    "CreditRetention",
    "IdentityDetails",
    "IdentityProvider",
    "IdentityRefresh",
    "LinkPreview",
    "LinkReservation",
    "MergePreview",
    "PrivacyNoticeReceipt",
    "RecentAccountProof",
    "VerificationCode",
]
