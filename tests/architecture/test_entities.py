from squid.core.persistence import model_registry  # noqa: F401
from squid.core.persistence.base import Base


def test_entity_relationships_require_explicit_loading() -> None:
    for mapper in Base.registry.mappers:
        for relationship in mapper.relationships:
            assert relationship.lazy in {"raise", "raise_on_sql"}, relationship
