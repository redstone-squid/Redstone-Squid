"""Record suggestion providers must never surface internal category keys."""

from collections.abc import Sequence

from squid.core.suggestions.domain import SuggestionRequest
from squid.core.suggestions.infrastructure.providers.records import RecordTitleProvider


class FakeRecordTitles:
    def __init__(self, rows: Sequence[tuple[str, str]]) -> None:
        self.rows = tuple(rows)

    async def record_titles(self, query: str, *, limit: int) -> Sequence[tuple[str, str]]:
        return self.rows


async def test_record_titles_are_labelled_by_title_alone() -> None:
    record_id = "42"
    provider = RecordTitleProvider(
        FakeRecordTitles(
            [
                (
                    record_id,
                    "Fastest 2x2 Door (All-time)",
                )
            ]
        )
    )

    (item,) = await provider.candidates(SuggestionRequest(source="record_titles", query="fastest", limit=5))

    assert item.suggestion.value == record_id
    assert item.suggestion.label == "Fastest 2x2 Door (All-time)"
    assert item.suggestion.description is None
    assert item.match_terms() == ("Fastest 2x2 Door (All-time)", record_id)
