<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import CompatibilityField from "./CompatibilityField.svelte";
  import type { DraftAnswers } from "./draft-answers.svelte";
  import { pickerLabels, type DraftField } from "./draft-form";
  import type { compatibilityConflicts } from "./draft-validation";

  /**
   * The versions a build works in and the server it was tested on, followed by the tags and
   * reports that disagree with them.
   */
  type Props = {
    answers: DraftAnswers;
    field: DraftField;
    conflicts: ReturnType<typeof compatibilityConflicts>;
    /** What the schematic says about the oldest version, and whether the answer contradicts it. */
    releaseNote?: { contradicted: boolean; text: string };
    /** Whether this answers for a new build rather than an edit of a published one. */
    submitting: boolean;
    /** The published build's version reports, which an edit may contradict. */
    reportsHref?: string;
    disabled: boolean;
  };
  let { answers, field, conflicts, releaseNote, submitting, reportsHref, disabled }: Props =
    $props();

  const server = $derived(answers.form.field("tested_server"));
  const tested = $derived(answers.values.tested_server);

  function removeConflictingTags() {
    for (const { field, value } of conflicts.corrections) answers.edit(field, value, "now");
  }
</script>

<CompatibilityField
  label={field.label}
  requiredLabel={field.required ? m.draftRequired() : undefined}
  server={server && {
    options: answers.form.options(server),
    value: typeof tested === "string" ? tested : "",
    error: answers.error(server),
    onedit: (choice) => answers.edit(server, choice, "now"),
  }}
  error={answers.error(field)}
  {disabled}
  value={answers.value(field)}
  options={answers.available(field)}
  labels={pickerLabels()}
  {submitting}
  onedit={(next) => answers.edit(field, next, "now")}
/>
{#if releaseNote?.contradicted}
  <Notice tone="warning">{releaseNote.text}</Notice>
{:else if releaseNote}
  <Text tone="muted">{releaseNote.text}</Text>
{/if}
{#if conflicts.compatibilityIssues.length > 0}
  <Notice tone="warning">
    <Layout pattern="stack" gap="xs">
      {#each conflicts.compatibilityIssues as issue (issue)}<Text>{issue}</Text>{/each}
      {#if conflicts.reportConflicts.length > 0 && reportsHref !== undefined}
        <Link href={reportsHref} variant="standalone">{m.draftCompatibilityReviewReports()}</Link>
      {/if}
      {#if conflicts.corrections.length > 0}
        <div>
          <Button size="sm" {disabled} onclick={removeConflictingTags}
            >{m.draftCompatibilityRemoveTags()}</Button
          >
        </div>
      {/if}
    </Layout>
  </Notice>
{/if}
