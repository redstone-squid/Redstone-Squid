<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import DraftCompatibility from "./DraftCompatibility.svelte";
  import DraftField from "./DraftField.svelte";
  import { fieldAnchor, type DraftField as Field } from "./draft-form";
  import type { DraftSession } from "./draft-session.svelte";
  import DraftTags from "./DraftTags.svelte";

  /**
   * A field of the draft with the control that suits it, what staff asked about it, and the
   * choice to make when someone else changed it too. `tabled`, `axis` and `calculated` are
   * `DraftField`'s.
   */
  type Props = {
    session: DraftSession;
    baseUrl: string;
    field: Field;
    tabled?: boolean;
    axis?: string;
    calculated?: string;
  };
  let { session, baseUrl, field, tabled = false, axis, calculated }: Props = $props();
  const { answers, edit, form, suggestions, sync, lookups } = $derived(session);
  const disabled = $derived(session.readonly);
  const items = $derived([field, ...form.companions(field)]);
  const control = $derived(session.control(field));
</script>

<div id={fieldAnchor(field.id)} tabindex="-1" onfocusout={() => session.leaveField()}>
  <Layout pattern="stack" gap="xs">
    {#if field.id === "community_tags"}
      <DraftTags {answers} {field} {disabled} />
    {:else if field.control === "compatibility"}
      <DraftCompatibility
        {answers}
        {field}
        conflicts={session.conflicts}
        releaseNote={session.releaseNote}
        submitting={edit === undefined}
        reportsHref={edit && `${edit.href.replace(/#.*$/, "")}#versions`}
        {disabled}
      />
    {:else}
      <DraftField
        {baseUrl}
        {form}
        {field}
        {tabled}
        {axis}
        {calculated}
        measured={suggestions.filled(field)}
        value={control.value}
        choices={control.choices}
        error={session.validation.fieldError(field)}
        {disabled}
        onedit={control.onedit}
        onerror={(message) => answers.reject(field, message)}
        approximate={session.approximate(field)}
        proposals={session.proposals(field)}
        expansion={session.expansion}
        builds={lookups.builds}
      />
    {/if}
    {#each items as item (item.id)}
      {#if edit?.requested?.fields[item.id]}
        <Notice tone="warning">{edit.requested.fields[item.id]}</Notice>
      {/if}
    {/each}
    {#each items as item (item.id)}
      {#if session.snapshot.conflicts.has(item.id)}
        <Notice
          tone="warning"
          title={item === field
            ? m.draftConflictTitle()
            : m.draftConflictField({ field: item.label })}
        >
          <Text>
            {m.draftConflictTheirs({
              value: form.display(item, session.values[item.id]) ?? m.draftEmpty(),
            })}
          </Text>
          {#snippet actions()}
            <Button size="sm" onclick={() => sync.resolve(item.id, "mine")}>
              {m.draftConflictMine()}
            </Button>
            <Button size="sm" variant="quiet" onclick={() => sync.resolve(item.id, "theirs")}>
              {m.draftConflictUseTheirs()}
            </Button>
          {/snippet}
        </Notice>
      {/if}
    {/each}
  </Layout>
</div>
