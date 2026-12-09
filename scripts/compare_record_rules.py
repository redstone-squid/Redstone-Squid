"""Capture a baseline checkout's smallest-door standings and replay them in a proposed checkout."""

import argparse
import asyncio
from contextlib import AsyncExitStack
from pathlib import Path

from pydantic import TypeAdapter

from squid.bootstrap import Infrastructure
from squid.config import load_worker_process_config
from squid.core.actors import ActingContext
from squid.core.persistence.engine import DatabaseEngine
from squid.core.records.application.computation.calculator import RecordCalculator
from squid.core.records.application.computation.rules_review import RulesReview, StandingChange
from squid.core.records.domain import BuildKind


async def capture() -> RulesReview:
    config = load_worker_process_config().runtime
    async with AsyncExitStack() as stack:
        db = DatabaseEngine(config.database)
        stack.push_async_callback(db.close)
        services = Infrastructure(db, config, stack).open(ActingContext.worker("record-rules-review"))
        calculator = services.records.computation
        inputs = await calculator.capture_snapshot(BuildKind.DOOR)
        return RulesReview.capture(inputs, calculator)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("capture", "compare"))
    parser.add_argument("baseline", type=Path, help="JSON file containing the frozen catalogue and baseline standings")
    args = parser.parse_args()
    if args.command == "capture":
        review = asyncio.run(capture())
        args.baseline.write_text(review.model_dump_json(), encoding="utf-8")
        print(f"Captured {len(review.snapshot.sources)} doors and {len(review.baseline)} standings.")
    else:
        review = RulesReview.model_validate_json(args.baseline.read_bytes())
        changes = review.changes(RecordCalculator())
        print(TypeAdapter(tuple[StandingChange, ...]).dump_json(changes, indent=2).decode())


if __name__ == "__main__":
    main()
