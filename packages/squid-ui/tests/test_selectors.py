"""Queries preserve UI occurrence identity and cannot escape a scoped subtree."""

import re
from typing import assert_type, override

import pytest

import squid_ui as ui
from squid_i18n import tr
from squid_ui.authoring import semantic as s
from squid_ui.paths import ROOT
from squid_ui.runtime import ComponentRuntime
from squid_ui.runtime.expansion import render_component_tree
from squid_ui.selectors import Match, index_tree, query, select
from squid_ui.testing import render_index


async def pressed(event: ui.PressEvent) -> None: ...


def toolbar(*keys: str) -> s.Actions:
    return s.Actions(tuple(s.Action(key, key.title(), s.Press(pressed)) for key in keys), key="toolbar")


def test_relations_and_scope_do_not_escape_the_subtree() -> None:
    tree = index_tree(ui.stack(ui.section(ui.heading("Editor"), toolbar("save")), toolbar("cancel")))
    section = query(tree, select(s.Section)).one()
    save = select(s.Action).key("save")
    assert query(tree, select(s.Stack).descendants(save)).exists()
    assert not query(tree, select(s.Stack).descendants(save), within=section).exists()
    assert not query(tree, select(s.Section).has(save, direct=True)).exists()
    assert query(tree, select(s.Section).has(select(s.Actions), direct=True)).exists()
    with pytest.raises(ValueError, match="different tree index"):
        query(index_tree(toolbar("save")), save, within=section)


def test_predicates_text_and_missing_attributes() -> None:
    control = s.Action("save", tr(t"selector-save = Save {(name := 'Ada')}"), s.Press(pressed), available=False)
    tree = index_tree(s.Actions((control,), key="toolbar"))
    controls = select(s.Action)
    assert query(tree, controls.attr("available", value=False)).one().node is control
    assert query(tree, controls.label("Save Ada")).exists()
    assert query(tree, controls.label("Ada", contains=True)).exists()
    assert query(tree, controls.label(re.compile(r"Save \w+"))).exists()
    assert not query(tree, controls.label("Ada")).exists()
    assert not query(tree, controls.text("Save Ada")).exists()
    assert not query(tree, controls.attr("missing", None)).exists()
    assert not query(tree, controls.attr("missing", value=False)).exists()
    assert query(tree, controls.has_attr("available").where(lambda node: not node.available)).exists()
    assert query(tree, controls.intersect(select(object).key("save"))).exists()
    assert not query(tree, controls.excluding(controls.key("save"))).exists()


class Editor(ui.Component):
    count: int = ui.state(0)

    @override
    def render(self) -> ui.LayoutNode:
        return ui.stack(ui.paragraph(str(self.count)), toolbar("save"))


class Screen(ui.Component):
    shown: bool = ui.state(True)

    @override
    def setup(self) -> None:
        self.editor = Editor()

    @override
    def render(self) -> ui.LayoutNode:
        if self.shown:
            return ui.stack(self.editor.keyed("primary"), self.editor.keyed("preview"))
        return ui.paragraph("closed")


def test_component_placements_keep_local_keys_and_owner_paths() -> None:
    component = Screen()
    rendered = render_component_tree(component)
    tree = index_tree(rendered)
    editors = query(tree, select(Editor)).all()
    assert [match.key for match in editors] == ["primary", "preview"]
    assert editors[0].node is editors[1].node
    save = select(s.Action).key("save")
    assert query(tree, save).count() == 2
    primary = query(tree, save, within=editors[0]).one()
    assert primary.owner == ROOT.child("primary")
    assert primary.qualified_key == ("primary", "save")
    assert query(tree, save.qualified_key("primary", "save")).one() == primary
    assert query(tree, select(Editor).key("preview").descendants(save)).one().owner == ROOT.child("preview")
    with pytest.raises(ValueError, match="ComponentTree"):
        index_tree(component)
    # Expanded nodes keep their placements, so authored keys and owners still resolve.
    assert query(index_tree(rendered.nodes), save.qualified_key("primary", "save")).one().owner == ROOT.child("primary")


def test_string_query_can_select_custom_component_placements() -> None:
    screen = Screen()
    tree = render_index(screen)
    primary = query(tree, 'Editor[key="primary"]', types={"Editor": Editor}).one()
    assert_type(primary, Match[object])
    assert primary.node is screen.editor
    assert query(tree, 'Action[key="save"]', within=primary).one().owner == ROOT.child("primary")


def test_live_queries_publish_only_delivered_trees_and_captures_stay_pinned() -> None:
    screen = Screen()
    runtime = ComponentRuntime(screen)
    editors = query(runtime.queries, select(Editor))
    assert editors.count() == 0
    first_render = runtime.prepare()
    assert editors.count() == 0
    runtime.commit(first_render)
    captured = editors.capture()
    original = captured.all()[0]
    assert captured.count() == 2

    screen.shown = False
    runtime.discard(runtime.prepare())
    assert editors.count() == 2
    runtime.commit(runtime.prepare())
    assert editors.count() == 0
    assert captured.count() == 2
    assert captured.all()[0] is original
    runtime.finish()
