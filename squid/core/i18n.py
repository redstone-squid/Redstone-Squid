"""Negotiate application locales and load immutable Fluent resource and Markdown snapshots."""

from functools import cache, lru_cache
from pathlib import Path

from babel import Locale, UnknownLocaleError

from squid import PACKAGE_ROOT
from squid_i18n import Localization
from squid_i18n import tr as tr
from squid_i18n.runtime import compile_catalog

DEFAULT_LOCALE = "en"
SUPPORTED_LOCALES = frozenset({"en", "zh-CN"})


def locales_dir() -> Path:
    """Return the application's shipped Fluent catalogs."""
    return PACKAGE_ROOT / "locales"


@cache
def _resources(locale: str) -> tuple[str, ...]:
    return tuple(path.read_text() for path in sorted((locales_dir() / locale).glob("*.ftl")))


def localized_document(name: str, locale: str | None) -> str:
    """Return the body of `locales/<locale>/<name>.md`, in English when the locale has no copy.

    The website renders the same files, so their front matter is dropped here.
    """
    return _document_body(name, negotiate_locale(locale))


@cache
def _document_body(name: str, locale: str) -> str:
    path = locales_dir() / locale / f"{name}.md"
    if not path.exists():
        path = locales_dir() / DEFAULT_LOCALE / f"{name}.md"
    text = path.read_text()
    if text.startswith("---\n"):
        _, end, body = text.partition("\n---\n")
        if end:
            return body.strip()
    return text.strip()


def preload_localizations() -> None:
    """Compile the shipped catalogs before the first reader needs them."""
    for locale in SUPPORTED_LOCALES:
        compile_catalog(locale, _resources(locale))


def localization_for(locale: str | None, *fallbacks: str | None) -> Localization:
    """Build a reader's catalog snapshot with the application's English fallback."""
    return _snapshot(negotiate_locale(locale, *fallbacks))


@cache
def _snapshot(resolved: str) -> Localization:
    return Localization(resolved, _resources(resolved), _resources("en"))


_SUPPORTED = tuple((tag, Locale.parse(tag, sep="-")) for tag in sorted(SUPPORTED_LOCALES))


# Request headers can contain arbitrary tags. Retain only recent matches.
@lru_cache(maxsize=256)
def _match(tag: str) -> str | None:
    try:
        candidate = Locale.parse(tag, sep="-")
    except UnknownLocaleError, ValueError:
        return None

    language = None
    for supported, locale in _SUPPORTED:
        if candidate == locale:
            return supported
        if language is None and candidate.language == locale.language:
            language = supported
    return language


def negotiate_locale(*requested: str | None) -> str:
    """Try each preference in order, matching its language before moving to the next."""
    for tag in requested:
        if tag and (supported := _match(tag)) is not None:
            return supported
    return DEFAULT_LOCALE
