<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import ListField from "@/ui/forms/ListField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { creditRoles, readCredits, type Credit, type FieldValue } from "./draft-form";

  /**
   * Credits as rows of a name and a role. A credit keeps the identity another client linked
   * to it, such as a Discord account, until its name is changed; then it is a plain name.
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

  type Row = { name: string; role: string; original?: Credit };
  const rows = (credits: Credit[]): Row[] =>
    credits.map((credit) => ({ name: credit.name, role: credit.role, original: credit }));
  // Start with one blank row so a new draft asks for the first name straight away.
  let items = $state<Row[]>(
    readCredits(value).length > 0 ? rows(readCredits(value)) : [{ name: "", role: "creator" }],
  );
  const roles = creditRoles();

  function changed(): void {
    onedit(
      items.flatMap(({ name, role, original }) => {
        const trimmed = name.trim();
        if (trimmed === "") return [];
        return [original?.name === trimmed ? { ...original, role } : { name: trimmed, role }];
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
  newItem={() => ({ name: "", role: "creator" })}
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
    </Layout>
  {/snippet}
</ListField>
