"""Hand-built record batches for publication tests."""

from dataclasses import replace

from squid.core.records.application.computation.batch import ComputationBatch
from squid.core.records.application.computation.release_history import ReleaseHistory
from squid.core.records.application.computation.results import ComputedRecordResult


def batch_with_records(batch: ComputationBatch, records: tuple[ComputedRecordResult, ...]) -> ComputationBatch:
    """Publish `records` in place of the batch's, with the timeline periods the computation would give them.

    Their categories join the batch's affected categories, so the ones left out retire.
    """
    history = ReleaseHistory()
    for record in records:
        history.add(None if record.version_id is None else frozenset({record.version_id}), record)
    return replace(
        batch,
        records=records,
        affected_categories=batch.affected_categories
        | {(record.version_id, record.category.identity) for record in records},
        release_periods=history.periods(),
        titles=records,
    )
