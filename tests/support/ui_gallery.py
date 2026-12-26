"""Collect every Discord screen the test suite renders into a browsable HTML gallery.

The tests already build each screen with realistic fixture data, so running them is the cheapest way to
see what users see. This pytest plugin records each Components V2 render, drops exact repeats, and
writes a gallery grouped by screen. Use it to review layout changes before and after an edit.

Enable it with ``just ui-gallery`` or ``pytest -p tests.support.ui_gallery --ui-gallery=DIR``. The
output directory contains:

- ``index.html``: every distinct render, grouped by screen, with the tests that produced it.
- ``workflows.html``: observed controls, modal fields, and message redraws in test order.
- ``index.json``: each render's screen, module, file name, and tests, for scripts and diffs.
- ``explanations.txt``: with ``--ui-gallery-explain``, why parts of each screen did not get their
  preferred form. This plans many variations of each screen, so the run is slower.
- ``renders/``: one standalone HTML page per render, plus a PNG when ``--ui-gallery-screenshots`` is
  given and Chrome or Chromium is installed.

The preview renders Markdown, including Discord subtext and revealable text spoilers. It approximates
Discord styling; use it to review layout rather than exact client typography.
"""

import json
import os
import shutil
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from html import escape
from pathlib import Path
from typing import Any, cast

import discord
import pytest

from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.discord import MessageRoot
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.messages.presenter import _Presenter
from squid_ui.ext.discord.messages.wiring import control_id
from squid_ui.ext.discord.preview import PREVIEW_CSS, DiscordPreviewRenderer
from squid_ui.ext.discord.testing import InteractionHarness
from squid_ui.planning.result import PlanResult

_BROWSERS = ("google-chrome", "chromium", "chromium-browser", "google-chrome-stable")


@dataclass(frozen=True)
class WorkflowStep:
    label: str
    render: str | None = None


@dataclass
class Render:
    """One distinct Components V2 scene produced by a screen."""

    screen: str
    module: str
    stem: str
    tests: list[str]
    preview: str = field(repr=False)
    error: str | None = None
    explanation: str | None = None

    @property
    def content(self) -> str:
        return f'<div class="error">{escape(self.error)}</div>' if self.error else self.preview


