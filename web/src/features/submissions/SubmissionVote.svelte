<script lang="ts">
  import type { SubmissionView, VoteSessionDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Section from "@/ui/patterns/Section.svelte";
  import { votePart } from "./status";
  import VotePanel from "./VotePanel.svelte";

  /** The vote beside a submission, whose ballot is in the page's bar. Renders nothing for a viewer with no part in it. */
  type Props = { detail: SubmissionView; vote: VoteSessionDetail | null };
  let { detail, vote }: Props = $props();
</script>

{#if votePart(vote).shown}
  <Section title={m.submissionVoteTitle()} panel>
    <VotePanel {detail} {vote} ballot={false} />
  </Section>
{/if}
