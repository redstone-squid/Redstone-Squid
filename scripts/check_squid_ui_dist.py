"""Validate the contents and metadata of a built Squid UI release set."""

import argparse
import email
import re
import tarfile
import zipfile
from pathlib import Path

from scripts.squid_ui_release import DISTRIBUTIONS, current_version


def _requirement_name_and_specifier(raw: str) -> tuple[str, str]:
    requirement = raw.partition(";")[0].strip()
    match = re.fullmatch(r"([A-Za-z0-9._-]+)(?:\[[^]]+\])?(.*)", requirement)
    assert match is not None, f"could not parse requirement {raw!r}"
    name = re.sub(r"[-_.]+", "-", match.group(1)).lower()
    return name, match.group(2).strip()


def _validate_wheel(path: Path, distribution: str, package: str, version: str, *, pypi: bool) -> None:
    with zipfile.ZipFile(path) as wheel:
        members = wheel.namelist()
        metadata_names = [name for name in members if name.endswith(".dist-info/METADATA")]
        assert len(metadata_names) == 1, f"{path.name}: expected one METADATA file"
        metadata = email.message_from_bytes(wheel.read(metadata_names[0]))
        assert metadata["Name"] == distribution
        assert metadata["Version"] == version
        assert metadata["License-Expression"] == "MIT"
        assert metadata["Requires-Python"] == ">=3.14"
        assert metadata.get_all("License-File") == ["LICENSE"]
        assert f"{package}/py.typed" in members
        assert f"{package}/__init__.py" in members
        if package.startswith("squid_ui/ext/"):
            assert "squid_ui/__init__.py" not in members
            assert "squid_ui/ext/__init__.py" not in members
            assert all(
                name.startswith(f"{package}/") or ".dist-info/" in name for name in members if not name.endswith("/")
            )
        assert any(name.endswith(".dist-info/licenses/LICENSE") for name in members)
        for raw_requirement in metadata.get_all("Requires-Dist", []):
            name, specifier = _requirement_name_and_specifier(raw_requirement)
            if pypi and specifier.startswith("@"):
                message = (
                    f"{distribution} declares a direct URL requirement: {raw_requirement}. "
                    "PyPI requires a dependency published on a package index. "
                    "Replace the URL with a published version before tagging a release."
                )
                raise SystemExit(message)
            if name in DISTRIBUTIONS:
                assert specifier == f"=={version}"


def _validate_sdist(path: Path, distribution: str, package: str, version: str) -> None:
    prefix = f"{distribution.replace('-', '_')}-{version}"
    with tarfile.open(path, "r:gz") as sdist:
        members = {member.name for member in sdist.getmembers()}
    for required in ("LICENSE", "README.md", "pyproject.toml", f"src/{package}/py.typed"):
        assert f"{prefix}/{required}" in members, f"{path.name}: missing {required}"


def main() -> None:
    """Check that one complete, internally compatible release set was built."""
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("version", nargs="?", help="expected version (defaults to the workspace version)")
    parser.add_argument("--pypi", action="store_true", help="reject direct URL dependencies before publishing")
    args = parser.parse_args()
    version = args.version or current_version()
    expected_files: set[str] = set()
    for distribution, package in DISTRIBUTIONS.items():
        artifact_name = distribution.replace("-", "_")
        wheel_name = f"{artifact_name}-{version}-py3-none-any.whl"
        sdist_name = f"{artifact_name}-{version}.tar.gz"
        expected_files.update({wheel_name, sdist_name})
        _validate_wheel(args.directory / wheel_name, distribution, package, version, pypi=args.pypi)
        _validate_sdist(args.directory / sdist_name, distribution, package, version)

    actual_files = {path.name for path in args.directory.iterdir() if path.name != ".gitignore"}
    assert actual_files == expected_files


if __name__ == "__main__":
    main()
