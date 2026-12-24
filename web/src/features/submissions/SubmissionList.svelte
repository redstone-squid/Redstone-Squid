<script lang="ts">
  import { submissionRoute } from "@/navigation/builds";
  import type { SubmissionSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { statusLabel } from "./status";

  /**
   * The visitor's submissions, one row each: its title, whether it edits a build, when it was
   * sent, and whether staff are waiting for the visitor to change it.
   */
  type Props = { submissions: SubmissionSummary[]; label: string };
  let { submissions, label }: Props = $props();
</script>

<List {label}>
  {#each submissions as submission (submission.id)}
    <ListItem
      title={submission.title ?? m.submissionBuildNumber({ id: submission.build_id })}
      href={submissionRoute({ id: submission.id }).href()}
      density="compact"
    >
      {#snippet meta()}{m.submissionSubmittedOn({
          date: new Date(submission.submitted_at),
        })}{/snippet}
      {#snippet trailing()}
        <Layout pattern="cluster" gap="xs">
          {#if submission.status === "changes_requested"}<Badge tone="warning"
              >{statusLabel(submission.status)}</Badge
            >{/if}
          {#if submission.kind === "edit"}<Badge tone="info">{m.submissionEdit()}</Badge>{/if}
        </Layout>
      {/snippet}
    </ListItem>
  {/each}
</List>
