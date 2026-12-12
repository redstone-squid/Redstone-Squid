"""The same route engine handles navigation paths and persistent control IDs."""

import inspect
from typing import Literal, get_type_hints

import pytest

from squid_ui.routing import AddressParts, AddressRoute, Converter, InvalidAddress, Route, RoutePattern, RouteTable

type Tab = Literal["media", "versions"]
type OptionalTab = Tab | None
type OptionalID = int | None


@pytest.mark.parametrize("separator", [":", "/"])
def test_pattern_round_trip_and_aliases(separator: str) -> None:
    route = RoutePattern(
        f"builds{separator}{{id:int}}",
        aliases=(f"old{separator}{{id:int}}",),
        separator=separator,
        converter_types={"int": Converter("int", r"[0-9]+", int, str)},
    )
    assert route.match(route.build(id=12)) == {"id": 12}
    assert route.match(f"old{separator}12") == {"id": 12}
    assert route.match(f"builds{separator}bad") is None


def test_table_rejects_alias_collisions_and_resolves_endpoints() -> None:
    table = RouteTable[str]()
    table.add(Route("build:{id:int}", aliases=("old:{id:int}",)), "build")
    assert table.match("old:12") == ("build", {"id": 12})
    assert table.match("other:12") is None
    with pytest.raises(ValueError, match="overlaps"):
        table.add(Route("old:{name}"), "other")
    assert table.match("build:12") == ("build", {"id": 12})


def test_query_and_fragment_keep_reserved_characters_as_data() -> None:
    def destination(filter: Literal["a+b & c"] | None = None, tab: Literal["a#b"] | None = None) -> None:
        pass

    route = AddressRoute("/browse", inspect.signature(destination), get_type_hints(destination), fragment="tab")
    address = route.build(filter="a+b & c", tab="a#b")
    assert address == "/browse?filter=a%2Bb+%26+c#a%23b"
    parts = AddressParts.parse(address)
    assert parts.format() == address
    assert route.decode(parts, {}) == {"filter": "a+b & c", "tab": "a#b"}


@pytest.mark.parametrize("query", ["a=%FF", "a=%zz", "a=x&%61=y"])
def test_query_requires_valid_encoding_and_unique_decoded_names(query: str) -> None:
    with pytest.raises(InvalidAddress):
        AddressParts.parse(f"/browse?{query}")
