"""Compare door detection with the catalogue, using the public schematics of a running instance.

Run it before and after upgrading Nucleation or changing the detector. Unit tests use small
synthetic hallways and have missed regressions that real doors show. Files are kept in the
given directory, so later runs compare the same doors.

    uv run python -m scripts.benchmarks.door_detection /tmp/doors
"""

import argparse
import json
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import httpx

from squid.core.errors import SquidError
from squid.core.schematics.domain.models import SchematicFormat
from squid.core.schematics.infrastructure.nucleation_adapter import detect_door

PAGE_SIZE = 50
REQUEST_INTERVAL = 0.3


def download(directory: Path, base_url: str) -> None:
    """Save each public door's details and primary schematic, skipping those already saved."""
    directory.mkdir(parents=True, exist_ok=True)
    with httpx.Client(base_url=base_url, timeout=30, headers={"User-Agent": "door-detection-benchmark"}) as client:

        def get(path: str, **params: str | int) -> httpx.Response:
            time.sleep(REQUEST_INTERVAL)
            return client.get(path, params=params or None).raise_for_status()

        offset, total = 0, 1
        while offset < total:
            page = get(
                "/v1/builds", has="schematic", category="Door", sort="id", page_size=PAGE_SIZE, offset=offset
            ).json()
            offset, total = offset + PAGE_SIZE, page["total"]
            for item in page["items"]:
                details = directory / f"{item['id']}.json"
                if details.exists():
                    continue
                build = get(f"/v1/builds/{item['id']}").json()
                url = build["schematics"]["primary"].get("download_url")
                if url is None:
                    continue
                details.with_suffix(".schematic").write_bytes(get(url).content)
                details.write_text(json.dumps(build))


def check(details: Path) -> tuple[str, str]:
    """Return the outcome of one door and a line describing it."""
    build: dict[str, Any] = json.loads(details.read_text())
    door = build["details"]
    size = door["door_dimensions"] or {}
    expected = (size.get("width"), size.get("height"))
    source_format = SchematicFormat(build["schematics"]["primary"]["format"])
    try:
        found = detect_door(details.with_suffix(".schematic").read_bytes(), source_format=source_format)
    except SquidError as error:
        return "refused", f"{build['id']}: {error.context.get('engine_error', error)}"
    if not found.candidates:
        return found.reason, f"{build['id']}: {found.reason}"

    sizes = set[tuple[int, int]]().union(*(hall.opening_sizes for hall in found.candidates))
    patterns = sorted({match.pattern_keys for hall in found.candidates for match in hall.patterns})
    method = "framed" if all(hall.framed for hall in found.candidates) else "frameless"
    verdict = "unclear" if len(sizes) > 1 else "right" if sizes == {expected} else "wrong"
    times = (found.cycle.opening_time, found.cycle.closing_time) if found.cycle else (None, None)
    return f"{method}, size {verdict}", (
        f"{build['id']}: {method} {sorted(sizes)}, catalogue {expected}; "
        f"patterns {patterns}, catalogue {door['patterns']}; "
        f"times {times}, catalogue {(build['opening_time'], build['closing_time'])}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("directory", type=Path, help="where to keep the downloaded doors")
    parser.add_argument("--url", default="https://redstonesquid.com", help="instance to download from")
    parser.add_argument("--offline", action="store_true", help="use only the doors already downloaded")
    parser.add_argument("--workers", type=int, default=4)
    arguments = parser.parse_args()
    if not arguments.offline:
        download(arguments.directory, arguments.url)
    doors = sorted(arguments.directory.glob("*.json"), key=lambda path: int(path.stem))
    outcomes = Counter[str]()
    with ProcessPoolExecutor(arguments.workers) as pool:
        for outcome, line in pool.map(check, doors):
            outcomes[outcome] += 1
            print(line)
    print(f"\n{len(doors)} doors")
    for outcome, count in outcomes.most_common():
        print(f"{count:4}  {outcome}")


if __name__ == "__main__":
    main()
