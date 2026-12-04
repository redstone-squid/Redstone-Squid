from squid.core.records.models import RecordDefinition
from squid.core.records.timeline_models import TimelineTitle


def test_record_vocabulary_preserves_physical_tables() -> None:
    assert TimelineTitle.__tablename__ == "record_timeline_titles"
    assert RecordDefinition.__tablename__ == "title_definitions"
