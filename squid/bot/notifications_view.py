"""Manage notification channels, follows, and the notification inbox."""

from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any, cast, override
from uuid import UUID

import squid_ui as sl
import squid_ui.ext.discord as sd
import squid_ui_widgets as sp
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.edit_controller import EditController
from squid.bot.lookup import pick
from squid.bot.notification_text import notification_details, notification_summary
from squid.bot.submission.ui.drafts import DraftEditorScreen
from squid.bot.ui import CHROME, tr
from squid.core.actors import Actor
from squid.core.builds.domain.opening_filter import DoorOpeningFilter
from squid.core.edits.domain import EditValues, Revision
from squid.core.notifications.application import FollowedSubject, InboxEntry
from squid.core.notifications.domain import (
    NotificationMessage,
    NotificationPreferences,
    RecordSubscriptionFilter,
    SubscriptionKind,
    SubscriptionTarget,
    TagPredicate,
)
from squid.core.notifications.edits import (
    INBOX_EDIT,
    PREFERENCES_EDIT,
    SUBSCRIPTIONS_EDIT,
    SubscriptionTargetValues,
    inbox_target,
    notification_target,
)
from squid.core.pagination import FIRST_PAGE, Page, PageAnchor, PageSelector
from squid.core.records.domain import BuildKind, RecordCriterion, RecordVersionShortcut
from squid.core.suggestions.domain import Suggestion
from squid.core.tags.domain import TagValueType
from squid_i18n import md_tr
from squid_ui.ext.discord.target_types import ComponentsV2Target

MAX_LISTED = 25
"""Maximum subscriptions or inbox items offered by one Discord select."""


def _kind_label(kind: SubscriptionKind) -> sl.TextLike:
    match kind:
        case SubscriptionKind.CREATOR:
            return tr(t"bot-notifications-view-creator = Creator")
        case SubscriptionKind.RECORD:
            return tr(t"bot-notifications-view-record = Record")
        case SubscriptionKind.BUILD_SEARCH:
            return tr(t"notifications-saved-search = Saved search")
        case SubscriptionKind.RECORD_FILTER:
            return tr(t"bot-notifications-view-record-filter = Record filter")


class NotificationPanel(sl.Component[ComponentsV2Target, sd.Request[Any, RedstoneSquid]]):
    """Compose notification workflows with one revision-aware edit history."""

    def __init__(
        self,
        *,
        client: RedstoneSquid,
        actor: Callable[[], Awaitable[Actor]],
        account_id: int,
    ) -> None:
        self.account_id = account_id
        self.edits = EditController(client, actor, self._refresh)
        self.settings = NotificationSettings(self.edits, account_id)
        self.preferences = NotificationPreferencesControls(self.settings, self.edits)
        self.subscriptions = NotificationSubscriptions(self.settings, self.edits)
        self.inbox = NotificationInbox(self.edits)
        self.tabs = sp.Tabs(
            (
                sp.Tab("inbox", tr(t"notifications-tab-inbox = Inbox"), self.inbox),
                sp.Tab("following", tr(t"bot-notifications-view-following = Following"), self.subscriptions),
                sp.Tab("delivery", tr(t"notifications-tab-delivery = Delivery"), self.preferences),
            ),
            key="notification-tabs",
        )

    @override
    async def on_load(self) -> None:
        await self._refresh()

    async def _refresh(self) -> None:
        # Preferences and subscriptions share a revision; undo and redo refresh both.
        await self.settings.refresh()
        self.subscriptions.reconcile_selection()
        await self.inbox.refresh()

    @override
    def render(self) -> tuple[sl.LayoutNode[ComponentsV2Target, sd.Request[Any, RedstoneSquid]], ...]:
        following = len(self.settings.follows)
        unread = self.inbox.unread_count
        return (
            sl.note(md_tr(t"notifications-summary = {unread} unread · {following} follows")),
            self.tabs,
            *self.edits.refresh_controls(),
        )


