<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import ListField from "@/ui/forms/ListField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { creditRoles, readCredits, type Credit, type FieldValue } from "./draft-form";

  /**
   * Credits as rows of a name, a role and, optionally, their part in their own words. A credit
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
  // Start with one blank row so a new draft asks for the first name straight away.
  let items = $state<Row[]>(readCredits(value).length > 0 ? rows(readCredits(value)) : [blank()]);
  const roles = creditRoles();

  function blank(): Row {
    return { name: "", role: "creator", part: "" };
  }

  function changed(): void {
    onedit(
      items.flatMap(({ name, role, part, original }) => {
        const trimmed = name.trim();
        if (trimmed === "") return [];
        const credit: Credit =
          original?.name === trimmed ? { ...original, role } : { name: trimmed, role };
        delete credit.display_role;
        return [part.trim() === "" ? credit : { ...credit, display_role: part.trim() }];
      }),
    );
  }
</script>

<ListField
  {label}
  {detail}
  {hint}
  {error}
  bind:items={() => items, (next) => ((items = next), changed())}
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
          changed();
        }}
      />
      <SelectField
        label={m.draftCreditRole()}
        options={roles}
        {disabled}
        value={item.role}
        onchange={(event) => {
          item.role = event.currentTarget.value;
          changed();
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
          changed();
        }}
      />
    </Layout>
  {/snippet}
</ListField>
