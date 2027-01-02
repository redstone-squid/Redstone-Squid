<script lang="ts">
  import ArrowDown from "@lucide/svelte/icons/arrow-down";
  import ArrowUp from "@lucide/svelte/icons/arrow-up";
  import Ellipsis from "@lucide/svelte/icons/ellipsis";
  import Link from "@lucide/svelte/icons/link";
  import X from "@lucide/svelte/icons/x";
  import { isEqual } from "es-toolkit";
  import { tick, untrack } from "svelte";
  import { unwrap } from "@/api-client/api-error";
  import { BrowserApi } from "@/api-client/mutation";
  import { creatorGet, suggestionsGet } from "@/generated/sdk.gen";
  import * as m from "@/locales/messages.gen";
  import { handleFieldLabels, platformOptions } from "@/locales/people";
  import { parseUuid } from "@/navigation/query";
  import Text from "@/ui/content/Text.svelte";
  import Autocomplete from "@/ui/forms/Autocomplete.svelte";
  import HandleFields from "@/ui/forms/HandleFields.svelte";
  import { blankHandle } from "@/ui/forms/handle-rows";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { focusAfterRemoval } from "@/ui/lib/focus";
  import Menu from "@/ui/overlays/Menu.svelte";
  import {
    creditRoles,
    readCredits,
    readCreditDetails,
    type Credit,
    type FieldValue,
  } from "./draft-form";

  type Props = {
    label: string;
    detail?: string;
    requiredLabel?: string;
    baseUrl?: string;
    hint?: string;
    error?: string;
    disabled?: boolean;
    value: FieldValue;
    max?: number;
    onedit: (credits: Credit[]) => void;
  };
  let {
    label,
    detail,
    requiredLabel,
    baseUrl = "",
    hint,
    error,
    disabled = false,
    value,
    max,
    onedit,
  }: Props = $props();
  const id = $props.id();
  const api = $derived(new BrowserApi(baseUrl));
  const roles = creditRoles();
  let nextId = 0;
  function row(credit: Credit = { name: "", role: "creator" }) {
    const details = readCreditDetails(credit);
    return {
      id: nextId++,
      credit,
      ...details,
      expanded: typeof credit.display_role === "string" || details.handles.length > 0,
      /** Whether the linked person has an account, so only they change their page. */
      claimed: false,
    };
  }
  type Row = ReturnType<typeof row>;
  function rows(saved: Credit[]) {
    const result = saved.map(row);
    if (!disabled && (max === undefined || result.length < max)) result.push(row());
    return result;
  }
  let items = $state(untrack(() => rows(readCredits(value))));
  const filled = $derived(items.filter((item) => item.credit.name.trim() !== ""));
  function answers() {
    return filled.map(({ credit, handles, source }) => {
      const result: Credit = { ...credit, name: credit.name.trim() };
      const typed = handles.filter(({ text }) => text.trim() !== "");
      if (typed.length > 0)
        result.details = {
          handles: typed.map(({ platform, text }) => ({
            platform: platform === "" ? null : platform,
            text: text.trim(),
          })),
          source: source.trim(),
        };
      else delete result.details;
      if (typeof result.display_role === "string") {
        result.display_role = result.display_role.trim();
        if (result.display_role === "") delete result.display_role;
      }
      return result;
    });
  }
  /** The answer these rows last agreed with. Text still being typed is not in it yet. */
  let known = untrack(() => readCredits(value));
  $effect(() => {
    const saved = readCredits(value);
    if (isEqual(saved, known)) return;
    known = saved;
    items = rows(saved);
  });

  function change() {
    if (
      items.every((item) => item.credit.name.trim() !== "") &&
      (max === undefined || items.length < max)
    )
      items.push(row());
    known = answers();
    onedit(known);
  }
  function rename(item: Row, name: string) {
    if (item.credit.name === name) return;
    // Keep an explicit link through role edits, never through a change of identity.
    const { role, display_role } = item.credit;
    item.credit = { name, role, ...(typeof display_role === "string" ? { display_role } : {}) };
    if (name === "" && items.at(-1)?.credit.name === "" && items.at(-1) !== item) items.pop();
    change();
  }
  async function toggleDetails(item: Row) {
    item.expanded = !item.expanded;
    if (!item.expanded) return;
    if (item.handles.length === 0) item.handles = [blankHandle()];
    const id = item.credit.proposed_creator_id;
    if (typeof id !== "string") return;
    const found = await creatorGet({ client: api.client, path: { creator_id: id } });
    if (item.credit.proposed_creator_id === id) item.claimed = found.data?.claimed === true;
  }
  function move(item: Row, by: number) {
    const from = items.indexOf(item);
    items.splice(from, 1);
    items.splice(from + by, 0, item);
    change();
  }
  /** Focus the row that takes the removed one's place, since its menu button is gone. */
  async function remove(index: number) {
    items.splice(index, 1);
    change();
    await tick();
    const names = document
      .getElementById(id)
      ?.querySelectorAll<HTMLElement>('[name="credit-name"]');
    focusAfterRemoval([...(names ?? [])], index, null);
  }
  function anonymous(item: Row, kind: "unknown" | "common") {
    item.handles = [];
    item.credit = {
      name: kind === "unknown" ? m.recordsFilterUnknownCreator() : m.draftCreditCommon(),
      role: item.credit.role,
      kind,
    };
    change();
  }
