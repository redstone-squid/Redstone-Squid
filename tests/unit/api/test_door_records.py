"""Exact public queries share fixed and family ranking and expose both timelines."""

from dataclasses import replace
from datetime import timedelta
from unittest.mock import create_autospec

import pytest
from litestar.testing import TestClient

from squid.api.security import ANONYMOUS
from squid.core.builds.domain.expansion import ExpansionCompletion, ExpansionEvidence
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.doors.queries import (
    DoorPointQuery,
    DoorPointResult,
    DoorRecordQueryService,
    PointRecordStatus,
)
from squid.core.records.domain import DoorCategory, RecordCriterion
from tests.unit.api.fakes import build_app
from tests.unit.records.application.test_live import NOW, branch, family, fixed


def test_exact_lookup_reconstructs_dated_fixed_and_family_holders() -> None:
    category = DoorCategory((), (), "variable", ("Regular",), "Door")
    earlier = NOW - timedelta(days=2)
    query = DoorPointQuery(opening=(6, 3, 2))
    completion = ExpansionCompletion(
        opening=query.opening,
        completed_at=NOW,
        evidence=ExpansionEvidence(source_message_id=12, text="The two-deep version was finished January 1."),
    )
    expanding = replace(
        family(branch().model_copy(update={"opening_depth": "2", "completions": (completion,)})), door=category
    )
    fixed_build = fixed()
    fixed_build = replace(
        fixed_build,
        door=category,
        door_opening=query.opening,
        candidate=replace(fixed_build.candidate, completion_at=earlier),
    )
    result = DoorPointResult.evaluate(query, None, (expanding, fixed_build), NOW)
    assert result.status is PointRecordStatus.RANKED
    assert result.evaluation.resolution.holder_ids == (2,)
    assert result.history.complete
    assert [(p.build_ids, p.held_from, p.held_until) for p in result.history.periods] == [
        ((1,), earlier, NOW),
        ((2,), NOW, None),
    ]
    different = DoorPointQuery(opening=(7, 3, 2), criterion=RecordCriterion.FIRST)
    first = DoorPointResult.evaluate(different, None, (expanding, fixed_build), NOW)
    assert first.status is PointRecordStatus.INSUFFICIENT_EVIDENCE
    assert first.missing_primary_metric_ids == (0,)
    assert first.history.periods == ()
    assert not first.history.complete
    excluded = DoorPointResult.evaluate(DoorPointQuery(opening=(6, 3, 1)), None, (expanding, fixed_build), NOW)
    assert excluded.status is PointRecordStatus.NO_MATCHING_CONFIGURATION


@pytest.mark.parametrize("criterion", list(RecordCriterion))
def test_exact_lookup_without_a_record_id_and_strict_3d_coordinates(criterion: RecordCriterion) -> None:
    reader = create_autospec(DoorRecordQueryService, instance=True)
    query = DoorPointQuery(opening=(5, 7, 2), criterion=criterion)
    reader.lookup.return_value = DoorPointResult.evaluate(query, None, (), NOW)
    reader.history.return_value = ()
    reader.current.return_value = None
    app, _ = build_app(door_record_queries=reader)
    with TestClient(app) as client:
        path = "/v1/records/lookup"
        body = {"opening": [5, 7, 2], "criterion": criterion.value}
        response = client.post(path, json=body)
        assert response.status_code == 200
        assert response.json()["evaluation"]["opening"] == [5, 7, 2]
        assert response.json()["status"] == "no_matching_configuration"
        assert response.json()["history"] == {"periods": [], "complete": True, "frontier_periods": []}
        reader.lookup.assert_awaited_once_with(query, context=ANONYMOUS.context())
        assert client.post(f"{path}/published", json=body).json() == []
        reader.history.assert_awaited_once_with(query, context=ANONYMOUS.context())
        assert client.post(path, json={"opening": [5, 7, True]}).status_code == 422
        published = client.post(f"{path}/published", json={"criterion": criterion.value})
        assert published.status_code == 200
        assert published.json() is None
        reader.current.assert_awaited_once_with(DoorRecordQuery(criterion=criterion), context=ANONYMOUS.context())
        assert client.post(f"{path}/published", json={"height": 3}).status_code == 422
