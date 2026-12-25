"""Render-program reuse must create fresh SDK objects without retaining authored callbacks."""

import gc
import weakref
from typing import override

import discord

import squid_ui.ext.discord.rendering.v2 as renderer_module
from squid_ui import Component, state
from squid_ui.authoring.semantic import Action, Actions, Document, Press
from squid_ui.ext.discord import DISCORD_V2_DPY27, Everyone, MessageRoot
from squid_ui.ext.discord.primitives import Text
from squid_ui.ext.discord.rendering.cache import RenderProgramCache
from squid_ui.ext.discord.rendering.v2 import V2Renderer
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import delivered_to, message_harness
from squid_ui.interactions import ActionBinding
from squid_ui.planning.planner import plan


def _text_plan(value: str):
    return plan(Document((Text(value),)), target=DISCORD_V2_DPY27)  # pyrefly: ignore[bad-argument-type]


def test_v2_program_hits_return_fresh_discord_objects_and_skip_certified_audit(monkeypatch) -> None:
    cache = RenderProgramCache()
    renderer = V2Renderer(cache=cache)
    result = _text_plan("hello")
    audits = 0
    conform = renderer_module.conform  # pyright: ignore[reportPrivateImportUsage]  # monkeypatch target: the caller resolves it here

    def counted(*args, **kwargs):
        nonlocal audits
        audits += 1
        return conform(*args, **kwargs)

    monkeypatch.setattr(renderer_module, "conform", counted)

    first = renderer.draw(result.scene, plan=result)
    second = renderer.draw(result.scene, plan=result)

    assert isinstance(first.view, discord.ui.LayoutView)
    assert isinstance(second.view, discord.ui.LayoutView)
    assert first.view is not second.view
    assert first.view.children[0] is not second.view.children[0]
    assert audits == 1
    assert cache.snapshot().hits == 1
    assert cache.snapshot().misses == 1
    assert cache.snapshot().certified == 1


def test_shared_render_program_does_not_retain_authored_callbacks() -> None:
    class Handler:
        async def run(self, _event) -> None:
            pass

    owner = Handler()
    retained = weakref.ref(owner)
    document = Actions((Action("run", "Run", Press(owner.run)),), key="tools")
    result = plan(document, target=DISCORD_V2_DPY27)  # pyrefly: ignore[bad-argument-type]
    cache = RenderProgramCache()

    def wire(node, _binding: ActionBinding) -> discord.ui.Item:
        return discord.ui.Button(label=node.label, custom_id="render-cache-test")

    presentation = V2Renderer(cache=cache, audit=False).draw(result.scene, plan=result, wire=wire)
    assert len(cache) == 0

    del presentation, result, document, owner
    gc.collect()

    assert retained() is None


async def test_message_root_delivers_a_revisited_scene() -> None:
    class Switching(Component[ComponentsV2Target]):
        value: str = state("first")

        @override
        def render(self) -> Text:
            return Text(self.value)

    component = Switching()
    message_root = MessageRoot(component, access=Everyone(), timeout=None)
    message = message_harness()
    await message_root.send(delivered_to(message))
    component.value = "second"
    await message_root.refresh()
    component.value = "first"
    await message_root.refresh()

    assert len(message.edits) == 2
    await message_root.finish(disable=False)
