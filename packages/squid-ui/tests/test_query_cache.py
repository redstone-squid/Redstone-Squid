"""Render-local structural reuse never caches mutable predicate results."""

from concurrent.futures import ThreadPoolExecutor
from typing import override

import squid_ui as ui
from squid_i18n import Localization, tr
from squid_ui.runtime.expansion import render_component_tree
from squid_ui.selectors import index_tree, query, select


class Editor(ui.Component):
    enabled: bool = ui.state(True)

    @override
    def render(self) -> ui.LayoutNode:
        return ui.paragraph(tr("cache-greeting = Hello"), key="greeting")


def test_render_cache_never_reuses_predicate_or_localization_results() -> None:
    editor = Editor()
    rendered = render_component_tree(editor)
    enabled = select(editor).attr("enabled", value=True)
    assert query(rendered, enabled).exists()
    editor.enabled = False
    assert not query(rendered, enabled).exists()
    allow = True
    predicate = select(editor).where(lambda _: allow)
    assert query(rendered, predicate).exists()
    allow = False
    assert not query(rendered, predicate).exists()
    french = Localization("fr", ("cache-greeting = Bonjour",))
    assert query(rendered, 'Paragraph[text="Hello"]').exists()
    assert not query(rendered, 'Paragraph[text="Hello"]', localization=french).exists()
    assert query(rendered, 'Paragraph[text="Bonjour"]', localization=french).exists()


def test_concurrent_queries_share_one_render_index() -> None:
    rendered = render_component_tree(Editor())
    with ThreadPoolExecutor(max_workers=4) as pool:
        indexes = tuple(pool.map(index_tree, [rendered] * 12))
    assert all(indexed is indexes[0] for indexed in indexes)