class GalleryRecorder:
    """Record renders from every message root while installed.

    ``_Presenter.draw`` is the one step every Components V2 render passes through, including the
    test helpers that commit a render without delivering it, so the recorder wraps that private
    method.
    """

    def __init__(self, *, module_prefix: str = "", explain: bool = False) -> None:
        self.module_prefix = module_prefix
        self.explain = explain
        self.current_test = ""
        self.renders: dict[tuple[str, str], Render] = {}
        self.workflows: dict[str, list[WorkflowStep]] = {}
        self._renderer = DiscordPreviewRenderer()

    def install(self) -> Callable[[], None]:
        """Start recording and return a function that stops it."""
        original = _Presenter.draw
        recorder = self

        def draw(presenter: _Presenter[Any], *args: Any, **kwargs: Any) -> Any:
            candidate = original(presenter, *args, **kwargs)
            # The framework's renewal screen is not the component's render.
            if not candidate.renewal:
                recorder.record(presenter, candidate.planned.plan)
            return candidate

        original_dispatch = MessageRoot.dispatch
        original_submit = MessageRoot.dispatch_submit

        async def dispatch(root: MessageRoot, key: str, interaction: Any, *args: Any, **kwargs: Any) -> None:
            trace = recorder.current_test and type(root.component).__module__.startswith(recorder.module_prefix)
            steps = recorder.workflows.setdefault(recorder.current_test, []) if trace else None
            modal_count = len(interaction.modals) if isinstance(interaction, InteractionHarness) else 0
            if steps is not None:
                # Navigation controls keep their IDs across redraws.
                custom_ids = {
                    control_id(root.id, kwargs.get("generation", root.generation), key),
                    control_id(root.id, None, key),
                }
                item = next(
                    (
                        item
                        for view in root.delivered_views
                        for item in view.walk_children()
                        if getattr(item, "custom_id", None) in custom_ids
                    ),
                    None,
                )
                values = args[0] if args else kwargs.get("values")
                if values is None:
                    label = f"Press {getattr(item, 'label', None) or getattr(item, 'emoji', None) or key}"
                else:
                    selected = ", ".join(o.label for o in getattr(item, "options", ()) if o.value in values)
                    label = f"Select {selected or getattr(item, 'placeholder', None) or key}"
                steps.append(WorkflowStep(label))
            await original_dispatch(root, key, cast(discord.Interaction, interaction), *args, **kwargs)
            if steps is not None and isinstance(interaction, InteractionHarness):
                for call in interaction.modals[modal_count:]:
                    if call.args and isinstance(modal := call.args[0], discord.ui.Modal):
                        fields = ", ".join(item.text for item in modal.children if isinstance(item, discord.ui.Label))
                        steps.append(WorkflowStep(f"Form · {modal.title}" + (f" · {fields}" if fields else "")))

        async def submit(root: MessageRoot, key: str, *args: Any, **kwargs: Any) -> None:
            if recorder.current_test and type(root.component).__module__.startswith(recorder.module_prefix):
                recorder.workflows.setdefault(recorder.current_test, []).append(WorkflowStep("Submit form"))
            await original_submit(root, key, *args, **kwargs)

        MessageRoot.dispatch = dispatch  # type: ignore[method-assign]
        MessageRoot.dispatch_submit = submit  # type: ignore[method-assign]
        _Presenter.draw = draw  # type: ignore[method-assign]

        def uninstall() -> None:
            MessageRoot.dispatch = original_dispatch  # type: ignore[method-assign]
            MessageRoot.dispatch_submit = original_submit  # type: ignore[method-assign]
            _Presenter.draw = original  # type: ignore[method-assign]

        return uninstall

    def record(self, presenter: _Presenter[Any], plan: PlanResult) -> None:
        """Keep one render, unless the same screen already produced an identical scene."""
        component: type = type(presenter.root.component)
        if not isinstance(plan.scene.body, discord_scene.ComponentsV2) or not component.__module__.startswith(
            self.module_prefix
        ):
            return
        name = component.__qualname__.replace("<locals>.", "")
        qualified = f"{component.__module__}.{name}"
        digest = plan.report.scene_fingerprint
        key = (qualified, digest)
        stem = f"{qualified}-{digest[:12]}"
        if self.current_test:
            steps = self.workflows.setdefault(self.current_test, [])
            step = WorkflowStep(name, stem)
            if not steps or steps[-1] != step:
                steps.append(step)
        if (existing := self.renders.get(key)) is not None:
            if self.current_test not in existing.tests:
                existing.tests.append(self.current_test)
            return

        # The body check above does not narrow the plan's type parameter.
        v2_plan = cast(PlanResult[discord_scene.ComponentsV2], plan)
        try:
            preview, error = self._renderer.draw(v2_plan.scene, plan=v2_plan), None
        except Exception as caught:
            preview, error = "", repr(caught)
        self.renders[key] = Render(
            screen=name,
            module=component.__module__,
            stem=stem,
            tests=[self.current_test],
            preview=preview,
            error=error,
            explanation=self._explain(presenter) if self.explain else None,
        )

    @staticmethod
    def _explain(presenter: _Presenter[Any]) -> str:
        try:
            return str(presenter.explain())
        except LayoutInvariantError as error:
            return f"Not explained: {error}"

    def by_screen(self) -> list[tuple[str, list[Render]]]:
        """Group renders by screen, sorted by module path, keeping each screen's renders in test order."""
        groups: dict[str, list[Render]] = {}
        for render in self.renders.values():
            groups.setdefault(f"{render.module}.{render.screen}", []).append(render)
        return sorted(groups.items())

    def write(self, directory: Path, *, screenshots: bool = False) -> None:
        """Write the gallery, replacing an earlier one in the same directory."""
        renders_dir = directory / "renders"
        if renders_dir.exists():
            shutil.rmtree(renders_dir)
        renders_dir.mkdir(parents=True)
        groups = self.by_screen()
        for _, renders in groups:
            for render in renders:
                (renders_dir / f"{render.stem}.html").write_text(_standalone(render.content), encoding="utf-8")
        (directory / "index.json").write_text(
            json.dumps(
                [{k: v for k, v in asdict(r).items() if k != "preview"} for _, rs in groups for r in rs], indent=1
            ),
            encoding="utf-8",
        )
        (directory / "index.html").write_text(_index(groups), encoding="utf-8")
        (directory / "workflows.html").write_text(_workflows(self.workflows), encoding="utf-8")
        if self.explain:
            text = "\n\n".join(f"## {r.stem}\n{r.explanation}" for _, rs in groups for r in rs)
            (directory / "explanations.txt").write_text(text + "\n", encoding="utf-8")
        if screenshots:
            _screenshot_all(renders_dir)


