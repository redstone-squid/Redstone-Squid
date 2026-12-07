"""Runtime checks complement the API fakes' override-signature checks.

Require collaborators to match their declared service types, reject stale public methods,
and keep the set of absent optional collaborators explicit.
"""

import inspect
from typing import get_args, get_type_hints

import pytest

from squid.runtime import ApiApplication
from tests.support.acting import ActorBound
from tests.support.services import phantom_methods
from tests.unit.api import fakes
from tests.unit.api.fakes import build_application

# An exception to the declared service types requires an explicit entry here.
UNTYPED_STANDINS: set[str] = set()


def _doubles() -> list[tuple[type, type]]:
    """Every double in `fakes` with the production service it subclasses."""
    doubles = [value for value in vars(fakes).values() if inspect.isclass(value) and value.__module__ == fakes.__name__]
    return [
        (double, service)
        for double in doubles
        for service in [next(base for base in double.__mro__[1:] if base is not ActorBound)]
        if service is not object
    ]


def test_doubles_are_discovered() -> None:
    """Fail loudly if the discovery above silently stops finding the doubles."""
    assert _doubles()


@pytest.mark.parametrize(("double", "service"), _doubles(), ids=lambda value: value.__name__)
def test_double_defines_no_method_production_lacks(double: type, service: type) -> None:
    """A double may narrow a service's behavior, but not invent a method it does not have."""
    phantom = phantom_methods(double, service)
    assert not phantom, f"{double.__name__} defines {phantom}, absent from {service.__name__}"


def test_every_double_really_is_the_service_it_replaces() -> None:
    """Populated graph fields must be instances of their declared service types."""
    application = build_application()
    hints = get_type_hints(ApiApplication)
    impostors = []
    for field in ApiApplication.__dataclass_fields__:
        value = getattr(application, field)
        if value is None:
            continue
        declared = [arg for arg in get_args(hints[field]) or (hints[field],) if arg is not type(None)]
        if not any(isinstance(value, candidate) for candidate in declared):
            impostors.append(field)
    assert set(impostors) == UNTYPED_STANDINS


def test_optional_collaborators_are_the_only_ones_left_empty() -> None:
    """Only fields the API itself treats as optional may be `None` in a transport app."""
    application = build_application()
    empty = {field for field in ApiApplication.__dataclass_fields__ if getattr(application, field) is None}
    assert empty == {"api_keys", "web_auth", "published_build_media"}
