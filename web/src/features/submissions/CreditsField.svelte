<script lang="ts">
  import { isEqual } from "es-toolkit";
  import { tick, untrack } from "svelte";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import ListField from "@/ui/forms/ListField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import {
    creditRoles,
    creditsText,
    readCredits,
    type Credit,
    type FieldValue,
  } from "./draft-form";

  /**
   * Credits as one line of text until the reader changes them, as a new draft already credits
   * its submitter; then as rows of a name, a role and, optionally, their part in their own words. A credit
   * keeps the identity another client linked to it, such as a Discord account, until its name
   * is changed; then it is a plain name.
   */
  type Props = {
    label: string;
    detail?: string;
    hint?: string;
    error?: string;
    disabled?: boolean;
    value: FieldValue;
    max?: number;
    onedit: (credits: Credit[]) => void;
  };
  let { label, detail, hint, error, disabled = false, value, max, onedit }: Props = $props();

  type Row = { name: string; role: string; part: string; original?: Credit };
  const rows = (credits: Credit[]): Row[] =>
    credits.map((credit) => ({
      name: credit.name,
      role: credit.role,
      part: typeof credit.display_role === "string" ? credit.display_role : "",
      original: credit,
    }));
  // Without credits, one blank row asks for the first name straight away.
  const start = () => (readCredits(value).length > 0 ? rows(readCredits(value)) : [blank()]);
  let items = $state<Row[]>(untrack(start));
  let editing = $state(untrack(() => readCredits(value).length === 0 || error !== undefined));
  let root = $state<HTMLElement>();

  async function edit(): Promise<void> {
    items = start();
    editing = true;
    await tick();
    root?.querySelector("input")?.focus();
  }
  const roles = creditRoles();

  function blank(): Row {
    return { name: "", role: "creator", part: "" };
  }

  const credits = (): Credit[] =>
    items.flatMap(({ name, role, part, original }) => {
      const trimmed = name.trim();
      if (trimmed === "") return [];
      const credit: Credit =
        original?.name === trimmed ? { ...original, role } : { name: trimmed, role };
      delete credit.display_role;
      return [part.trim() === "" ? credit : { ...credit, display_role: part.trim() }];
    });
  // Follow credits saved elsewhere, such as by another editor of the draft.
  $effect(() => {
    const saved = readCredits(value);
    untrack(() => {
      if (!isEqual(credits(), saved)) items = start();
    });
  });
</script>

<div bind:this={root}>
  {#if !editing && error === undefined}
    <FieldGroup {label} {detail} compound>
      <Layout pattern="cluster" gap="sm" align="center">
        <Text as="span">{creditsText(readCredits(value))}</Text>
        {#if !disabled}
          <Button size="sm" variant="quiet" onclick={() => void edit()}
            >{m.draftCreditChange()}</Button
          >
        {/if}
      </Layout>
    </FieldGroup>
  {:else}
    <ListField
      {label}
      {detail}
      {hint}
      {error}
      bind:items={() => items, (next) => ((items = next), onedit(credits()))}
      newItem={blank}
      {max}
      reorderable
      labels={{
        add: m.draftCreditAdd(),
        remove: (row) => m.draftCreditRemove({ row }),
        moveUp: (row) => m.draftCreditMoveUp({ row }),
        moveDown: (row) => m.draftCreditMoveDown({ row }),
        rowLabel: (n) => m.draftCreditRow({ n }),
        removed: (n) => m.draftCreditRemoved({ n }),
      }}
    >
      {#snippet row(item)}
        <Layout pattern="cluster" align="start">
          <TextField
            label={m.draftCreditName()}
            width="md"
            {disabled}
            value={item.name}
            oninput={(event) => {
              item.name = event.currentTarget.value;
              onedit(credits());
            }}
          />
          <SelectField
            label={m.draftCreditRole()}
            options={roles}
            {disabled}
            value={item.role}
            onchange={(event) => {
              item.role = event.currentTarget.value;
              onedit(credits());
            }}
          />
          <TextField
            label={m.draftCreditPart()}
            detail={m.draftCreditPartOptional()}
            width="md"
            maxlength={100}
            placeholder={m.draftCreditPartExample()}
            {disabled}
            value={item.part}
            oninput={(event) => {
              item.part = event.currentTarget.value;
              onedit(credits());
            }}
          />
        </Layout>
      {/snippet}
    </ListField>
  {/if}
</div>
