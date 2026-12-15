<script lang="ts">
  import { buildHref, linkPreview } from "@/features/catalogue/presentation";
  import type { RecalculationProposalResponse } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import List from "@/ui/data/List.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";

  /**
   * Corrections the bot read from edited build-log posts: the build it matched, how many
   * fields change, and when the proposal lapses. The review page (M3) isn't built yet, so the
   * row's Review button is disabled and the title opens the matched build for context.
   */
  let { proposals, label }: { proposals: RecalculationProposalResponse[]; label: string } =
    $props();

  const DAY_MS = 24 * 60 * 60 * 1000;
</script>

<List {label}>
  {#each proposals as proposal (proposal.id)}
    <ListItem
      title={proposal.build?.catalogue_name.inline ??
        (proposal.build_id == null
          ? m.reviewUnmatched()
          : m.submissionBuildNumber({ id: proposal.build_id }))}
      href={proposal.build_id == null ? undefined : buildHref(proposal.build_id)}
      hoverCard={proposal.build_id == null ? undefined : linkPreview.build(proposal.build_id)}
    >
      {#snippet meta()}
        <Badge>{m.reviewChangedFields({ count: Object.keys(proposal.after).length })}</Badge>
      {/snippet}
      {#snippet trailing()}
        <Button size="sm" disabled>{m.reviewOpen()}</Button>
      {/snippet}
      <Text
        size="sm"
        tone={Date.parse(proposal.expires_at) - Date.now() < DAY_MS ? "warning" : "muted"}
      >
        {m.reviewExpires({ date: new Date(proposal.expires_at) })}
      </Text>
    </ListItem>
  {/each}
</List>