class NotificationSettings(sl.Reactive):
    """The preferences and subscriptions snapshot sharing one persisted revision."""

    preferences: NotificationPreferences | None = sl.state(None)
    follows: tuple[FollowedSubject, ...] = sl.state(())

    def __init__(self, edits: EditController, account_id: int) -> None:
        self._edits = edits
        self._account_id = account_id

    async def refresh(self) -> None:
        snapshot = await (await self._edits.application()).notifications.editor_snapshot()
        self.preferences = snapshot.preferences
        self.follows = snapshot.follows

    async def save(self, kind: str, values: EditValues, label: sl.TextLike) -> None:
        revision = 0 if self.preferences is None else self.preferences.revision
        await self._edits.bind(kind, notification_target(self._account_id), revision).save(values, label)


class NotificationPreferencesControls(sl.Component[ComponentsV2Target, sd.Request[Any, RedstoneSquid]]):
    """Edit delivery preferences using the shared settings revision."""

    def __init__(self, settings: NotificationSettings, edits: EditController) -> None:
        self._settings = settings
        self.edits = edits

    @property
    def web_enabled(self) -> bool:
        return self._settings.preferences is not None and self._settings.preferences.web_enabled

    @property
    def dm_enabled(self) -> bool:
        return self._settings.preferences is not None and self._settings.preferences.dm_enabled

    @override
    def render(self) -> tuple[sl.LayoutNode[ComponentsV2Target, sd.Request[Any, RedstoneSquid]], ...]:
        suspension_note = self.suspension_note()
        return (
            sl.section(
                sl.paragraph(
                    tr(t"notifications-delivery-help = Choose your delivery channels. Changes save immediately.")
                ),
                suspension_note and sl.note(suspension_note),
                title=sl.heading(tr(t"notifications-delivery-heading = Where notifications arrive")),
            ),
            sl.actions(
                sl.toggle(
                    tr(t"bot-notifications-view-web-inbox = Web inbox"),
                    key="web",
                    on=self.web_enabled,
                    on_change=self._toggle_web,
                    tone=sl.Tone.SUCCESS if self.web_enabled else sl.Tone.NEUTRAL,
                ),
                sl.toggle(
                    tr(t"bot-notifications-view-discord-dms = Discord DMs"),
                    key="dm",
                    on=self.dm_enabled,
                    on_change=self._toggle_dm,
                    tone=sl.Tone.SUCCESS if self.dm_enabled else sl.Tone.NEUTRAL,
                ),
                key="delivery",
                overflow="menu",
            ),
        )

    async def _toggle_web(self, event: sd.ToggleEvent) -> None:
        await event.acknowledge()
        await self._save_preferences((event.value, self.dm_enabled))

    async def _toggle_dm(self, event: sd.ToggleEvent) -> None:
        await event.acknowledge()
        await self._save_preferences((self.web_enabled, event.value))

    async def _save_preferences(self, after: tuple[bool, bool]) -> None:
        await self._settings.save(
            PREFERENCES_EDIT,
            EditValues.of({"web_enabled": after[0], "dm_enabled": after[1]}),
            tr(t"notification-history-preferences = Change notification preferences"),
        )

    def suspension_note(self) -> sl.TextLike | None:
        if self._settings.preferences is None or self._settings.preferences.dm_suspended_at is None:
            return None
        return tr(
            t"notifications-dm-delivery-suspended = Discord rejected a DM, so DMs are "
            t"suspended until you re-enable them."
        )


