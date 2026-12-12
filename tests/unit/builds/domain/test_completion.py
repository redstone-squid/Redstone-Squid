"""A completion date is a year, month or day, and records compare it by its first moment."""

import pytest
from whenever import Instant

from squid.core.builds.domain.completion import CompletionDate
from squid.core.builds.form.binding import answers_from_spec, spec_from_answers
from squid.core.builds.models import Door


@pytest.mark.parametrize(
    ("text", "parsed"),
    [
        ("2019", CompletionDate(2019)),
        (" 2019-03 ", CompletionDate(2019, 3)),
        ("2019-03-14", CompletionDate(2019, 3, 14)),
        ("2019-02-30", None),
        ("2019-00", None),
        ("2019-03-00", None),
        ("March 2019", None),
        ("2019-3", None),
        (None, None),
    ],
)
def test_reads_only_an_iso_date_cut_short(text: str | None, parsed: CompletionDate | None) -> None:
    assert CompletionDate.parse(text) == parsed
    if parsed is not None:
        assert str(parsed) == text.strip()  # type: ignore[union-attr]


def test_a_date_sets_when_the_build_was_finished_and_a_note_leaves_it_to_saving() -> None:
    door = Door()
    door.apply_spec(door.spec().__replace__(completion_time="2019-03"))
    assert door.completion_at == Instant.from_utc(2019, 3, 1)

    door.apply_spec(door.spec().__replace__(completion_time="Spring 2019"))
    assert door.completion_at is None


def test_edits_show_an_older_note_only_until_a_date_replaces_it() -> None:
    spec = Door().spec().__replace__(completion_time="Spring 2019", completion_evidence="Video")
    answers = answers_from_spec(spec)
    assert (answers["completion_date"], answers["completion"], answers["completion_evidence"]) == (
        None,
        "Spring 2019",
        "Video",
    )

    dated = spec_from_answers(spec.category, answers | {"completion_date": "2019-04"})
    assert dated.completion_time == "2019-04"
    assert "completion" not in answers_from_spec(dated)
