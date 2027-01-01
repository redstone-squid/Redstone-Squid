<script lang="ts">
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import { SvelteSet } from "svelte/reactivity";
  import * as m from "@/locales/messages.gen";
  import MessageSquare from "@lucide/svelte/icons/message-square";
  import type { SubmissionChange } from "@/generated/types.gen";
  import Button from "@/ui/actions/Button.svelte";
  import IconButton from "@/ui/actions/IconButton.svelte";
  import EditableList from "@/ui/data/EditableList.svelte";
  import EditableRow from "@/ui/data/EditableRow.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Dimensions from "./Dimensions.svelte";
  import { factValue, type Fact, type FactValue } from "./draft-facts";
  import type { DraftField } from "./draft-form";
  import type { DraftSession } from "./draft-session.svelte";
  import DraftFieldCell from "./DraftFieldCell.svelte";
  import DraftTimings from "./DraftTimings.svelte";
  import { changesField, reviewChanges } from "./review-versions";

  /**
   * A build's facts as an edit draft has them, one per line. Clicking a line opens the editor's
   * own controls for it in place; Done or Enter closes them. A changed line shows what it said
   * before, and so does one that `since` says an earlier version had differently. `comment` adds
   * a button to write about a fact, with how many already do. Optional facts nobody gave wait behind a button.
   */
  type Props = {
    session: DraftSession;
    baseUrl: string;
    facts: Fact[];
    since?: SubmissionChange[];
    comment?: { count: (fact: Fact) => number; write: (fact: Fact) => void };
  };
  let { session, baseUrl, facts, since = [], comment }: Props = $props();
  const { form } = $derived(session);
  const open = new SvelteSet<string>();
  let showAll = $state(false);

  const rows = $derived(
    facts.map((fact) => {
      const before = factValue(form, fact, session.draft.source_answers ?? {});
      const now = factValue(form, fact, session.values);
      return {
        fact,
        before,
        now,
        changed: before.items.join("\n") !== now.items.join("\n"),
        earlier: reviewChanges(
          since.filter((change) => fact.fields.some((field) => changesField(change, field.id))),
          { fields: fact.fields },
        ),
        // A problem stays in view until it is fixed.
        open: open.has(fact.id) || fact.fields.some((field) => session.issue(field)),
      };
    }),
  );
  const empty = $derived(
    rows.filter(
      (row) =>
        row.fact.optional &&
        !row.open &&
        !row.changed &&
        row.earlier.length === 0 &&
        row.now.items.length === 0,
    ),
  );
  const shown = $derived(showAll ? rows : rows.filter((row) => !empty.includes(row)));
</script>

{#snippet cell(field: DraftField, tabled = false, axis?: string, calculated?: string)}
  <DraftFieldCell {session} {baseUrl} {field} {tabled} {axis} {calculated} />
{/snippet}

{#snippet value(before: FactValue, now: FactValue)}
  {@const removed = before.items.filter((item) => !now.items.includes(item))}
  {#if now.kind === "names"}
    <Layout pattern="cluster" gap="2xs">
      {#each now.items as name (name)}
        <Badge size="md" tone={before.items.includes(name) ? "neutral" : "info"}>{name}</Badge>
      {/each}
      {#each removed as name (name)}<s class="text-sm text-fg-muted">{name}</s>{/each}
    </Layout>
  {:else}
    {#each removed as line (line)}<s class="block wrap-anywhere text-fg-muted">{line}</s>{/each}
    {#each now.items as line, i (i)}
      <span class="block wrap-anywhere whitespace-pre-line">{line}</span>
    {/each}
  {/if}
  {#if now.items.length === 0}<span class="text-fg-muted">{m.draftFactEmpty()}</span>{/if}
{/snippet}

<Layout pattern="stack" gap="sm">
  <EditableList>
    {#each shown as { fact, before, now, changed, earlier, open: editing } (fact.id)}
      <EditableRow
        label={fact.label}
        editLabel={m.draftFactEdit({ fact: fact.label })}
        doneLabel={m.draftFactDone({ fact: fact.label })}
        open={editing}
        {changed}
        compared={earlier.length > 0}
        disabled={session.readonly}
        ontoggle={(opening: boolean) => {
          if (opening) open.add(fact.id);
          else open.delete(fact.id);
        }}
      >
        {#snippet action()}
          {#if comment}
            {@const count = comment.count(fact)}
            <IconButton
              icon={MessageSquare}
              variant="quiet"
              size="sm"
              class={count > 0 ? "text-fg" : "text-fg-muted"}
              label={m.conversationWriteAbout({ fact: fact.label, count })}
              onclick={() => comment.write(fact)}
            />
          {/if}
        {/snippet}
        {#snippet editor()}
          <Layout pattern="stack" gap="sm">
            {#if fact.layout === "size"}
              <Dimensions
                fields={fact.fields}
                category={session.draft.category}
                values={session.values}
                {cell}
              />
            {:else if fact.layout === "timings"}
              <DraftTimings
                rows={fact.timings}
                more={[]}
                category={session.draft.category}
                openDetails={session.openDetails}
                issue={(field) => session.issue(field)}
                fieldCell={cell}
              />
            {:else}
              {#each fact.fields as field (field.id)}{@render cell(field)}{/each}
            {/if}
          </Layout>
        {/snippet}
        {#if !changed}
          {#each earlier as row (row.label)}
            {#if row.before !== null}
              <s class="block wrap-anywhere text-fg-muted"
                >{fact.layout === "timings"
                  ? m.draftFact({ label: row.label, value: row.before })
                  : row.before}</s
              >
            {/if}
          {/each}
        {/if}
        {@render value(before, now)}
      </EditableRow>
    {/each}
  </EditableList>
  {#if empty.length > 0 && !showAll}
    <Layout pattern="cluster">
      <Button size="sm" variant="quiet" icon={ChevronDown} onclick={() => (showAll = true)}
        >{m.draftFactsMore({ count: empty.length })}</Button
      >
    </Layout>
  {/if}
</Layout>