</script>

<FieldGroup {id} {label} {requiredLabel} {detail} {hint} {error} {disabled} compound>
  {#each items as item, index (item.id)}
    {@const credit = item.credit}
    {@const named = credit.name.trim() !== ""}
    {@const person = m.draftCreditRow({ n: index + 1 })}
    {@const linked = credit.proposed_creator_id != null || credit.subject != null}
    <Layout gap="xs">
      <Layout pattern="cluster" align="center" gap="2xs">
        <div class="min-w-0 flex-1 basis-36">
          <Autocomplete
            label={m.draftCreditName()}
            labelVisibility="hidden"
            name="credit-name"
            width="full"
            maxlength={120}
            {disabled}
            placeholder={m.draftCreditSearch()}
            icon={linked ? Link : undefined}
            bind:value={() => credit.name, (name) => rename(item, name)}
            labels={{
              suggestions: m.searchSuggestions(),
              loading: m.draftLoadingOptions(),
              error: m.searchSuggestionError(),
              noResults: m.draftCreditPlain(),
              count: (count) => m.buildVersionsSuggestionCount({ count }),
            }}
            load={async (q, _cursor, signal) => ({
              items: unwrap(
                await suggestionsGet({
                  client: api.client,
                  path: { source: "people" },
                  query: { q },
                  signal,
                }),
              ).items,
            })}
            onChoose={(chosen) => {
              item.handles = [];
              item.source = "";
              item.claimed = false;
              item.credit = {
                name: chosen.label,
                role: credit.role,
                ...(parseUuid(chosen.value) !== undefined
                  ? { proposed_creator_id: chosen.value }
                  : {}),
                ...(typeof credit.display_role === "string"
                  ? { display_role: credit.display_role }
                  : {}),
              };
              change();
              return chosen.label;
            }}
          />
        </div>
        {#if named}
          <SelectField
            label={m.draftCreditRole()}
            labelVisibility="hidden"
            {disabled}
            options={roles}
            value={credit.role}
            onchange={(event) => {
              credit.role = event.currentTarget.value;
              change();
            }}
          />
        {/if}
        {#if !disabled}
          <Menu
            label={person}
            trigger={{
              label: person,
              icon: Ellipsis,
              iconOnly: true,
              variant: "quiet",
              size: "sm",
            }}
            items={named
              ? [
                  { label: m.draftCreditDetails(), onSelect: () => void toggleDetails(item) },
                  ...(linked
                    ? [
                        {
                          label: m.draftCreditUnlink(),
                          onSelect: () => {
                            const { name, role, display_role } = credit;
                            item.credit = {
                              name,
                              role,
                              ...(typeof display_role === "string" ? { display_role } : {}),
                            };
                            change();
                          },
                        },
                      ]
                    : []),
                  ...(filled.length > 1
                    ? [
                        {
                          label: m.draftCreditMoveUp({ row: person }),
                          icon: ArrowUp,
                          disabled: index === 0,
                          onSelect: () => move(item, -1),
                        },
                        {
                          label: m.draftCreditMoveDown({ row: person }),
                          icon: ArrowDown,
                          disabled: index >= filled.length - 1,
                          onSelect: () => move(item, 1),
                        },
                      ]
                    : []),
                  {
                    label: m.draftCreditRemove({ row: person }),
                    icon: X,
                    danger: true,
                    onSelect: () => void remove(index),
                  },
                ]
              : [
                  {
                    label: m.recordsFilterUnknownCreator(),
                    onSelect: () => anonymous(item, "unknown"),
                  },
                  { label: m.draftCreditCommon(), onSelect: () => anonymous(item, "common") },
                ]}
          />
        {/if}
      </Layout>
      {#if named && item.expanded}
        {#if linked}
          <TextField
            label={m.draftCreditNameHere()}
            maxlength={120}
            {disabled}
            value={credit.name}
            onchange={(event) => {
              const name = event.currentTarget.value.trim();
              if (name !== "") credit.name = name;
              change();
            }}
          />
        {/if}
        <TextField
          label={m.draftCreditPart()}
          maxlength={100}
          placeholder={m.draftCreditPartExample()}
          {disabled}
          value={typeof credit.display_role === "string" ? credit.display_role : ""}
          oninput={(event) => {
            credit.display_role = event.currentTarget.value;
            change();
          }}
        />
        {#if item.claimed}
          <Text size="sm" tone="muted">{m.draftCreditManaged()}</Text>
        {:else if credit.kind !== "unknown" && credit.kind !== "common"}
          <HandleFields
            bind:rows={item.handles}
            labels={handleFieldLabels()}
            platforms={platformOptions()}
            {disabled}
            onedit={change}
          />
          {#if item.handles.some(({ text }) => text.trim() !== "")}
            <TextField
              label={m.personSource()}
              hint={m.personSourceHint()}
              maxlength={1000}
              {disabled}
              bind:value={item.source}
              onchange={change}
            />
          {/if}
        {/if}
      {/if}
    </Layout>
  {/each}
</FieldGroup>
