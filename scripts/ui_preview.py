"""Drive a real staged Discord screen in a browser, with one disposable runtime per tab."""

import argparse
import logging
import os
import sys
from contextlib import suppress
from dataclasses import asdict
from pathlib import Path
from time import perf_counter
from typing import Any, cast
from weakref import WeakSet

import anyio
from aiohttp import WSCloseCode, WSMsgType, web

from scripts.ui_scenarios import SCREENS, PreviewScreen, preview_locale, scenario_screen
from squid import PROJECT_ROOT
from squid.core.i18n import DEFAULT_LOCALE, SUPPORTED_LOCALES
from squid_i18n import Localization, localization_scope
from squid_ui.ext.discord import Config, ErrorPolicy, MessageRoot, Presented, scene
from squid_ui.ext.discord.delivery import DeliveryResult
from squid_ui.ext.discord.devtools.capture import Inspection
from squid_ui.ext.discord.devtools.presentation import RootInspection
from squid_ui.ext.discord.limits import LIMITS
from squid_ui.ext.discord.preview import PREVIEW_CSS, DiscordPreviewRenderer
from squid_ui.ext.discord.testing import InteractionHarness, StagedForm, StagedUI, payload_texts, stage
from squid_ui.planning.result import PlanResult
from squid_ui.profiling import MemoryProfiler

PAGE = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Discord preview · Redstone Squid</title>
<link rel="stylesheet" href="/preview.css">
<header>
  <h1>Discord preview</h1>
  <form id="settings">
    <label>Screen<select name="screen"></select></label>
    <label>Scenario<select name="scenario"></select></label>
    <label>Language<select name="locale"></select></label>
    <button>Restart</button>
  </form>
  <button id="pin" disabled>Pin for comparison</button>
</header>
<p role="status">Connecting…</p>
<main>
  <article id="before" hidden><h2></h2><div inert></div></article>
  <article id="live"><h2></h2><div></div></article>
</main>
<dialog aria-labelledby="title"><form>
  <h2 id="title"></h2><div id="fields"></div>
  <footer><button type="button">Cancel</button><button type="submit">Submit</button></footer>
