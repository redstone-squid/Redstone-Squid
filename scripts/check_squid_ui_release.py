"""Verify that a framework release tag matches every workspace manifest."""

import argparse
import re
import tomllib
from pathlib import Path

from scripts.squid_ui_release import DISTRIBUTIONS, VERSION_PATTERN

TAG_PREFIX = "squid-ui-v"


def main() -> None:
    """Reject a malformed or version-skewed framework release tag."""
    parser = argparse.ArgumentParser()
    parser.add_argument("tag")
    args = parser.parse_args()
    assert args.tag.startswith(TAG_PREFIX), f"release tag must start with {TAG_PREFIX!r}"
    version = args.tag.removeprefix(TAG_PREFIX)
    assert re.fullmatch(VERSION_PATTERN, version), "release tag must name a PEP 440 release or pre-release version"

    for distribution in DISTRIBUTIONS:
        manifest = Path("packages") / distribution / "pyproject.toml"
        project = tomllib.loads(manifest.read_text(encoding="utf-8"))["project"]
        assert project["name"] == distribution
        assert project["version"] == version, f"{distribution} is {project['version']}, tag is {version}"

    print(version)


if __name__ == "__main__":
    main()
