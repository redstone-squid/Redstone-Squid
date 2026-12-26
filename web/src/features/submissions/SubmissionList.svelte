<script lang="ts">
  import { statusLabel, statusTone } from "@/locales/review";
  import { submissionRoute } from "@/navigation/builds";
  import type { SubmissionSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";

  /** The visitor's submissions, one row each: its title, whether it edits a build, and when it was sent. */
  type Props = { submissions: SubmissionSummary[]; label: string; showStatus?: boolean };
  let { submissions, label, showStatus = false }: Props = $props();
</script>

<List {label}>
  {#each submissions as submission (submission.id)}
    {#snippet badges()}
      {#if showStatus}<Badge tone={statusTone(submission.status)}
          >{statusLabel(submission.status)}</Badge
        >{/if}
      {#if submission.kind === "edit"}<Badge tone="info">{m.submissionEdit()}</Badge>{/if}
    {/snippet}
    <ListItem
      title={submission.title ?? m.submissionBuildNumber({ id: submission.build_id })}
      href={submissionRoute({ id: submission.id }).href()}
      density="compact"
      trailing={showStatus || submission.kind === "edit" ? badges : undefined}
    >
      {#snippet meta()}{m.submissionSubmittedOn({
          date: new Date(submission.submitted_at),
        })}{/snippet}
    </ListItem>
  {/each}
</List>
