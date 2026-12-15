"""Stage, validate, and preview creator profile edits before saving."""

from collections.abc import Awaitable, Callable, Iterable, Mapping
from typing import Any, cast, override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.accounts.profile_render import own_profile_fields
from squid.bot.edit_history import history_actions
from squid.bot.ui import tr
from squid.core.accounts.domain import (
    MAX_BIO_LENGTH,
    MAX_DISPLAY_NAME_LENGTH,
    MAX_LINK_LABEL_LENGTH,
    MAX_LINK_URL_LENGTH,
    MAX_PROFILE_LINKS,
    MAX_PRONOUNS_LENGTH,
    ProfileLink,
    ProfileUpdate,
)
from squid.core.accounts.models import AccountProfile
from squid.core.errors import ValidationError
from squid_i18n import md_tr
from squid_ui.ext.discord import PressEvent, Request
from squid_ui.ext.discord.target_types import ComponentsV2Target


def _link_count(count: int) -> ui.text.Text:
    return md_tr(t"account-view-links = {count} links")


class ProfileEditor(ui.Component[ComponentsV2Target, Request]):
    """Own a profile draft and its local history until save or cancel."""

    _active: bool = ui.state(True)
    history = ui.runtime.history(limit=20)

    def __init__(
        self,
        profile: AccountProfile,
        *,
        save: Callable[[ProfileUpdate], Awaitable[None]],
        close: Callable[[], None],
    ) -> None:
        self._profile = profile
        self._save = save
        self._close = close
        self.editor = self._build_profile_editor()

    @override
    def render(self) -> ui.LayoutNode[ComponentsV2Target, Request]:
        return self.editor

    def _layout(
        self, view: widgets.EditorControls[ComponentsV2Target, Request]
    ) -> ui.DocumentLike[ComponentsV2Target, Request]:
        return view.render(
            footer=ui.action_row(
                view.save(),
                view.back(),
                *history_actions(self.history),
                ui.action(tr(t"account-view-cancel = Cancel"), self._cancel, key="cancel-profile-edit"),
                key="profile-editor-actions",
            )
        )

    async def _cancel(self, event: PressEvent) -> None:
        self._active = False
        self._close()
        event.transaction.after_commit(lambda _: self.history.clear())

    def _build_profile_editor(self) -> widgets.ComponentDriver[widgets.EditorState, ComponentsV2Target, Request]:
        profile_section = widgets.EditorSection.from_form(
            "profile",
            tr(t"account-view-profile = Profile"),
            ui.forms.FormSpec[Request[Any, Any]](
                tr(t"account-view-edit-profile = Edit profile"),
                (
                    ui.forms.TextField(
                        key="display_name",
                        label=tr(t"account-view-display-name = Display name"),
                        required=False,
                        maximum=MAX_DISPLAY_NAME_LENGTH,
                    ),
                    ui.forms.TextField(
                        key="pronouns",
                        label=tr(t"account-view-pronouns = Pronouns"),
                        required=False,
                        maximum=MAX_PRONOUNS_LENGTH,
                    ),
                    ui.forms.TextAreaField(
                        key="bio",
                        label=tr(t"account-view-bio = Bio"),
                        required=False,
                        maximum=MAX_BIO_LENGTH,
                    ),
                ),
            ),
        )
        links = widgets.CollectionEditor(
            tr(t"account-view-links-2 = Links"),
            create=ui.forms.FormSpec[Request[Any, Any]](
                tr(t"account-view-profile-link = Profile link"),
                (
                    ui.forms.TextField(
                        key="label",
                        label=tr(t"account-view-label = Label"),
                        maximum=MAX_LINK_LABEL_LENGTH,
                    ),
                    ui.forms.TextField(
                        key="url",
                        label=tr(t"account-view-https-url = HTTPS URL"),
                        maximum=MAX_LINK_URL_LENGTH,
                    ),
                ),
                validator=self._validate_link,
            ),
            label=lambda value: str(value["label"]),
            minimum=0,
            maximum=MAX_PROFILE_LINKS,
        )
        links_section = widgets.EditorSection.from_machine(
            "links",
            tr(t"account-view-links-2 = Links"),
            links,
            load=lambda value: links.initial_from(cast(Iterable[Mapping[str, object]], value)),
            dump=links.values,
            summary=lambda value: _link_count(len(value)),
            issues=lambda state: (ui.forms.FormError(message) for message in links.errors(state)),
        )
        editor = widgets.Editor[ComponentsV2Target, Request](
            tr(t"account-view-edit-your-creator-page = Edit your creator page"),
            (profile_section, links_section),
            preview=self._profile_preview,
            commit_label=tr(t"account-view-save-profile = Save profile"),
            validate=self._validate_profile_editor,
            layout=self._layout,
        )
        initial: widgets.EditorValues = {
            "profile": {
                "display_name": self._profile.display_name,
                "pronouns": self._profile.pronouns,
                "bio": self._profile.bio,
            },
            "links": tuple({"label": link.label, "url": link.url} for link in self._profile.links),
        }
        self.history.clear()
        driver = editor.build_component(initial=initial, on_commit=self._profile_committed)
        driver.track(
            self.history,
            label=tr(t"account-history-profile-draft = Edit profile draft"),
            select=editor.values,
            restore=editor.restore_values,
            enabled=lambda: self._active,
        )
        return driver

    def _validate_link(self, values: Mapping[str, object]) -> tuple[ui.forms.FormIssue, ...]:
        try:
            ProfileLink.parse(str(values["label"]), str(values["url"]))
        except ValidationError as error:
            return (ui.forms.FormError(error.public_text()),)
        return ()

    def _raw_profile_update(self, values: widgets.EditorValues) -> ProfileUpdate:
        profile = cast(Mapping[str, object], values["profile"])
        links = cast(Iterable[Mapping[str, object]], values["links"])
        return ProfileUpdate(
            display_name=cast(str | None, profile["display_name"]),
            pronouns=cast(str | None, profile["pronouns"]),
            bio=cast(str | None, profile["bio"]),
            links=tuple(ProfileLink(str(link["label"]), str(link["url"])) for link in links),
        )

    def _profile_update(self, values: widgets.EditorValues) -> ProfileUpdate:
        return self._raw_profile_update(values).validated()

    def _validate_profile_editor(self, values: widgets.EditorValues) -> tuple[ui.forms.FormIssue, ...]:
        try:
            self._profile_update(values)
        except ValidationError as error:
            return (ui.forms.FormError(error.public_text()),)
        return ()

    def _profile_preview(self, values: widgets.EditorValues) -> ui.LayoutNode[ComponentsV2Target, Request]:
        draft = self._raw_profile_update(values).apply(self._profile)
        fields = own_profile_fields(draft)
        return ui.section(
            draft.bio and ui.paragraph(draft.bio).truncate(),
            ui.fields(*fields) if fields else None,
            title=ui.heading(draft.display_name or tr(t"account-view-your-account = Your account")),
        )

    async def _profile_committed(
        self,
        event: widgets.TransitionEvent[widgets.EditorState, Request],
        values: widgets.EditorValues,
        _changed: frozenset[str],
    ) -> None:
        await self._save(self._profile_update(values))
        self.history.clear()
        self._active = False
        self._close()
        await event.source.notice(tr(t"account-view-profile-saved = Profile saved."))
