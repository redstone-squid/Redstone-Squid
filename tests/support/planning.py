"""White-box access to retained planner state."""

from functools import partial

from squid_ui.planning.allocation import AllocationSelection
from squid_ui.planning.composition_state import RetainedComposition
from squid_ui.planning.result import PlanResult
from squid_ui.scene.model import Body


def retained_allocation[BodyT: Body](result: PlanResult[BodyT]) -> AllocationSelection[PlanResult[BodyT]]:
    """Get the certified allocation for tests of search reuse and binding projection."""
    selector = result._select_page
    assert isinstance(selector, partial)
    owner = getattr(selector.func, "__self__", None)
    assert isinstance(owner, RetainedComposition)
    return owner.allocation
