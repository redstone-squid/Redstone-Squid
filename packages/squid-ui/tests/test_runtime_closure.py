"""Closing a runtime ends rendering without preventing cleanup or inspection."""

from typing import override

import pytest

import squid_ui as ui
from squid_ui.context_keys import ContextKey
from squid_ui.runtime import ComponentRuntime


class Panel(ui.Component):
    @override
    def render(self) -> ui.LayoutNode:
        return ui.paragraph("panel")


@pytest.mark.parametrize("terminal", [False, True])
def test_closed_runtime_rejects_new_work_without_changing_retained_state(terminal: bool) -> None:
    key = ContextKey[str]("label")
    panel = Panel()
    runtime = ComponentRuntime(panel, context={key: "before"})
    candidate = runtime.prepare()
    assert not runtime.closed
    runtime.finish()
    assert runtime.closed
    assert candidate.settled

    with pytest.raises(RuntimeError, match="runtime is closed"):
        runtime.prepare(terminal=terminal)
    with pytest.raises(RuntimeError, match="runtime is closed"):
        runtime.set_context(key, "after")
    with pytest.raises(RuntimeError, match="runtime is closed"):
        runtime.claim(panel)
    with pytest.raises(ui.LayoutInvariantError, match="already settled"):
        runtime.commit(candidate)
    with pytest.raises(AttributeError):
        runtime.closed = False  # type: ignore  # Verify runtime rejection as well as the read-only annotation.
    assert runtime.context[key] == "before"
    assert runtime.components == {}
    assert runtime._cache.pending_atomic_resources() == ()


async def test_finishing_during_load_releases_the_batch_and_leaves_the_component_retryable() -> None:
    class ClosingPanel(Panel):
        @override
        async def on_load(self) -> None:
            runtime.finish()

    panel = ClosingPanel()
    runtime = ComponentRuntime(panel)
    with pytest.raises(RuntimeError, match="closed"):
        await runtime.load()
    assert not panel._loaded
    assert runtime.preparation.latest.components == ()
    assert runtime.preparation.reports == {}
    replacement = ComponentRuntime(panel)
    replacement.commit(await replacement.load())
    assert panel._loaded
    replacement.finish()
