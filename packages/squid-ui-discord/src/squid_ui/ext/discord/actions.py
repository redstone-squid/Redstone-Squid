"""Carry portable action responses through a mounted Discord interaction.

ActionResponder gives the event its acknowledgement, notice, and form operations while
retaining the originating MessageRoot. Mounted forms return through dispatch_submit,
which evaluates the schema and applies the root's action policy. Closure and on_success
work are recorded during the handler, then accepted only after its transaction commits.
"""

import asyncio
from collections.abc import Awaitable, Callable
from functools import partial
from typing import TYPE_CHECKING, Any, override

import discord
from squid_reactivity.operations import Cancelled
from squid_reactivity.transactions import Transaction, TransactionCommit, TransactionContext
from squid_ui.content.text import TextLike, capture_label, discord_text, resolve_text, strong
from squid_ui.errors import FailureCollector
from squid_ui.ext.discord import delivery as deliver
from squid_ui.ext.discord.acknowledgement import defer_once
from squid_ui.ext.discord.conformance import conform
from squid_ui.ext.discord.form_planning import DiscordFormPlan
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.messages.payload import MessagePayload
from squid_ui.ext.discord.modal import build_form_modal, render_form_modal
from squid_ui.interactions import ActionEvent, ActionMode, Visibility
from squid_ui.interactions.forms import FieldError, FormField, FormIssue, FormLike, FormSpec, SubmitHandler
from squid_ui.runtime.continuations import PostCommitOperation

if TYPE_CHECKING:
    from squid_ui.ext.discord.messages.root import AnyMessageRoot
    from squid_ui.runtime.histories import HistoryRecorder