class NotificationSubscriptions(sl.Component[ComponentsV2Target, sd.Request[Any, RedstoneSquid]]):
    """Own follow forms and the selection of subscriptions to remove."""

    selected_ids: tuple[str, ...] = sl.state(())
    filter_tag: Suggestion | None = sl.state(None)
    filter_tag_type: TagValueType = sl.state(TagValueType.TEXT)

    def __init__(self, settings: NotificationSettings, edits: EditController) -> None:
        self._settings = settings
        self.edits = edits

    def reconcile_selection(self) -> None:
        self.selected_ids = tuple(
            selected
            for selected in self.selected_ids
            if any(str(follow.subscription.id) == selected for follow in self._settings.follows)
        )

    @override
    def render(self) -> tuple[sl.LayoutNode[ComponentsV2Target, sd.Request[Any, RedstoneSquid]], ...]:
        follows = self._settings.follows
        windows: list[sl.LayoutNode[ComponentsV2Target, sd.Request[Any, RedstoneSquid]]] = []
        for start in range(0, len(follows), MAX_LISTED):
            shown = follows[start : start + MAX_LISTED]
            visible = tuple(str(follow.subscription.id) for follow in shown)
            windows.append(
                sl.choices(
                    *(
                        sl.choice(
                            self.describe(follow), key=str(follow.subscription.id), description=self.detail(follow)
                        )
                        for follow in shown
                    ),
                    key=f"unfollow-{start}",
                    selection=tuple(key for key in self.selected_ids if key in visible),
                    on_change=partial(self._selection_changed, visible),
                    minimum=0,
                    maximum=len(shown),
                ).unbreakable()
            )
        selection = (sl.paginated(*windows, key="follows", title="", page_size=1),) if windows else ()
        actions = sl.actions(
            sl.action(
                tr(t"bot-notifications-view-follow-creator = Follow creator"),
                self._follow_creator,
                key="follow-creator",
            ),
            sl.action(
                tr(t"bot-notifications-view-follow-record = Follow record"),
                self._follow_record,
                key="follow-record",
            ),
            sl.form_trigger(
                tr(t"bot-notifications-view-follow-matching-records = Follow matching records"),
                self._filter_form(),
                key="follow-filter",
                on_submit=partial(self._follow_filter, tag=self.filter_tag),
            ),
            bool(follows)
            and sl.action(
                tr(t"bot-notifications-view-unfollow-selected = Unfollow selected"),
                self._unfollow,
                key="unfollow_selected",
                tone=sl.Tone.DANGER,
                available=bool(self.selected_ids),
            ),
            key="subscription-actions",
            overflow="menu",
        )
        return (
            sl.section(
                sl.paragraph(
                    tr(
                        t"notifications-following-help = Follow creators or records to hear about new builds and records."
                    )
                ),
                not self._settings.follows
                and sl.note(tr(t"notifications-following-empty = Nothing followed yet. Add your first follow below.")),
                title=sl.heading(tr(t"notifications-following-heading = Your follows")),
            ),
            *selection,
            *((sl.note(self.filter_tag.label),) if self.filter_tag is not None else ()),
            sl.actions(
                sl.action(
                    tr(t"notification-choose-tag = Choose filter tag"),
                    self._choose_filter_tag,
                    key="filter-tag",
                ),
                sl.action(
                    tr(t"notification-clear-tag = Clear filter tag"),
                    self._clear_filter_tag,
                    key="clear-filter-tag",
                    available=self.filter_tag is not None,
                ),
                key="filter-tag-actions",
                overflow="menu",
            ),
            actions,
        )

    async def _selection_changed(self, visible: tuple[str, ...], event: sl.ChoiceEvent) -> None:
        self.selected_ids = tuple(key for key in self.selected_ids if key not in visible) + event.selected

    async def _unfollow(self, event: sd.PressEvent[RedstoneSquid]) -> None:
        await event.acknowledge()
        if self.selected_ids:
            await self._settings.save(
                SUBSCRIPTIONS_EDIT,
                EditValues.of({"states": {key: False for key in self.selected_ids}}),
                tr(t"notification-history-unfollow = Unfollow"),
            )

    async def _save_follow(self, target: SubscriptionTarget) -> None:
        await self._settings.save(
            SUBSCRIPTIONS_EDIT,
            EditValues.of({"create": SubscriptionTargetValues.of(target).model_dump(mode="json")}),
            tr(t"notification-history-follow = Follow"),
        )

    async def _follow_creator(self, event: sd.PressEvent[RedstoneSquid]) -> None:
        await pick(
            event,
            "creator_profiles",
            tr(t"notification-choose-creator = Choose a creator"),
            self._creator_picked,
            confirm=tr(t"notification-follow = Follow"),
        )

    async def _creator_picked(self, event: sd.ActionEvent, item: Suggestion) -> None:
        await self._save_follow(SubscriptionTarget(SubscriptionKind.CREATOR, creator_id=UUID(item.value)))
        await event.notice(tr(t"bot-notifications-view-following-that-creator = Following that creator."))

    async def _follow_record(self, event: sd.PressEvent[RedstoneSquid]) -> None:
        await pick(
            event,
            "record_titles",
            tr(t"notification-choose-record = Choose a record"),
            self._record_picked,
            confirm=tr(t"notification-follow = Follow"),
        )

    async def _record_picked(self, event: sd.ActionEvent, item: Suggestion) -> None:
        # The lookup carries the record ID, never a definition's.
        await self._save_follow(
            SubscriptionTarget(SubscriptionKind.RECORD, record_id=int(item.value), record_scope="all_time")
        )
        await event.notice(tr(t"bot-notifications-view-following-that-record = Following that record."))

    async def _choose_filter_tag(self, event: sd.PressEvent[RedstoneSquid]) -> None:
        await pick(event, "showcase_tag_ids", tr(t"notification-choose-tag = Choose filter tag"), self._tag_picked)

    async def _tag_picked(self, event: sd.ActionEvent, item: Suggestion) -> None:
        request = cast(sd.Request[Any, RedstoneSquid], event.context)
        definitions = await request.client.current_application().tags.public_definitions()
        tag = next((tag for tag in definitions if str(tag.id) == item.value), None)
        if tag is None:
            await event.notice(
                tr(t"notification-tag-unavailable = That tag is no longer available. Choose another tag.")
            )
            return
        self.filter_tag = item
        self.filter_tag_type = tag.value_type

    async def _clear_filter_tag(self, _event: sd.PressEvent[RedstoneSquid]) -> None:
        self.filter_tag = None

    async def _follow_filter(self, event: sd.SubmitEvent[RedstoneSquid], *, tag: Suggestion | None = None) -> None:
        build_kind = self._optional_text(event.values.get("build_kind"))
        criterion = self._optional_text(event.values.get("criterion"))
        version_scope = self._optional_text(event.values.get("version_scope"))
        tag_id = None if tag is None else int(tag.value)
        tag_value = cast(str | float | bool | None, event.values.get("tag_value"))
        if isinstance(tag_value, str):
            tag_value = tag_value.strip() or None
        opening = DoorOpeningFilter.parse(self._optional_text(event.values.get("opening")) or "")
        if opening.is_any and not any((build_kind, criterion, version_scope, tag_id is not None)):
            await event.notice(tr(t"notifications-record-filter-required = Choose at least one record filter."))
            return
        record_filter = RecordSubscriptionFilter(
            opening=opening,
            build_kinds=frozenset({build_kind}) if build_kind else frozenset(),
            criteria=frozenset({criterion}) if criterion else frozenset(),
            version_scopes=frozenset({version_scope}) if version_scope else frozenset(),
            tags=()
            if tag_id is None
            else (TagPredicate(tag_id, "present" if tag_value is None else "exact", tag_value),),
        )
        await self._save_follow(SubscriptionTarget(SubscriptionKind.RECORD_FILTER, record_filter=record_filter))
        await self._followed(
            event,
            tr(t"notifications-follow-filter-confirmation = Following records matching that filter."),
        )

    async def _followed(self, event: sd.SubmitEvent[RedstoneSquid], notice: sl.TextLike) -> None:
        await event.notice(notice)

    @staticmethod
    def _optional_text(value: object) -> str | None:
        text = str(value).strip() if value is not None else ""
        return text or None

    def _filter_form(self) -> sl.forms.FormSpec[sd.Request[Any, Any]]:
        value_fields: tuple[sl.forms.FormField[Any, Any], ...] = ()
        label = tr(t"bot-notifications-view-exact-tag-value = Exact tag value")
        if self.filter_tag is not None and self.filter_tag_type is not TagValueType.NONE:
            field: sl.forms.FormField[Any, Any]
            if self.filter_tag_type is TagValueType.BOOLEAN:
                field = sl.forms.ChoiceField(
                    key="tag_value",
                    label=label,
                    required=False,
                    options=(
                        sl.forms.ChoiceOption("true", tr(t"notification-tag-true = True"), value=True),
                        sl.forms.ChoiceOption("false", tr(t"notification-tag-false = False"), value=False),
                    ),
                )
            elif self.filter_tag_type is TagValueType.NUMERIC:
                field = sl.forms.FloatField(key="tag_value", label=label, required=False)
            else:
                field = sl.forms.TextField(key="tag_value", label=label, required=False, maximum=100)
            value_fields = (field,)
        return sl.forms.FormSpec[sd.Request[Any, Any]](
            tr(t"bot-notifications-view-follow-matching-records = Follow matching records"),
            (
                sl.forms.ChoiceField(
                    key="build_kind",
                    label=tr(t"bot-notifications-view-build-kind = Build kind"),
                    required=False,
                    options=tuple(
                        sl.forms.ChoiceOption(item.value, item.value.replace("_", " ").title(), item.value)
                        for item in BuildKind
                    ),
                ),
                sl.forms.ChoiceField(
                    key="criterion",
                    label=tr(t"bot-notifications-view-base-title = Record criterion"),
                    required=False,
                    options=tuple(
                        sl.forms.ChoiceOption(item.value, item.value.replace("_", " ").title(), item.value)
                        for item in RecordCriterion
                    ),
                ),
                sl.forms.ChoiceField(
                    key="version_scope",
                    label=tr(t"bot-notifications-view-version-scope = Version scope"),
                    required=False,
                    options=tuple(
                        sl.forms.ChoiceOption(item.value, item.value.replace("_", " ").title(), item.value)
                        for item in RecordVersionShortcut
                    ),
                ),
                sl.forms.TextField(
                    key="opening",
                    label=tr(t"notifications-opening = Door opening"),
                    description=tr(t"notifications-opening-examples = Try 3x3, 3-5x3 or square."),
                    required=False,
                    maximum=128,
                ),
                *value_fields,
            ),
        )

    @staticmethod
    def describe(follow: FollowedSubject) -> sl.TextLike:
        return follow.label or _kind_label(follow.subscription.kind)

    @staticmethod
    def detail(follow: FollowedSubject) -> sl.TextLike:
        return follow.filter_summary or _kind_label(follow.subscription.kind)


