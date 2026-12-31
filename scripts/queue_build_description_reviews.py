"""Queue unresolved build descriptions as questions under Cleanup in the review queues."""

import argparse
import asyncio
import json
from pathlib import Path
from typing import Literal

import asyncpg
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: int = Field(gt=0)
    revision: int = Field(gt=0)
    kind: Literal["volume", "expansion", "volume and expansion"]
    excerpt: str = Field(min_length=1, max_length=1000)
    decision: str = Field(min_length=1, max_length=450)


_REVIEWS = TypeAdapter(list[Review])


async def queue_reviews(path: Path, execute: bool) -> None:
    reviews = _REVIEWS.validate_json(path.read_bytes())
    by_id = {review.id: review for review in reviews}
    if not reviews or len(by_id) != len(reviews):
        msg = "Supply a nonempty review list with one entry per build."
        raise SystemExit(msg)

    connection = await asyncpg.connect(timeout=5, command_timeout=60)
    try:
        async with connection.transaction(readonly=not execute):
            await connection.execute("SET LOCAL lock_timeout = '5s'")
            lock = " FOR UPDATE OF b" if execute else ""
            rows = await connection.fetch(
                """
                SELECT b.id, b.revision, b.width, b.height, b.depth, b.reported_volume,
                       b.reported_volume_approximate, b.description, jsonb_typeof(d.scaling -> 'formulas') = 'object' AS has_expansion
                FROM public.builds AS b LEFT JOIN public.doors AS d ON d.build_id = b.id
                WHERE b.id = ANY($1::bigint[]) AND b.submission_status = 1
                ORDER BY b.id
                """
                + lock,
                list(by_id),
            )
            stale = set(by_id) - {
                row["id"]
                for row in rows
                if row["revision"] == by_id[row["id"]].revision
                and by_id[row["id"]].excerpt in (row["description"] or "")
            }
            if stale:
                msg = f"Builds unavailable or changed since review: {sorted(stale)}"
                raise SystemExit(msg)

            reports = []
            for row in rows:
                review = by_id[row["id"]]
                dimensions = " x ".join(str(row[axis] or "?") for axis in ("width", "height", "depth"))
                volume = row["reported_volume"]
                reported = f"~{volume}" if row["reported_volume_approximate"] else str(volume or "unknown")
                expansion = "present" if row["has_expansion"] else "absent"
                note = (
                    f"Description cleanup · {review.kind} · revision {review.revision}\n"
                    f"Stored: {dimensions}, reported volume {reported}, expansion {expansion}.\n"
                    f"Decision needed: {review.decision}\n\n"
                    f"{review.excerpt}"
                )
                reports.append({"build_id": review.id, "revision": review.revision, "note": note})
            if not execute:
                print(json.dumps(reports, ensure_ascii=False, indent=2))
                return

            inserted = await connection.fetchval(
                """
                WITH queued AS (
                    INSERT INTO public.catalogue_reports (build_id, kind, note, cleanup_revision)
                    SELECT build_id, 'incorrect_data', note, revision
                    FROM jsonb_to_recordset($1::jsonb) AS reviews(build_id bigint, note text, revision bigint)
                    ON CONFLICT (build_id, cleanup_revision) WHERE cleanup_revision IS NOT NULL DO NOTHING
                    RETURNING id
                )
                SELECT count(*) FROM queued
                """,
                json.dumps(reports, ensure_ascii=False),
            )
        print(f"Queued {inserted} reviews. Already queued at this revision: {len(reports) - inserted}.")
    finally:
        await connection.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("review", type=Path, help="JSON array with id, revision, kind, excerpt, and decision fields.")
    parser.add_argument(
        "--execute", action="store_true", help="File the reviewed cases using the PostgreSQL environment."
    )
    args = parser.parse_args()
    asyncio.run(queue_reviews(args.review, args.execute))
