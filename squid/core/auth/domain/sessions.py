"""Opaque web-session and OAuth state values."""

import re
from dataclasses import dataclass
from uuid import UUID

from whenever import Instant

from squid.core.auth.models.sessions import WebSession


@dataclass(frozen=True, slots=True)
class WebSessionIdentity:
    """Identity restored from an active opaque session."""

    session_id: str
    account_id: int
    signed_in_at: Instant
    """When the sign-in that created this session finished; irreversible account changes require it to be recent."""

    title_baseline: tuple[int, ...] | None = None


# Checked in order: Edge and Opera also claim Chrome, Chrome claims Safari, and iOS and Android
# user agents also name macOS and Linux.
_BROWSERS = (
    ("Edge", re.compile(r"\bEdg(?:e|A|iOS)?/")),
    ("Opera", re.compile(r"\bOPR/|\bOpera\b")),
    ("Samsung Internet", re.compile(r"\bSamsungBrowser/")),
    ("Firefox", re.compile(r"\bFirefox/|\bFxiOS/")),
    ("Chrome", re.compile(r"\bChrome/|\bCriOS/")),
    ("Safari", re.compile(r"\bVersion/[\d.]+.*\bSafari/")),
)
_PLATFORMS = (
    ("iOS", re.compile(r"\biPhone\b|\biPad\b|\biPod\b")),
    ("Android", re.compile(r"\bAndroid\b")),
    ("ChromeOS", re.compile(r"\bCrOS\b")),
    ("Windows", re.compile(r"\bWindows\b")),
    ("macOS", re.compile(r"\bMacintosh\b|\bMac OS X\b")),
    ("Linux", re.compile(r"\bLinux\b")),
)


@dataclass(frozen=True, slots=True)
class BrowserSession:
    """One signed-in browser as its owner sees it when deciding what to sign out.

    `browser` and `platform` are product names read from the user agent at sign-in, or
    None when it named neither. They are a hint for recognizing a device, not a proof.
    """

    id: UUID
    current: bool
    """Whether this is the session making the request."""
    signed_in_at: Instant
    last_seen_at: Instant
    """Updated at most once a minute, so it trails the latest request slightly."""
    expires_at: Instant
    browser: str | None
    platform: str | None

    @classmethod
    def from_session(cls, session: WebSession, *, current: bool) -> BrowserSession:
        agent = session.user_agent or ""
        return cls(
            id=session.id,
            current=current,
            signed_in_at=session.created_at,
            last_seen_at=session.last_seen_at,
            expires_at=session.expires_at,
            browser=next((name for name, pattern in _BROWSERS if pattern.search(agent)), None),
            platform=next((name for name, pattern in _PLATFORMS if pattern.search(agent)), None),
        )
