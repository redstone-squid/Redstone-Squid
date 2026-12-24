"""What /add puts in a build editor: catalogue choices such as patterns, and credits."""

from dataclasses import dataclass
from itertools import zip_longest
from typing import Any
from uuid import UUID

import anyio

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.submission.ui.sections import AnswerWorkspace
from squid.bot.utils.autocomplete import AUTOCOMPLETE_CHOICE_LIMIT, RESPONSE_BUDGET_SECONDS, BotInteraction, suggest
from squid.core.builds.domain.credits import Credit, CreditedName, CreditRole, read_credits
from squid.core.builds.form import FormField, ValueKind
from squid.core.concurrency import task_group
from squid.core.i18n import tr
from squid.core.suggestions.application import Candidate, rank
from squid_i18n import resolve_text


@dataclass(frozen=True, slots=True)
class Addition:
    """One value for one field: a catalogue option's value, or a credit."""

    field_id: str
    label: str
    value: str | Credit


class EditorAdditions:
    """Suggest and add values for an editor's catalogue and credit fields.

    Catalogue suggestions come from the build kind's option catalogue, so they match the
    editor's own menus. Credits come from known creators and, when the editor may nominate
    accounts, public profiles. Typed text that names nobody known becomes a new name credit.
    """

    def __init__(self, workspace: AnswerWorkspace) -> None:
        self.workspace = workspace

    def fields(self) -> list[FormField]:
        return [
            field
            for field in self.workspace.fields
            if field.value_kind is ValueKind.CREDIT_LIST
            or (field.value_kind is ValueKind.STRING_LIST and field.option_source is not None)
        ]

    async def suggest(self, interaction: BotInteraction, query: str) -> list[tuple[str, Addition]]:
        fields = self.fields()
        groups: list[list[tuple[str, Addition]]] = [[] for _ in fields]

        async def look_up(index: int, field: FormField) -> None:
            lookup = self._credits if field.value_kind is ValueKind.CREDIT_LIST else self._options
            groups[index] = await lookup(interaction, field, query)

        # Autocomplete must answer in time; fields that took too long are left out.
        with anyio.move_on_after(RESPONSE_BUDGET_SECONDS):
            async with task_group() as tasks:
                for index, field in enumerate(fields):
                    tasks.start_soon(look_up, index, field)
        # Alternate between fields so each shows its best matches.
        merged = [item for row in zip_longest(*groups) for item in row if item is not None]
        return merged[:AUTOCOMPLETE_CHOICE_LIMIT]

    async def _options(self, interaction: BotInteraction, field: FormField, query: str) -> list[tuple[str, Addition]]:
        assert field.option_source is not None
        ws = self.workspace
        options = ws.option_sets.get(field.option_source)
        if options is None:
            forms = interaction.client.current_application().submission_forms
            options = (await forms.options(field.option_source, ws.category, locale=None)).options
        present = set(self._chosen(field))
        candidates = [
            Candidate.create(option.value, option.label)
            for option in options
            if option.value not in present and ws.editions.allows(option.edition)
        ]
        return [
            (f"{match.label} ({field.label})", Addition(field.id, match.label, match.value))
            for match in rank(query, candidates, limit=AUTOCOMPLETE_CHOICE_LIMIT)
        ]

    async def _credits(self, interaction: BotInteraction, field: FormField, query: str) -> list[tuple[str, Addition]]:
        credited = {credit.name.casefold() for credit in read_credits(self.workspace.answers.get(field.id, []))}
        registry = interaction.client.current_application().suggestions.registry
        results: list[tuple[str, Addition]] = []
        sources = ("creators", "creator_profiles") if self.workspace.can_nominate_accounts else ("creators",)
        for source in sources:
            for match in (await suggest(interaction, registry.resolve(source), query, {})).items:
                if match.label.casefold() in credited:
                    continue
                profile = UUID(match.value) if source == "creator_profiles" else None
                credit = Credit(who=CreditedName(match.label), role=CreditRole.CREATOR, proposed_account_id=profile)
                results.append((f"{match.label} ({field.label})", Addition(field.id, match.label, credit)))
        name = query.strip()
        if (
            0 < len(name) <= 255
            and name.casefold() not in credited
            and all(addition.label.casefold() != name.casefold() for _, addition in results)
        ):
            localization = (await sd.request(interaction)).localization
            field_label = field.label
            label = resolve_text(tr(t"editor-add-new-name = {name} (new name in {field_label})"), localization).plain()
            credit = Credit(who=CreditedName(name), role=CreditRole.CREATOR)
            results.append((label, Addition(field.id, name, credit)))
        return results

    async def add(self, event: ui.ActionEvent[Any], addition: Addition, target: ui.TextLike) -> None:
        """Add `addition` to its field and reply with what happened."""
        ws = self.workspace
        field = next((field for field in self.fields() if field.id == addition.field_id), None)
        label = addition.label
        if field is None:
            await event.notice(tr(t"editor-add-field-gone = {target} no longer asks for {label}."))
            return
        if isinstance(addition.value, Credit):
            credits = tuple(read_credits(ws.answers.get(field.id, [])))
            if any(credit.name.casefold() == addition.value.name.casefold() for credit in credits):
                await event.notice(tr(t"editor-add-present = {target} already has {label}."))
                return
            values = [credit.to_json() for credit in (*credits, addition.value)]
        else:
            await ws.load_options((field,))
            assert field.option_source is not None
            options = ws.option_sets.get(field.option_source, ())
            option = next((option for option in options if option.value == addition.value), None)
            if option is None or not ws.editions.allows(option.edition):
                await event.notice(tr(t"editor-add-not-a-choice = {label} isn't a choice for {target}."))
                return
            chosen = self._chosen(field)
            if addition.value in chosen:
                await event.notice(tr(t"editor-add-present = {target} already has {label}."))
                return
            values = [*chosen, addition.value]
        await ws.save_values(event.transaction, {field.id: values})
        if ws.notice:
            await event.notice(ws.notice)
            return
        await event.notice(tr(t"editor-added = Added {label} to {target}."))

    def _chosen(self, field: FormField) -> list[str]:
        current = self.workspace.stored_answers.get(field.id)
        return [str(value) for value in current] if isinstance(current, list) else []