class ActionResponder:
    """Translate portable response intents onto one Discord interaction."""

    def __init__(
        self,
        interaction: discord.Interaction,
        message_root: AnyMessageRoot,
        selected_entities: tuple[object, ...] = (),
    ) -> None:
        self.interaction = interaction
        self.message_root = message_root
        self.selected_entities = selected_entities
        self._action_active = False
        self._transaction_context: TransactionContext | None = None
        self._transaction: Transaction | None = None
        self._finish_requested = False
        self._finish_accepted = False
        self._after_commit: list[PostCommitOperation[Any]] = []
        self._committed: TransactionCommit | None = None

    async def acknowledge(self) -> None:
        await defer_once(self.interaction)

    async def notice(self, text: TextLike, *, visibility: Visibility = Visibility.PRIVATE) -> None:
        resolved = discord_text(resolve_text(text, self.message_root.localization))
        await deliver.respond_text(self.interaction, resolved, ephemeral=visibility is Visibility.PRIVATE)

    async def send_modal(self, modal: discord.ui.Modal) -> None:
        """Present a form, stated in Discord's own types.

        Not part of `ui.ActionResponder`: a form's payload is a frontend object, so no
        portable protocol can type it. Application handlers use `await event.context.form(...)`.
        """
        if self.interaction.response.is_done():
            message = "Discord modals must be the interaction's initial response"
            raise RuntimeError(message)
        await self.interaction.response.send_modal(modal)

    async def present_form(
        self,
        form: FormLike,
        *,
        key: str = "form",
        on_submit: SubmitHandler | None = None,
        mode: ActionMode | None = None,
        label: TextLike = "",
        record: HistoryRecorder | None = None,
    ) -> None:
        """Present a form through this mount, using its title as the default edit label."""
        spec = FormSpec.of(form, on_submit=on_submit, mode=mode)
        if record is not None:
            if spec.mode is ActionMode.PARALLEL_READ:
                message = "a parallel-read form submission cannot record history"
                raise ValueError(message)
            label = capture_label(label or spec.title)
        current = self.message_root.plan
        binding = None if current is None else current.form_bindings.get(key)
        modal = self._form_modal(
            spec,
            key,
            self.message_root.generation,
            label,
            record,
            unavailable=None if binding is None else binding.unavailable,
        )
        await self.send_modal(modal)

    def _form_modal(
        self,
        spec: FormSpec,
        key: str,
        generation: int,
        label: TextLike,
        record: HistoryRecorder | None,
        *,
        unavailable: TextLike | None = None,
    ) -> discord.ui.Modal:
        handler = spec.on_submit
        assert handler is not None, "only presentable specs reach a modal"

        async def submit(interaction: discord.Interaction, values: dict[str, object]) -> None:
            try:
                await self.message_root.dispatch_submit(
                    key,
                    interaction,
                    spec,
                    values,
                    handler,
                    mode=spec.mode,
                    generation=generation,
                    label=label,
                    record=record,
                    unavailable=unavailable,
                )
            except Exception as error:
                await self.message_root._dispatch_failed(interaction, error, f"form:{key}")

        current = self.message_root.plan
        prepared = None if current is None else current.form_plans.get(key)
        # Equal rather than identical: each handler-binding pass scopes the declared spec afresh.
        if (
            isinstance(prepared, DiscordFormPlan)
            and prepared.spec == spec
            and prepared.localization == self.message_root.localization
            and prepared.limits == self.message_root.limits.components
            and prepared.strict == self.message_root.strict
        ):
            return render_form_modal(prepared, on_submit=submit, timeout=self.message_root.timeout)
        return build_form_modal(
            spec,
            on_submit=submit,
            timeout=self.message_root.timeout,
            localization=self.message_root.localization,
            limits=self.message_root.limits.components,
            strict=self.message_root.strict,
            adapter=self.message_root.target.adapter,
        )

    async def retry_form(
        self,
        spec: FormSpec,
        errors: tuple[FormIssue, ...],
        *,
        key: str,
        generation: int,
        actor_id: int,
        label: TextLike,
        record: HistoryRecorder | None,
        unavailable: TextLike | None = None,
    ) -> None:
        """Render validation errors with a button that reopens the attempted form.

        ``spec`` must carry the handler and mode that the reopened form submits to.
        """
        lines: list[str] = []
        root = self.message_root
        labels = {field.key: field.label or field.key for field in spec.items if isinstance(field, FormField)}
        for error in errors:
            message = error.message
            if isinstance(error, FieldError):
                field_label = ", ".join(
                    resolve_text(labels.get(field.key, field.key), root.localization).plain() for field in error.fields
                )
                message = strong(f"{field_label}:") + " " + message
            lines.append(discord_text(resolve_text(message, root.localization)))
        retry = _RetryButton(
            root=root,
            owner_id=actor_id,
            modal=partial(
                self._form_modal,
                spec,
                key,
                generation,
                label,
                record,
                unavailable=unavailable,
            ),
        )
        view = discord.ui.LayoutView(timeout=300)
        view.add_item(discord.ui.TextDisplay("\n".join(lines)))
        view.add_item(discord.ui.ActionRow(retry))
        # Validation feedback always uses a V2 view, even on a classic mount.
        limits = root.limits if isinstance(root.limits, V2Limits) else V2Limits(components=root.limits.components)
        conform(view, strict=root.strict, limits=limits)
        destination = deliver.respond_to(self.interaction, ephemeral=True, adapter=root.target.adapter)
        await destination(MessagePayload.components_v2(view))

    async def redirect(self, url: str) -> None:
        await self.notice(url)

    def finish_on_success(self) -> None:
        """Request closure once this action succeeds and its changes are accepted.

        This records an intent without waiting for delivery or cleanup. A failed or
        cancelled handler discards it. The dispatcher performs shutdown outside the
        transaction, so cleanup errors cannot roll back a successful action.
        """
        if not self._action_active:
            message = "An event's close request is only available during its action handler"
            raise RuntimeError(message)
        self._finish_requested = True

    def invalidate(self) -> None:
        self.message_root.invalidate()

    def on_success[ValueT](
        self, callback: Callable[[], Awaitable[ValueT]], *, name: str | None = None
    ) -> PostCommitOperation[ValueT]:
        """Register a host-owned operation to run once this action succeeds."""
        if not self._action_active:
            message = "Register success callbacks during the event's action handler"
            raise RuntimeError(message)
        if self._transaction is None or self._transaction.context is not self._transaction_context:
            message = "after-commit work requires a dispatcher-owned transaction, not a nested dispatch"
            raise RuntimeError(message)
        host = self.message_root.config.execution_host
        if host is None:
            message = "after-commit work requires a running UIExecutionHost"
            raise RuntimeError(message)
        host._require_running()
        operation = PostCommitOperation(
            callback,
            name=name or getattr(callback, "__qualname__", type(callback).__qualname__),
        )
        assert self._transaction is not None
        self._transaction.after_commit(self._record_commit)
        self._transaction.after_rollback(operation._discard)
        self._after_commit.append(operation)
        return operation

    def _record_commit(self, commit: TransactionCommit) -> None:
        self._committed = commit

    def _start_after_commit(self) -> None:
        """Start accepted operations after dispatch has released its action lock."""
        commit, self._committed = self._committed, None
        if commit is None:
            return
        host = self.message_root.config.execution_host
        assert host is not None
        for operation in self._after_commit:
            operation._commit(commit, host)

    async def _wait_after_commit(self, failures: FailureCollector) -> None:
        for operation in self._after_commit:
            try:
                await operation.wait()
            except asyncio.CancelledError:
                caller = asyncio.current_task()
                if caller is not None and caller.cancelling():
                    raise
                if not isinstance(operation.status, Cancelled):
                    raise
                failures.errors.append(RuntimeError("an after-commit operation was cancelled"))
            except Exception as error:
                failures.errors.append(error)


def _responder(event: ActionEvent) -> ActionResponder:
    """Return the Discord responder behind a portable action event.

    Transport adapters and guards also serve standalone roots without an installed runtime.
    Application handlers resolve a request instead.

    Raises:
        LookupError: The event came from a frontend other than Discord.
    """
    found = event.responder
    if not isinstance(found, ActionResponder):
        frontend = event.metadata.get("frontend", type(found).__name__)
        message = f"this event came from frontend {frontend!r}, not Discord"
        # LookupError, not TypeError: the argument is a valid event, the Discord fact is just absent.
        raise LookupError(message)  # noqa: TRY004
    return found


class _RetryButton(discord.ui.Button[discord.ui.LayoutView]):
    def __init__(self, *, root: AnyMessageRoot, owner_id: int, modal: Callable[[], discord.ui.Modal]) -> None:
        super().__init__(label=resolve_text(root.chrome.retry, root.localization).plain())
        self.denied = discord_text(resolve_text(root.chrome.not_yours, root.localization))
        self.owner_id = owner_id
        self.modal = modal

    @override
    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await deliver.respond_text(interaction, self.denied, ephemeral=True)
            return
        await interaction.response.send_modal(self.modal())
