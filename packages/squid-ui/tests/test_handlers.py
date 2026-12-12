"""Frontend selection follows declared framework edges and leaves application values alone."""

from dataclasses import dataclass, replace

import pytest

from squid_ui.interactions import ActionBinding, ActionEvent
from squid_ui.interactions.forms import FormBinding, FormSpec, TextField
from squid_ui.interactions.handlers import FrontendHandler, HandlerSet, bind_handlers, handlers
from squid_ui.planning.interaction_handlers import (
    PresentForm,
    RouteSelection,
)


async def portable(event: ActionEvent) -> None:
    pass


def registration(frontend: str = "html") -> HandlerSet:
    return handlers(FrontendHandler(frontend, portable))


@dataclass
class ApplicationCallback[ValueT]:
    metadata: object

    async def __call__(self, event: ValueT) -> None:
        pass


def test_application_callbacks_and_form_data_are_opaque() -> None:
    unrelated: dict[str, object] = {"unsupported": registration("elsewhere")}
    unrelated["cycle"] = unrelated
    callback = ApplicationCallback[ActionEvent](unrelated)
    spec = FormSpec("Name", (TextField(key="name", label="Name"),), prefill={"name": unrelated}, on_submit=callback)
    actions = {"action": ActionBinding("action", callback)}
    forms = {"form": FormBinding("form", spec)}

    selected_actions, selected_forms = bind_handlers(actions, forms, "html")

    assert selected_actions is actions
    assert selected_forms is forms
    assert selected_actions["action"].handler is callback
    assert selected_forms["form"].spec.prefill["name"] is unrelated


def test_bindings_routes_and_form_callbacks_preserve_shared_identity() -> None:
    callback = registration()
    spec = FormSpec("Name", (TextField(key="name", label="Name"),), on_invalid=callback, on_submit=callback)
    present = PresentForm(spec, "form", "", None)
    routes = {"open": ActionBinding("open", present)}
    router = RouteSelection(routes)
    action = ActionBinding("menu", router, routes=routes)
    form = FormBinding("form", spec)

    actions, forms = bind_handlers({"one": action, "two": action}, {"form": form}, "html")

    assert actions["one"] is actions["two"]
    selected_router = actions["one"].handler
    assert isinstance(selected_router, RouteSelection)
    assert selected_router.routes is actions["one"].routes
    selected_present = selected_router.routes["open"].handler
    assert isinstance(selected_present, PresentForm)
    assert selected_present.spec is forms["form"].spec
    assert selected_present.spec.on_submit is forms["form"].on_submit is callback.branches[0]
    assert selected_present.spec.on_invalid is callback.branches[0]
    assert present.spec is spec
    assert spec.on_invalid is callback and spec.on_submit is callback


@pytest.mark.parametrize("present", (False, True))
def test_form_invalid_callback_is_validated_for_both_binding_paths(present: bool) -> None:
    spec = FormSpec("Name", (TextField(key="name", label="Name"),), on_invalid=registration("elsewhere"))
    with pytest.raises(TypeError, match="no handler implementation"):
        if present:
            adapter = PresentForm(replace(spec, on_submit=portable), "form", "", None)
            bind_handlers({"form": ActionBinding("form", adapter)}, {}, "html")
        else:
            bind_handlers({}, {"form": FormBinding("form", replace(spec, on_submit=portable))}, "html")
