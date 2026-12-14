"""Generate or check the public API and translated labels consumed by the catalogue."""

import argparse
import json

from squid import PROJECT_ROOT
from squid.api.app import create_api_app
from squid.api.openapi import openapi_document
from squid.core.i18n import SUPPORTED_LOCALES, localization_for
from squid.core.vocabulary import VOCABULARY
from squid_i18n import localization_scope


def vocabulary() -> dict[str, dict[str, dict[str, str]]]:
    document = {}
    for locale in ["en", *sorted(SUPPORTED_LOCALES - {"en"})]:
        with localization_scope(localization_for(locale)):
            document[locale] = {
                group: {value: label.resolve() for value, label in labels.items()}
                for group, labels in VOCABULARY.items()
            }
    return document


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("contract", nargs="?", choices=("openapi", "vocabulary"))
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    stale = []
    for name, recipe in (("openapi", "generate-api"), ("vocabulary", "generate-i18n")):
        if args.contract and args.contract != name:
            continue
        path = PROJECT_ROOT / "contracts" / f"{name}.json"
        document = openapi_document(create_api_app()) if name == "openapi" else vocabulary()
        content = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
        if path.exists() and path.read_text(encoding="utf-8") == content:
            continue
        if args.check:
            stale.append(f"contracts/{path.name} is stale. Run just {recipe}.")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
    if stale:
        raise SystemExit("\n".join(stale))


if __name__ == "__main__":
    main()
