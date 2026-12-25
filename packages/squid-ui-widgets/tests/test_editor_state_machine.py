"""Form and nested-machine sections under one editor commit boundary."""

from collections.abc import Mapping

import pytest

import squid_ui as ui
import squid_ui_widgets as widgets
from squid_ui import testing as engine
from squid_ui.authoring.semantic import Action, FormTrigger
from squid_ui.routing import RouteRef
from squid_ui.runtime.expansion import render_static_document
from squid_ui.selectors import index_tree, query, select


def _profile_section() -> widgets.EditorSection[tuple[tuple[str, object], ...], widgets.FormValues, ui.RenderTarget]:
    return widgets.EditorSection.from_form(
        "profile",
        "Profile",
        ui.forms.FormSpec(
            "Profile",
            (
                ui.forms.TextField(key="name", label="Name"),
                ui.forms.TextField(key="bio", label="Bio", required=False),
            ),
        ),
    )


def test_section_keys_are_validated_as_action_segments() -> None:
    with pytest.raises(ValueError, match=r"EditorSection.key must not contain ':'"):
        widgets.EditorSection.from_form(
            "bad:key",
            "Bad",
            ui.forms.FormSpec("Bad", (ui.forms.TextField(key="value", label="Value"),)),
        )


def test_direct_section_actions_reject_extra_segments() -> None:
    editor = widgets.Editor("Account", (_profile_section(),))

    assert editor.transition(editor.initial_state, "edit:profile:extra") == editor.initial_state
    assert editor.form_for(editor.initial_state, "submit:profile:extra") is None


def test_form_section_prefills_stages_and_explicitly_commits() -> None:
    section = _profile_section()
    editor = widgets.Editor("Account", (section,))
    initial = editor.initial_from({"profile": {"name": "Old", "bio": None}})

    form = editor.form_for(initial, "submit:profile")
    assert form is not None
    assert form.prefill == {"name": "Old", "bio": None}

    staged = editor.transition(initial, "submit:profile", submitted={"name": "New", "bio": "Hello"})
    committed = editor.transition(staged, "save")

    restored = editor.restore_values(staged, editor.values(initial))
    assert restored == initial
    assert editor.restore_values(restored, editor.values(staged)) == staged
    assert editor.dirty_sections(staged) == frozenset({"profile"})
    assert section.value(staged) == {"name": "New", "bio": "Hello"}
    assert editor.dirty_sections(committed) == frozenset()
    assert editor.committed_values(committed)["profile"] == {"name": "New", "bio": "Hello"}


async def test_immediate_commit_reports_complete_values_and_all_changed_keys() -> None:
    commits: list[tuple[widgets.EditorValues, frozenset[str]]] = []

    async def committed(
        _event: widgets.TransitionEvent[widgets.EditorState],
        values: widgets.EditorValues,
        changed: frozenset[str],
    ) -> None:
        commits.append((values, changed))

    editor = widgets.Editor("Account", (_profile_section(),), commit=widgets.CommitMode.IMMEDIATE)
    component = editor.build_component(
        initial={"profile": {"name": "Old", "bio": None}},
        on_commit=committed,
    )
    state = editor.transition(
        component.machine_state,
        "submit:profile",
        submitted={"name": "New", "bio": None},
    )
    previous = component.machine_state
    component.machine_state = state
    assert component.on_change is not None
    await component.on_change(widgets.TransitionEvent(engine.press_event(), "submit:profile", previous, state))

    assert commits[-1][0]["profile"] == {"name": "New", "bio": None}
    assert commits[-1][1] == frozenset({"profile"})


def test_invalid_immediate_edit_stays_staged_until_aggregate_becomes_valid() -> None:
    def validate(values: widgets.EditorValues) -> tuple[ui.forms.FormIssue, ...]:
        profile = values["profile"]
        assert isinstance(profile, Mapping)
        return () if profile["name"] else (ui.forms.FormError("Name is required."),)

    editor = widgets.Editor(
        "Account",
        (_profile_section(),),
        commit=widgets.CommitMode.IMMEDIATE,
        validate=validate,
    )
    initial = editor.initial_from({"profile": {"name": "Old", "bio": None}})
    invalid = editor.transition(initial, "submit:profile", submitted={"name": "", "bio": None})
    valid = editor.transition(invalid, "submit:profile", submitted={"name": "New", "bio": None})

    assert editor.dirty_sections(invalid) == frozenset({"profile"})
    assert editor.committed_values(invalid)["profile"] == {"name": "Old", "bio": None}
    assert editor.dirty_sections(valid) == frozenset()


