"""Canonical comparison of a record's meaningful published contents."""

import hashlib
import json
from dataclasses import asdict

from pydantic import TypeAdapter

from squid.core.records.application.models import ComputedRecordResult

_RECORD = TypeAdapter(ComputedRecordResult)


def record_fingerprint(record: ComputedRecordResult) -> str:
    """Digest what a reader of the record can see.

    Evaluation times, the rules revision and members that supply no published
    evidence are left out, so recomputing an unchanged record, or renaming it
    with identical wording, matches its stored fingerprint.
    """
    # The identity already includes the dimensions used by the catalogue index.
    # Translated labels are presentation data. Editing one must not publish a new result.
    token_labels = {"__all__": {"tag_id", "translations"}}
    labels = {"title_tokens": token_labels, "subtitle_tokens": token_labels}
    document = _RECORD.dump_python(
        record,
        mode="json",
        exclude={
            "category": {
                "dimensions": True,
                "tags": {"__all__": {"translations", "title_rank"}},
                "category_text": labels,
            },
            "title": labels,
        },
    )
    if record.frontier is None:
        # Preserve the digest of existing single-performance titles during rollout.
        for key in ("frontier", "frontier_history", "frontier_candidates", "frontier_configurations"):
            del document[key]
    document["catalogue_name"] = asdict(record.title.catalogue_name)
    resolution = record.resolution
    published_ids = {*resolution.holder_ids, *resolution.tied_ids, *(gap.build_id for gap in resolution.gaps)}
    published_ids.update(build_id for period in record.history for build_id in period.build_ids)
    document["category"]["candidates"] = sorted(
        (c for c in document["category"]["candidates"] if c["build_id"] in published_ids),
        key=lambda c: c["build_id"],
    )
    document["resolution"]["gaps"].sort(key=lambda g: (g["build_id"], g["field"]))
    if document["door_evidence"] is not None:
        evaluation = document["door_evidence"]["evaluation"]
        del evaluation["evaluated_at"]
        if record.frontier is None:
            evaluation.pop("frontier_configurations", None)
        # Version 6 digests use the original source field name.
        for source in document["door_evidence"]["sources"]:
            source["expansion"] = source.pop("parameterization")
        document["door_evidence"]["sources"].sort(key=lambda source: source["build_id"])
    value = {"fingerprint_version": 6, "record": document}
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
