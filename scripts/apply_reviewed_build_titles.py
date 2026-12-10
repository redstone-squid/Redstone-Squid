"""Preview or apply the proposed titles in a reviewed build-title CSV."""

import argparse
import asyncio
import csv
import json
from pathlib import Path
from typing import TypedDict
from uuid import uuid4

import asyncpg

PLAN = """
    SELECT *
    FROM jsonb_to_recordset($1::jsonb) AS p(
        id bigint, revision bigint, status integer, old_title text, new_title text
    )
"""
ELIGIBLE = f"""
    WITH plan AS ({PLAN})
    SELECT b.id
    FROM plan AS p
    JOIN public.builds AS b USING (id)
    WHERE b.revision = p.revision AND b.submission_status = p.status
      AND b.display_name = p.old_title
      AND (b.lock_token IS NULL OR b.lock_expires_at <= now())
    ORDER BY b.id
"""
UPDATE = f"""
    WITH plan AS ({PLAN})
    UPDATE public.builds AS b
    SET display_name = p.new_title
    FROM plan AS p
    WHERE b.id = p.id AND b.revision = p.revision
      AND b.submission_status = p.status AND b.display_name = p.old_title
    RETURNING b.id
"""
VERIFY = f"""
    WITH plan AS ({PLAN})
    SELECT count(*)
    FROM plan AS p
    JOIN public.builds AS b USING (id)
    JOIN public.build_edit_history AS h ON h.build_id = b.id AND h.operation_id = $2
    WHERE b.display_name = p.new_title AND b.revision = p.revision + 1
      AND b.submission_status = p.status
"""
STATUSES = {"pending": 0, "approved": 1, "rejected": 2}


class ReviewedTitle(TypedDict):
    id: int
    revision: int
    status: int
    old_title: str
    new_title: str


async def apply_review(path: Path, execute: bool) -> None:
    with path.open(encoding="utf-8", newline="") as stream:
        plan: list[ReviewedTitle] = [
            {
                "id": int(row["build_id"]),
                "revision": int(row["revision"]),
                "status": STATUSES[row["status"]],
                "old_title": row["current_title"],
                "new_title": row["proposed_title"],
            }
            for row in csv.DictReader(stream)
            if row["review"] in {"strip prefix", "rewrite"}
        ]
    ids = {row["id"] for row in plan}
    if not ids or len(ids) != len(plan):
        msg = "The review must contain a nonempty set of unique build IDs."
        raise SystemExit(msg)
    for row in plan:
        title = row["new_title"]
        if not 1 <= len(title) <= 120 or title != title.strip() or title == row["old_title"]:
            msg = f"Invalid proposed title for build {row['id']}."
            raise SystemExit(msg)

    payload = json.dumps(plan, ensure_ascii=False)
    operation_id = uuid4()
    connection = await asyncpg.connect(timeout=5, command_timeout=120)
    try:
        async with connection.transaction(readonly=not execute):
            await connection.execute("SET LOCAL lock_timeout = '5s'")
            lock = " FOR UPDATE OF b" if execute else ""
            eligible = {row["id"] for row in await connection.fetch(ELIGIBLE + lock, payload)}
            if eligible != ids:
                msg = f"Builds missing, edited, or locked since review: {sorted(ids - eligible)}"
                raise SystemExit(msg)
            if not execute:
                print(f"Preview verified {len(ids)} proposed title edits.")
                return

            context = {
                "operation": "edit",
                "source": "reviewed_build_titles",
                "actor_system": "data_migration",
                "operation_id": str(operation_id),
                "comment": "Clean up record claims in reviewed author-given build titles.",
            }
            await connection.execute("SELECT public.begin_build_edit($1::jsonb)", json.dumps(context))
            updated = {row["id"] for row in await connection.fetch(UPDATE, payload)}
            if updated != ids:
                msg = "The updated builds differ from the review."
                raise RuntimeError(msg)
            await connection.execute("SELECT public.close_build_edit()")
            await connection.execute("SET CONSTRAINTS ALL IMMEDIATE")
            if await connection.fetchval(VERIFY, payload, operation_id) != len(ids):
                msg = "Updated titles, revisions, or history entries differ from the review."
                raise RuntimeError(msg)

        async with connection.transaction(readonly=True):
            verified = await connection.fetchval(VERIFY, payload, operation_id)
        print(f"Committed {len(ids)} title edits under {operation_id}. Verified after commit: {verified}.")
        if verified != len(ids):
            msg = "Some builds differ from the committed review."
            raise SystemExit(msg)
    finally:
        await connection.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("review", type=Path)
    parser.add_argument("--execute", action="store_true", help="Apply the review using the PostgreSQL environment.")
    args = parser.parse_args()
    asyncio.run(apply_review(args.review, args.execute))