def _standalone(preview: str) -> str:
    return f'<!doctype html><html><head><meta charset="utf-8"><style>{PREVIEW_CSS}</style></head><body>{preview}</body></html>'


_INDEX_CSS = """
body{margin:0;padding:24px;background:#1e1f22;color:#dbdee1;font:14px/1.4 system-ui,sans-serif}
h1{margin-top:0}a{color:#00a8fc}table{border-collapse:collapse;margin-bottom:32px}
td,th{padding:4px 12px;border-bottom:1px solid #3f4147;text-align:left}td.n{text-align:right}
.screen{margin:32px 0}.renders{display:flex;flex-wrap:wrap;gap:24px;align-items:flex-start}
.render{width:560px}.meta{margin:6px 0;color:#949ba4;font-size:12px}.error{color:#f23f43}
details summary{cursor:pointer;color:#949ba4;font-size:12px}
"""


def _workflows(workflows: dict[str, list[WorkflowStep]]) -> str:
    tests = []
    for test, steps in workflows.items():
        links = "".join(
            f'<li><a href="renders/{escape(step.render)}.html" target="preview">{escape(step.label)}</a></li>'
            if step.render
            else f"<li>{escape(step.label)}</li>"
            for step in steps
        )
        tests.append(f"<details><summary>{escape(test)}</summary><ol>{links}</ol></details>")
    return (
        '<!doctype html><html><head><meta charset="utf-8"><title>Workflow gallery</title>'
        f"<style>{_INDEX_CSS}"
        "main{display:flex;flex-wrap:wrap;gap:24px}nav{flex:1 1 320px;min-width:0;overflow-wrap:anywhere}"
        "iframe{flex:1 1 560px;height:85vh;position:sticky;top:12px;border:0;background:#313338}"
        "</style></head><body><h1>Workflow gallery</h1>"
        '<a href="index.html">Browse by screen</a>'
        "<p>Choose a test, then a render to preview. Steps follow message redraws observed by the test. "
        "Button presses, selections, and modal forms appear when tests drive the Discord interaction handler. "
        "Tests can also set up states directly. A redraw alone does not count as a user action.</p>"
        f'<main><nav>{"".join(tests)}</nav><iframe name="preview" title="Selected message"></iframe></main></body></html>'
    )


def _index(groups: list[tuple[str, list[Render]]]) -> str:
    rows = "".join(
        f'<tr><td><a href="#{escape(name)}">{escape(renders[0].screen)}</a></td><td>{escape(renders[0].module)}</td>'
        f'<td class="n">{len(renders)}</td></tr>'
        for name, renders in groups
    )
    sections = "".join(_screen_section(name, renders) for name, renders in groups)
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><title>UI gallery</title>'
        f"<style>{PREVIEW_CSS}{_INDEX_CSS}</style></head><body><h1>UI gallery</h1>"
        '<p><a href="workflows.html">Follow a test in render order</a></p>'
        "<table><tr><th>Screen</th><th>Module</th><th>Renders</th></tr>"
        f"{rows}</table>{sections}</body></html>"
    )


