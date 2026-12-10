"""Render tags/references/<pattern>/{closed,open}.schem using the schematic preview renderer."""

import argparse
from pathlib import Path

from squid.core.schematics.application.commands import RenderRequest
from squid.core.schematics.domain.values import VerifiedResourcePack
from squid.core.schematics.infrastructure.nucleation_adapter import render
from squid.core.tags.illustrations import REFERENCE_DIRECTORY


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("resource_pack", type=Path, help="Minecraft resource pack ZIP used for schematic previews")
    args = parser.parse_args()
    pack = VerifiedResourcePack.from_bytes(args.resource_pack.read_bytes())
    request = RenderRequest(width=400, height=400, sphere_fit=True, yaw=15, pitch=10)
    for directory in sorted(REFERENCE_DIRECTORY.iterdir()):
        if directory.is_dir():
            for state in ("closed", "open"):
                source = directory / f"{state}.schem"
                image = render(source.read_bytes(), request=request, resource_pack=pack)
                source.with_suffix(".png").write_bytes(image)


if __name__ == "__main__":
    main()
