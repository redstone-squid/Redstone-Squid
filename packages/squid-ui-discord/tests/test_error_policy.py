"""Installed error policy covers component rollback, visibility, and failed delivery."""

from typing import Any, override

import pytest

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid_ui.ext.discord import Config, Deferral, ErrorPolicy, MessageRootDefaults, Request, Screen
from squid_ui.ext.discord.delivery import DeliveryResult
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import press_label


class FailingPanel(Screen):
    count: int = ui.state(0)

    def __init__(self, defer: Deferral | None = None) -> None:
        self.defer: Deferral | None = defer

    @override
    def render(self) -> ui.LayoutNode:
        return ui.stack(
            ui.paragraph(str(self.count)),
            ui.actions(ui.action("Fail", self.fail, key="fail"), key="actions", overflow="menu"),
        )

    async def fail(self, event: ui.PressEvent) -> None:
        request = await sd.request(event)
        if self.defer is not None:
            await request.defer(self.defer)
        self.count += 1
        raise ValueError("failed change")


@pytest.mark.parametrize("defer", [None, "private", "public"])
async def test_component_failure_rolls_back_then_renders_and_observes(defer: Deferral | None) -> None:
    seen: list[tuple[Request[Any], Exception, DeliveryResult | None, str]] = []
    panel = FailingPanel(defer)
    owner = object()

    def render(request: Request[Any], error: Exception) -> ui.DocumentLike[ComponentsV2Target, Request]:
        assert panel.count == 0
        assert request.owner is owner
        assert request.localization.locale == "fr"
        return ui.paragraph(f"Could not save: {error}")

    async def observe(request: Request[Any], error: Exception, delivery: DeliveryResult | None, source: str) -> None:
        seen.append((request, error, delivery, source))

    config = Config(
        defaults=MessageRootDefaults(localization=ui.text.Localization(locale="fr")),
        errors=ErrorPolicy(render=render, observe=observe),
    )
    async with sd.testing.stage(panel, owner=owner, config=config) as staged:
        interaction = await staged.press("Fail")
        assert panel.count == 0
        assert len(seen) == 1
        request, error, delivery, source = seen[0]
        assert source == "action:fail"
        assert str(error) == "failed change"
        assert delivery is not None
        assert request.root is staged.root
        assert await sd.request(interaction.source) is request
        if defer is None:
            assert interaction.response.send_message.await_args.kwargs["ephemeral"] is True
        else:
            interaction.edit_original_response.assert_awaited_once()
            assert interaction.response.defer.await_args.kwargs["ephemeral"] is (defer == "private")
        interaction.followup.send.assert_not_awaited()


async def test_error_observer_runs_when_notice_delivery_fails() -> None:
    seen: list[tuple[Exception, DeliveryResult | None]] = []

    async def observe(_request: Request[Any], error: Exception, delivery: DeliveryResult | None, _source: str) -> None:
        seen.append((error, delivery))

    config = Config(errors=ErrorPolicy(render=lambda _req, _error: ui.paragraph("Failed"), observe=observe))
    async with sd.testing.stage(FailingPanel(), config=config) as staged:
        interaction = sd.testing.InteractionHarness(client=staged.interaction.client)
        interaction.response.send_message.error = sd.testing.http_error(403)
        with pytest.raises(Exception, match="403"):
            await press_label(staged.root, "Fail", interaction.source)
        assert len(seen) == 1
        assert str(seen[0][0]) == "failed change"
        assert seen[0][1] is None


async def test_expired_interaction_is_observed_without_a_second_response_attempt() -> None:
    seen: list[Exception] = []
    error = sd.testing.http_error(404, code=10062, message="Unknown interaction")

    async def observe(
        _request: Request[Any], failure: Exception, delivery: DeliveryResult | None, _source: str
    ) -> None:
        assert delivery is None
        seen.append(failure)

    config = Config(errors=ErrorPolicy(render=lambda _req, _error: ui.paragraph("Failed"), observe=observe))
    async with sd.testing.stage(FailingPanel(), config=config) as staged:
        interaction = sd.testing.InteractionHarness(client=staged.interaction.client)
        await staged.root.handle_error(interaction.source, error, "button")
        interaction.response.send_message.assert_not_awaited()
        assert seen == [error]


def test_installation_rejects_the_standalone_root_error_hook() -> None:
    async def hook(interaction: Any, error: Exception, source: str) -> None:
        pass

    with pytest.raises(TypeError, match=r"Config\.errors"):
        Config(defaults=MessageRootDefaults(on_error=hook))


async def test_error_notice_stays_private_after_a_public_response() -> None:
    class AnswerThenFail(FailingPanel):
        @override
        async def fail(self, event: ui.PressEvent) -> None:
            await (await sd.request(event)).respond("Started", audience="public")
            await super().fail(event)

    config = Config(errors=ErrorPolicy(render=lambda _req, _error: ui.paragraph("Failed")))
    async with sd.testing.stage(AnswerThenFail(), config=config) as staged:
        interaction = await staged.press("Fail")
        assert interaction.response.send_message.await_args.kwargs["ephemeral"] is False
        assert interaction.followup.send.await_args.kwargs["ephemeral"] is True


async def test_layout_error_keeps_the_dispatched_action_in_diagnostics() -> None:
    error = ui.errors.LayoutSearchExhaustedError("search exhausted")
    error.context["action"] = "builds.item-next"
    seen: list[Exception] = []

    async def observe(_request: Request[Any], error: Exception, _delivery: DeliveryResult | None, _source: str) -> None:
        seen.append(error)

    config = Config(errors=ErrorPolicy(render=lambda _req, _error: ui.paragraph("Failed"), observe=observe))
    async with sd.testing.stage(FailingPanel(), config=config) as staged:
        await staged.root.handle_error(staged.interaction.source, error, "item:_WiredButton")

    assert seen == [error]
    assert error.context["action"] == "builds.item-next"
    screen = error.context["screen"]
    assert isinstance(screen, str)
    assert screen.endswith("FailingPanel")