def _screen_section(name: str, renders: list[Render]) -> str:
    cards = "".join(
        f'<div class="render"><div class="meta"><a href="renders/{escape(r.stem)}.html">open</a></div>'
        + r.content
        + (
            f"<details><summary>Layout decisions</summary><pre>{escape(r.explanation)}</pre></details>"
            if r.explanation
            else ""
        )
        + "<details><summary>"
        + f"{len(r.tests)} test{'s' if len(r.tests) != 1 else ''}</summary>"
        + "".join(f"<div>{escape(test)}</div>" for test in r.tests)
        + "</details></div>"
        for r in renders
    )
    return (
        f'<section class="screen" id="{escape(name)}"><h2>{escape(renders[0].screen)}</h2>'
        f'<div class="meta">{escape(name)}</div><div class="renders">{cards}</div></section>'
    )


def _screenshot_all(directory: Path) -> None:
    browser = os.environ.get("UI_GALLERY_BROWSER") or next(filter(None, map(shutil.which, _BROWSERS)), None)
    if browser is None:
        message = "--ui-gallery-screenshots needs Chrome or Chromium on PATH, or UI_GALLERY_BROWSER"
        raise pytest.UsageError(message)

    def capture(page: Path) -> None:
        # Discord messages are at most about 560px wide. Headless Chrome cannot size the window to
        # its content, so the height is generous and the PNG has empty space below short messages.
        subprocess.run(
            [
                browser,
                "--headless=new",
                "--disable-gpu",
                "--hide-scrollbars",
                "--window-size=620,1400",
                f"--screenshot={page.with_suffix('.png')}",
                page.resolve().as_uri(),
            ],
            check=True,
            capture_output=True,
        )

    # Each capture starts a browser process, so run them side by side.
    with ThreadPoolExecutor() as pool:
        list(pool.map(capture, sorted(directory.glob("*.html"))))


_recorder_key = pytest.StashKey[tuple[GalleryRecorder, Callable[[], None]]]()


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("ui-gallery")
    group.addoption("--ui-gallery", metavar="DIR", help="write an HTML gallery of rendered Discord screens to DIR")
    group.addoption(
        "--ui-gallery-module",
        default="squid.",
        metavar="PREFIX",
        help="only record components whose module starts with PREFIX (default: squid.)",
    )
    group.addoption(
        "--ui-gallery-explain", action="store_true", help="also explain why parts did not get their preferred form"
    )
    group.addoption(
        "--ui-gallery-screenshots", action="store_true", help="also save a PNG of each render with headless Chrome"
    )


def pytest_configure(config: pytest.Config) -> None:
    if config.getoption("--ui-gallery") is None:
        return
    recorder = GalleryRecorder(
        module_prefix=cast(str, config.getoption("--ui-gallery-module")),
        explain=bool(config.getoption("--ui-gallery-explain")),
    )
    config.stash[_recorder_key] = (recorder, recorder.install())


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> None:
    if (installed := item.config.stash.get(_recorder_key, None)) is not None:
        installed[0].current_test = item.nodeid


def pytest_sessionfinish(session: pytest.Session) -> None:
    config = session.config
    if (installed := config.stash.get(_recorder_key, None)) is None:
        return
    recorder, uninstall = installed
    uninstall()
    if not recorder.renders:
        return
    recorder.write(
        Path(cast(str, config.getoption("--ui-gallery"))),
        screenshots=bool(config.getoption("--ui-gallery-screenshots")),
    )


def pytest_terminal_summary(terminalreporter: Any, config: pytest.Config) -> None:
    if (installed := config.stash.get(_recorder_key, None)) is not None:
        if not installed[0].renders:
            terminalreporter.write_line(
                "No screens captured. Gallery unchanged. Select a test that presents a screen with stage().",
                yellow=True,
            )
            return
        index = Path(cast(str, config.getoption("--ui-gallery"))) / "index.html"
        terminalreporter.write_line(f"UI gallery: {len(installed[0].renders)} distinct renders in {index}")
