"""Analyze stored schematics again after an engine or reader upgrade.

Files go through the running worker's job queue one at a time, so uploads keep their turn.
Each file is saved before the next starts. Interrupt the command and run it again to continue.
"""

import argparse
import asyncio
import sys

from squid.bootstrap import create_worker_runtime
from squid.config import load_or_exit, load_worker_process_config
from squid.core.errors import SquidError
from squid.core.worker_context import worker_execution


async def _main(*, dry_run: bool) -> int:
    config = load_or_exit(load_worker_process_config)
    async with create_worker_runtime(config.runtime) as runtime:
        with worker_execution("schematic-reanalysis") as context:
            schematics = runtime.open(context).schematics
            try:
                files = await schematics.outdated_files()
            except SquidError as error:
                print(
                    f"Could not ask the worker for its version. Is it running? {error.backend_detail()}",
                    file=sys.stderr,
                )
                return 1
            attachments = sum(len(file.build_ids) for file in files)
            print(f"{len(files)} files on {attachments} builds need a new analysis.", flush=True)
            if dry_run:
                return 0

            updated = 0
            failures: list[str] = []
            for position, file in enumerate(files, start=1):
                builds = ", ".join(f"#{build_id}" for build_id in sorted(file.build_ids))
                label = f"{file.sha256} ({file.source_format}, build {builds})"
                try:
                    count = await schematics.reanalyze(file)
                except Exception as error:
                    # Any file can break in its own way, and the rest should still be analyzed.
                    reason = error.backend_detail() if isinstance(error, SquidError) else repr(error)
                    failures.append(label)
                    print(f"[{position}/{len(files)}] FAILED {label}: {reason}", flush=True)
                else:
                    updated += count
                    outcome = "updated" if count else "no longer needed"
                    print(f"[{position}/{len(files)}] {outcome} {label}", flush=True)

    print(f"Analyzed {len(files) - len(failures)} files and updated {updated} builds. {len(failures)} files failed.")
    for failure in failures:
        print(f"  {failure}")
    return 1 if failures else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="count the outdated files without analyzing them")
    arguments = parser.parse_args()
    try:
        raise SystemExit(asyncio.run(_main(dry_run=arguments.dry_run)))
    except KeyboardInterrupt:
        print("Interrupted. Run the command again to continue.", file=sys.stderr)
        raise SystemExit(130) from None