</form></dialog>
<script src="/preview.js"></script>
</html>"""


class PreviewSession:
    def __init__(self, ui: StagedUI[PreviewScreen], feedback: list[str]) -> None:
        self.ui = ui
        self.form: StagedForm | None = None
        self.feedback = feedback

    def current(self) -> StagedUI[Any]:
        # A section picker, for example, opens a separate private Discord message.
        # Focus the most recent child until it closes, then resume its parent.
        children = [root for root in self.ui.root._lifetime.roots() if not root.finished]
        if not children:
            return self.ui
        root = children[-1]
        message = root._presenter.publication.first
        delivery = DeliveryResult(None, root.handle, message_id=message.message_id, ephemeral=root.ephemeral)
        return StagedUI(
            Presented(root.component, root, root._lifetime.session, delivery),
            client=self.ui.interaction.client,
            user_id=self.ui.interaction.user.id,
            interaction=self.ui.interaction,
        )

    @staticmethod
    def frame(root: MessageRoot, *, child: bool = False) -> dict[str, Any]:
        if root.finished or root.plan is None:
            return {"closed": True}
        plan = cast(PlanResult[scene.ComponentsV2], root.plan)
        actions = set(root.snapshot().handler_keys)
        # Pattern search needs the bot's live contextual search service.
        actions.discard("search-patterns")
        return {
            "id": root.id,
            "generation": root.generation,
            "name": type(root.component).__name__,
            "child": child,
            "html": DiscordPreviewRenderer().draw(plan.scene, plan=plan),
            "actions": sorted(actions),
            "inspection": asdict(Inspection.capture(RootInspection(root), local=True)),
            "budget": {axis: [plan.cost.get(axis), limit] for axis, limit in LIMITS.capacities.items()},
            "events": [f"{event.path} · {event.message}" for event in plan.report.events],
            "payload": [view.to_components() for view in root.delivered_views],
        }

    async def dispatch(self, data: dict[str, Any]) -> None:
        ui = self.current()
        if data.get("id") != ui.root.id or data.get("generation") != ui.root.generation:
            msg = "The message changed. Try again."
            raise ValueError(msg)
        if data.get("scope") != type(ui.root.component).__name__:
            msg = "A different screen is open."
            raise ValueError(msg)
        if self.form is not None:
            if data.get("cancel"):
                self.form = None
                return
            if data.get("submit") != self.form.modal.custom_id:
                msg = "A different form is open."
                raise ValueError(msg)
            form = self.form
            interaction = await form.submit(data["fields"])
            self.form = None
        elif data.get("dismiss") and ui is not self.ui:
            await ui.root.finish()
            return
        else:
            action = data.get("action")
            if not action or action not in ui.root.snapshot().handler_keys or action == "search-patterns":
                msg = f"{action or 'Form'} is unavailable on this screen."
                raise ValueError(msg)
            control = ui.control(action)
            if control.payload.get("disabled"):
                msg = f"{action} is disabled."
                raise ValueError(msg)
            if "values" in data:
                interaction = await ui.select(control, data["values"])
            else:
                interaction = await ui.press(control)
        self.capture(interaction, ui)

    def capture(self, interaction: InteractionHarness, ui: StagedUI[Any]) -> None:
        # A regular callback can open a modal dynamically, as the build editor does.
        if interaction.modals:
            self.form = StagedForm(
                interaction.modals[-1].args[0],
                client=interaction.client,
                user_id=interaction.user.id,
                message_id=interaction.message_harness.id,
                ephemeral=interaction.message_harness.flags.ephemeral,
                check=ui.assert_within_limits,
            )
        if self.current().root is not ui.root:
            return
        for call in interaction.sends:
            if content := call.kwargs.get("content"):
                self.feedback.append(str(content))
            if view := call.kwargs.get("view"):
                self.feedback.extend(payload_texts(view))

    async def serve(self, socket: web.WebSocketResponse) -> None:
        previous = None
        outcome: dict[str, Any] = {}
        while not socket.closed:
            ui = self.current()
            version = (ui.root.id, ui.root.generation, ui.root.finished)
            if outcome or version != previous:
                await socket.send_json(
                    {
                        **self.frame(ui.root, child=ui.root is not self.ui.root),
                        **outcome,
                        "notice": "\n".join(self.feedback),
                        "modal": self.form.modal.to_dict() if self.form else None,
                    }
                )
                previous = version
                self.feedback.clear()
                outcome = {}
                if ui.root.finished:
                    return
            try:
                message = await socket.receive(timeout=0.5)
            except TimeoutError:
                continue
            if message.type != WSMsgType.TEXT:
                break
            started = perf_counter()
            try:
                data = message.json()
                if "explain" in data:
                    if data.get("id") != ui.root.id or data.get("generation") != ui.root.generation:
                        await socket.send_json({"explanation": "The message changed. Try again."})
                        continue
                    await socket.send_json({"explanation": str(ui.explain(data["explain"] or None))})
                    continue
                await self.dispatch(data)
                outcome = {"accepted": True, "elapsed": round((perf_counter() - started) * 1000, 1)}
            except Exception as error:
                logging.exception("Discord preview interaction failed")
                outcome = {"accepted": False, "reason": f"{type(error).__name__} · {error}"}


def preview_app(default_screen: str, sockets: WeakSet[web.WebSocketResponse]) -> web.Application:
    async def connect(request: web.Request) -> web.WebSocketResponse:
        if request.headers.get("Origin") != f"http://{request.host}":
            raise web.HTTPForbidden()
        screen = request.query.get("screen", default_screen)
        if screen not in SCREENS:
            raise web.HTTPNotFound()
        scenarios = SCREENS[screen]
        scenario = request.query.get("scenario", next(iter(scenarios)))
        locale = request.query.get("locale", DEFAULT_LOCALE)
        if scenario not in scenarios or locale not in SUPPORTED_LOCALES:
            raise web.HTTPBadRequest()
        socket = web.WebSocketResponse(heartbeat=30)
        await socket.prepare(request)
        sockets.add(socket)
        await socket.send_json(
            {
                "choices": {"screen": list(SCREENS), "scenario": list(scenarios), "locale": sorted(SUPPORTED_LOCALES)},
                "selected": {"screen": screen, "scenario": scenario, "locale": locale},
            }
        )
        localization = preview_locale(locale, expand=request.query.get("expand") == "on")
        feedback: list[str] = []

        async def resolve(_source: object) -> Localization:
            return localization

        async def observe(_request: object, error: Exception, _result: object, _source: str) -> None:
            feedback.append(f"{type(error).__name__} · {error}")

        config = Config(
            localization=resolve, errors=ErrorPolicy(observe=observe), profiler=MemoryProfiler(sample_rate=1)
        )
        try:
            with localization_scope(localization):
                component = await scenario_screen(screen, scenario, request.query)

                async def show_loading() -> None:
                    # stage() returns after visible resources settle. Discord has already
                    # delivered the loading message by then, so show it on slow opens.
                    await anyio.sleep(0.2)
                    flow = component._screen_flow
                    if not flow.opened and flow.root is not None and flow.root.plan is not None:
                        with suppress(ConnectionResetError):
                            await socket.send_json({"loading": True, **PreviewSession.frame(flow.root)})

                async with anyio.create_task_group() as tasks:
                    tasks.start_soon(show_loading)
                    async with stage(component, config=config) as ui:
                        with suppress(ConnectionResetError):
                            await PreviewSession(ui, feedback).serve(socket)
        except Exception as error:
            logging.exception("Discord preview failed")
            while isinstance(error, ExceptionGroup) and len(error.exceptions) == 1:
                error = error.exceptions[0]
            with suppress(ConnectionResetError):
                await socket.send_json({"error": f"{type(error).__name__} · {error}"})
        return socket

    async def index(request: web.Request) -> web.Response:
        return web.Response(text=PAGE, content_type="text/html")

    async def javascript(request: web.Request) -> web.Response:
        return web.Response(text=Path(__file__).with_suffix(".js").read_text(), content_type="application/javascript")

    async def css(request: web.Request) -> web.Response:
        return web.Response(text=PREVIEW_CSS + Path(__file__).with_suffix(".css").read_text(), content_type="text/css")

    app = web.Application()
    app.add_routes(
        [
            web.get("/", index),
            web.get("/preview.js", javascript),
            web.get("/preview.css", css),
            web.get("/session", connect),
        ]
    )
    return app


def source_times() -> dict[Path, int]:
    patterns = (
        "squid/bot/**/*.py",
        "squid/locales/**/*.ftl",
        "packages/*/src/**/*.py",
        "packages/*/src/**/*.ftl",
        "tests/support/*.py",
        "scripts/ui_*.*",
    )
    times: dict[Path, int] = {}
    for pattern in patterns:
        for path in PROJECT_ROOT.glob(pattern):
            # Editors may replace a file between globbing and stat.
            with suppress(FileNotFoundError):
                times[path] = path.stat().st_mtime_ns
    return times


async def run(screen: str, port: int) -> None:
    sockets: WeakSet[web.WebSocketResponse] = WeakSet()
    runner = web.AppRunner(preview_app(screen, sockets), handle_signals=True, shutdown_timeout=2)
    await runner.setup()
    try:
        site = web.TCPSite(runner, "127.0.0.1", port)
        await site.start()
        print(f"Discord preview at {site.name} · watching for changes", flush=True)
        loaded = checked = source_times()
        while True:
            await anyio.sleep(0.75)
            current = await anyio.to_thread.run_sync(source_times)
            if current == checked:
                continue
            checked = current
            # Keep the last working preview open during an incomplete edit.
            try:
                for path, modified in current.items():
                    if path.suffix == ".py" and loaded.get(path) != modified:
                        compile(path.read_bytes(), path, "exec")
            except (OSError, SyntaxError) as error:
                print(error, flush=True)
                continue
            break
        await site.stop()
        for socket in list(sockets):
            await socket.close(code=WSCloseCode.SERVICE_RESTART)
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("screen", choices=list(SCREENS), default="BuildEditScreen", nargs="?")
    parser.add_argument("--port", type=int, default=8003)
    args = parser.parse_args()
    with suppress(KeyboardInterrupt, web.GracefulExit):
        anyio.run(run, args.screen, args.port)
        # Keep the process owned by the demo supervisor, including across reloads.
        os.execv(sys.executable, sys.orig_argv)
