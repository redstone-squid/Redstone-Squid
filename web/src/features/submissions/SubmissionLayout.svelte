<script lang="ts">
  import ArrowDown from "@lucide/svelte/icons/arrow-down";
  import type { Snippet } from "svelte";
  import type { SubmissionView, VoteSessionDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import SplitLayout from "@/ui/patterns/SplitLayout.svelte";
  import { reviewParts, type SubmissionFailure } from "./status";
  import SubmissionConversation from "./SubmissionConversation.svelte";
  import SubmissionVote from "./SubmissionVote.svelte";

  /**
   * What was submitted, with its review and conversation beside it, so reviewers can act while
   * reading any part of it. On a narrow screen they follow the submission. A viewer with neither
   * gets the submission alone.
   */
  type Props = {
    detail: SubmissionView;
    vote: VoteSessionDetail | null;
    /** A past round of review, whose conversation takes no more messages. */
    historical?: boolean;
    failure?: SubmissionFailure;
    children: Snippet;
  };
  let { detail, vote, historical = false, failure, children }: Props = $props();
  const id = $props.id();
  const parts = $derived(reviewParts(detail, vote));
  const actionable = $derived(parts.deciding || vote?.viewer?.eligible === true);
</script>

{#if parts.deciding || parts.voting || detail.conversation}
  <SplitLayout sidebarLabel={m.submissionReviewTitle()} side="end" wide sticky collapse="follow">
    {#snippet sidebar()}
      <Layout pattern="stack" gap="md" {id} class="scroll-mt-4">
        <SubmissionVote {detail} {vote} failure={failure?.decision} />
        <SubmissionConversation readOnly={historical} {detail} failure={failure?.conversation} />
      </Layout>
    {/snippet}
    <Layout pattern="stack" gap="md">
      {#if actionable}
        <div class="@5xl:hidden">
          <Button size="sm" icon={ArrowDown} href={`#${id}`}>{m.submissionGoToReview()}</Button>
        </div>
      {/if}
      {@render children()}
    </Layout>
  </SplitLayout>
{:else}
  {@render children()}
{/if}
