"""Archive the per-version ledger's history as timeline publications.

The ledger kept what Squid published for each version-scoped record. The timeline
archive keeps one snapshot per title of every scope it showed. Every record group
gets its timeline title first, under the ID its record keeps. Ledger entries before
a title's first timeline publication are then replayed in order: each publication
time of a title becomes one snapshot holding the latest published state of each
scope, so `as_published_at` reads the archive for every moment the ledger covered.

Outcome digests are computed as the publisher computes them, so later publications
reuse the archived outcomes.
"""

import hashlib
import json
from collections import defaultdict
from itertools import groupby

import sqlalchemy as sa

from alembic import op

revision = "f3a9c1d2e8b4"
down_revision = "e7b3f1a92c56"
branch_labels = None
depends_on = None

_TITLES = r"""
INSERT INTO record_timeline_titles (id, build_kind, edition, category_key, base_title, fingerprint)
SELECT DISTINCT ON (r.build_kind, r.category_key, r.base_title)
       r.id, r.build_kind,
       CASE WHEN r.category_key LIKE '%\:bedrock' THEN 'Bedrock' ELSE 'Java' END,
       r.category_key, r.base_title, ''::bytea
FROM record_titles r
WHERE NOT EXISTS (
    SELECT 1 FROM record_timeline_titles t
    WHERE t.build_kind = r.build_kind AND t.category_key = r.category_key AND t.base_title = r.base_title
)
ORDER BY r.build_kind, r.category_key, r.base_title, r.version_id IS NOT NULL, r.id
"""

_ENTRIES = """
SELECT t.id, r.version_id, l.run_id, l.published_at, l.retired, l.holders, l.frontier
FROM title_ledger l
JOIN record_titles r ON r.id = l.title_id
JOIN record_timeline_titles t
    ON t.build_kind = r.build_kind AND t.category_key = r.category_key AND t.base_title = r.base_title
WHERE l.published_at < COALESCE(
    (SELECT min(p.published_at) FROM record_timeline_publications p WHERE p.title_id = t.id), 'infinity'
)
ORDER BY t.id, l.published_at, l.run_id, l.id
"""


def _payload(holders: list[dict], frontier: dict | None) -> dict[str, object]:
    """Match `StandingOutcome.payload()` for what the ledger kept: holders and frontier points."""
    standings = frontier["standings"] if frontier else None
    payload: dict[str, object] = {
        "holders": [{"build_id": h["build_id"], "measurements": [h["metric_snapshot"]]} for h in holders],
        "ties": [],
        "gaps": sorted([gap["build_id"], gap["field"]] for gap in standings["gaps"]) if standings else [],
        "history_complete": True,
    }
    if standings is not None:
        payload["points"] = [
            {"volume": p["volume"], "timings": p["timings"], "holders": p["holder_ids"], "ties": p["tied_ids"]}
            for p in standings["points"]
        ]
    return payload


def _multirange(version_ids: list[int]) -> str:
    runs: list[list[int]] = []
    for version_id in sorted(version_ids):
        if runs and runs[-1][1] == version_id:
            runs[-1][1] = version_id + 1
        else:
            runs.append([version_id, version_id + 1])
    return "{" + ",".join(f"[{start},{stop})" for start, stop in runs) + "}"


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text(_TITLES))
    outcome_ids: dict[bytes, int] = {}

    def intern(payload: dict[str, object]) -> int:
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        ).digest()
        if digest in outcome_ids:
            return outcome_ids[digest]
        found = bind.execute(
            sa.text("SELECT id FROM record_timeline_outcomes WHERE digest = :digest"), {"digest": digest}
        ).scalar()
        if found is None:
            found = bind.execute(
                sa.text(
                    "INSERT INTO record_timeline_outcomes (digest, payload) "
                    "VALUES (:digest, CAST(:payload AS jsonb)) RETURNING id"
                ),
                {"digest": digest, "payload": json.dumps(payload)},
            ).scalar_one()
            builds = [h["build_id"] for h in payload["holders"]]  # type: ignore[union-attr]
            if builds:
                bind.execute(
                    sa.text(
                        "INSERT INTO record_timeline_outcome_builds (outcome_id, build_id, tied) "
                        "VALUES (:outcome, :build, false)"
                    ),
                    [{"outcome": found, "build": build_id} for build_id in dict.fromkeys(builds)],
                )
        outcome_ids[digest] = found
        return found

    rows = bind.execute(sa.text(_ENTRIES)).all()
    for title_id, entries in groupby(rows, key=lambda row: row[0]):
        # The latest outcome each scope published, keyed by version ID or None for all-time.
        scopes: dict[int | None, int] = {}
        for (published_at, run_id), group in groupby(entries, key=lambda row: (row[3], row[2])):
            for _, version_id, _, _, retired, holders, frontier in group:
                if retired:
                    scopes.pop(version_id, None)
                else:
                    scopes[version_id] = intern(_payload(holders, frontier))
            publication = bind.execute(
                sa.text(
                    "INSERT INTO record_timeline_publications (title_id, run_id, published_at) "
                    "VALUES (:title, :run, :at) RETURNING id"
                ),
                {"title": title_id, "run": run_id, "at": published_at},
            ).scalar_one()
            by_outcome: dict[int, list[int | None]] = defaultdict(list)
            for version_id, outcome_id in scopes.items():
                by_outcome[outcome_id].append(version_id)
            # All-time and release scopes sharing an outcome are stored apart, like the publisher does.
            states: list[dict[str, object]] = []
            for outcome_id, version_ids in by_outcome.items():
                releases = [v for v in version_ids if v is not None]
                if None in version_ids:
                    states.append({"publication": publication, "outcome": outcome_id, "releases": None})
                if releases:
                    states.append(
                        {"publication": publication, "outcome": outcome_id, "releases": _multirange(releases)}
                    )
            if states:
                bind.execute(
                    sa.text(
                        "INSERT INTO record_timeline_published_outcomes (publication_id, outcome_id, releases) "
                        "VALUES (:publication, :outcome, CAST(:releases AS int4multirange))"
                    ),
                    states,
                )


def downgrade() -> None:
    # The archive is append-only and the ledger still holds its source, so the copied
    # publications stay; readers prefer them to the ledger for the same moments.
    pass