class NotificationInbox(sl.Component[ComponentsV2Target, sd.Request[Any, RedstoneSquid]]):
    """Own visible inbox items, selection, and read-state changes."""

    selected_inbox_ids: tuple[str, ...] = sl.state(())
    page: Page[InboxEntry] = sl.state(Page((), 0, None, None))
    _selector: PageSelector = sl.state(FIRST_PAGE)
    unread_count: int = sl.state(0)

    def __init__(self, edits: EditController) -> None:
        self.edits = edits

    async def refresh(self) -> None:
        notifications = (await self.edits.application()).notifications
        inbox = await notifications.inbox(selector=self._selector, page_size=MAX_LISTED)
        if self._selector != FIRST_PAGE and not inbox.page.items and inbox.page.total:
            # Retention or a visibility change can remove the page while the inbox is open.
            inbox = await notifications.inbox(page_size=MAX_LISTED)
        if inbox.page.prev is None:
            self._selector = FIRST_PAGE
        self.page = inbox.page
        self.unread_count = inbox.unread_count
        visible = {str(item.id) for item in self.page.items}
        self.selected_inbox_ids = tuple(selected for selected in self.selected_inbox_ids if selected in visible)

    async def _turn_page(self, anchor: PageAnchor | None, event: sd.PressEvent) -> None:
        if anchor is not None:
            await event.acknowledge()
            self._selector = anchor.selector()
            await self.refresh()

    @override
    def render(self) -> tuple[sl.LayoutNode[ComponentsV2Target, sd.Request[Any, RedstoneSquid]], ...]:
        if not self.page.items:
            return (
                sl.section(
                    sl.paragraph(
                        tr(t"notifications-inbox-empty-help = Follow creators or records in Following to get updates.")
                    ),
                    title=sl.heading(tr(t"notifications-inbox-empty = Your inbox is empty")),
                ),
            )
        navigation = []
        if self.page.prev or self.page.next:
            navigation.append(
                sl.action_row(
                    sl.action(
                        CHROME.newer,
                        partial(self._turn_page, self.page.prev),
                        key="newer",
                        available=self.page.prev is not None,
                    ),
                    sl.action(
                        CHROME.older,
                        partial(self._turn_page, self.page.next),
                        key="older",
                        available=self.page.next is not None,
                    ),
                )
            )
        return (
            sl.section(
                sl.note(
                    tr(
                        t"notifications-inbox-help = Select a notification to see details and open its build, or select several to change their read state."
                    )
                ),
                title=sl.heading(tr(t"notifications-inbox-heading = Recent notifications")),
            ),
            sl.choices(
                *(
                    sl.choice(
                        self._inbox_label(notification),
                        key=str(notification.id),
                        description=tr(t"bot-notifications-view-unread = Unread")
                        if notification.read_at is None
                        else tr(t"bot-notifications-view-read = Read"),
                    )
                    for notification in self.page.items
                ),
                key="inbox",
                selection=self.selected_inbox_ids,
                on_change=self._inbox_selection_changed,
                minimum=0,
                maximum=len(self.page.items),
            ),
            *navigation,
            *self._selected_details(),
            sl.actions(
                sl.action(
                    tr(t"bot-notifications-view-mark-selected-read = Mark selected read"),
                    self._mark_selected_read,
                    key="mark_selected_read",
                    available=bool(self.selected_inbox_ids),
                ),
                sl.action(
                    tr(t"bot-notifications-view-mark-selected-unread = Mark selected unread"),
                    self._mark_selected_unread,
                    key="mark_selected_unread",
                    available=bool(self.selected_inbox_ids),
                ),
                key="inbox-actions",
                overflow="menu",
            ),
        )

    async def _inbox_selection_changed(self, event: sd.ChoiceEvent) -> None:
        self.selected_inbox_ids = event.selected

    async def _mark_selected_read(self, event: sd.PressEvent) -> None:
        await self._set_selected_read_state(event, read=True)

    async def _mark_selected_unread(self, event: sd.PressEvent) -> None:
        await self._set_selected_read_state(event, read=False)

    async def _set_selected_read_state(self, event: sd.PressEvent, *, read: bool) -> None:
        await event.acknowledge()
        rows = tuple(row for row in self.page.items if str(row.id) in self.selected_inbox_ids)
        if not rows:
            return
        await self.edits.bind_many(
            INBOX_EDIT, tuple(Revision(inbox_target(row.id), row.revision) for row in rows)
        ).save(
            EditValues.of({"states": {str(row.id): read for row in rows}}),
            tr(t"notification-history-read = Change read state"),
        )

    @staticmethod
    def _inbox_label(notification: InboxEntry) -> sl.TextLike:
        return notification_summary(notification.message)

    def _selected_details(self) -> tuple[sl.LayoutNode[ComponentsV2Target, sd.Request[Any, RedstoneSquid]], ...]:
        if len(self.selected_inbox_ids) != 1:
            return ()
        notification = next((item for item in self.page.items if str(item.id) == self.selected_inbox_ids[0]), None)
        if notification is None:
            return ()
        details = sl.paragraph(notification_details(notification.message)).truncate()
        button = notification_action(notification.message)
        return (sl.cluster(details, sl.action_row(button)).unbreakable(),) if button else (details,)


def notification_action(message: NotificationMessage) -> sl.semantic.RoutedAction | None:
    """Open the notification's subject from either the inbox or its Discord DM."""
    if message.draft is not None:
        return sl.routed_action(
            tr(t"notifications-open-draft-button = Open draft"),
            DraftEditorScreen.open_draft.custom_id(draft_id=message.draft.id),
            key="open-draft",
        )
    if message.build is not None:
        return sl.routed_action(
            tr(t"notifications-open-build = Open build"),
            BuildBrowseScreen.open_detail.custom_id(build_id=message.build.id),
            key="open-build",
        )
    return None