def _collection_section() -> tuple[
    widgets.CollectionEditor,
    widgets.EditorSection[widgets.CollectionState, tuple[widgets.FormValues, ...], ui.RenderTarget],
]:
    collection = widgets.CollectionEditor(
        "Links",
        create=ui.forms.FormSpec("Link", (ui.forms.TextField(key="name", label="Name"),)),
        label=lambda value: str(value["name"]),
        window_size=1,
    )

    def load(value: tuple[widgets.FormValues, ...]) -> widgets.CollectionState:
        return collection.initial_from(value)

    section = widgets.EditorSection.from_machine(
        "links",
        "Links",
        collection,
        load=load,
        dump=collection.values,
        summary=lambda value: f"{len(value)} links",
        issues=lambda state: (ui.forms.FormError(message) for message in collection.errors(state)),
    )
    return collection, section


def test_nested_pattern_navigation_is_not_dirty_but_value_changes_are() -> None:
    _collection, section = _collection_section()
    editor = widgets.Editor("Account", (section,))
    state = editor.initial_from({"links": ({"name": "A"}, {"name": "B"})})
    state = editor.transition(state, "edit:links")

    paged = editor.transition(state, "section:links:page:next")
    added = editor.transition(paged, "section:links:add", submitted={"name": "C"})

    assert paged.editing == "links"
    assert editor.dirty_sections(paged) == frozenset()
    assert editor.dirty_sections(added) == frozenset({"links"})
    assert tuple(dict(value) for value in section.value(added)) == (
        {"name": "A"},
        {"name": "B"},
        {"name": "C"},
    )


def test_nested_forms_keep_router_shell_parity() -> None:
    _collection, section = _collection_section()
    editor = widgets.Editor("Account", (section,))
    state = editor.transition(editor.initial_state, "edit:links")
    routes: list[widgets.TransitionRoute[widgets.EditorState]] = []

    def route(request: widgets.TransitionRoute[widgets.EditorState]) -> RouteRef:
        routes.append(request)
        return RouteRef(f"editor:{len(routes)}")

    rendered = widgets.RouteDriver(route).render(editor, state)

    assert query(index_tree(rendered), select(Action).key("editor.links.add")).exists()
    mounted = engine.render_index(editor.build_component(initial=state))
    assert query(mounted, select(FormTrigger).key("editor.links.add")).exists()
    request = next(route for route in routes if route.action == "section:links:add")
    assert request.phase == "input"
    assert editor.form_for(state, "section:links:add") is not None


def test_editor_render_shows_unsaved_status_and_gates_save_on_validation() -> None:
    editor = widgets.Editor(
        "Account",
        (_profile_section(),),
        validate=lambda _values: (ui.forms.FormError("Not ready"),),
    )
    staged = editor.transition(
        editor.initial_from({"profile": {"name": "Old", "bio": None}}),
        "submit:profile",
        submitted={"name": "New", "bio": None},
    )

    tree = engine.render_index(editor.build_component(initial=staged))
    save = query(tree, select(Action).key("editor.save")).one().node

    assert not save.available
    assert query(tree, "FormTrigger").exists()


def test_nested_machine_keeps_document_assets_and_key_in_both_drivers(monkeypatch: pytest.MonkeyPatch) -> None:
    collection, section = _collection_section()
    asset = ui.file(b"attachment", filename="links.txt")
    nested = ui.Document((ui.paragraph("Link details"),), assets=(asset,), key="link-detail")
    monkeypatch.setattr(collection, "render", lambda _state, _controls: nested)
    editor = widgets.Editor("Account", (section,))
    editing = editor.transition(editor.initial_state, "edit:links")

    for result in (
        render_static_document(editor.build_component(initial=editing), ui.text.NEUTRAL),
        widgets.RouteDriver(lambda _request: RouteRef("route")).render(editor, editing),
    ):
        document = ui.Document.of(result)
        assert document.assets == (asset,)
        assert document.key == "link-detail"
        assert "Link details" in engine.texts(document)
