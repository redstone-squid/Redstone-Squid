<script lang="ts">
  import OpeningHint from "@/features/catalogue/builds/OpeningHint.svelte";
  import { buildHref } from "@/features/catalogue/builds/presentation";
  import { linkPreview } from "@/features/catalogue/links";
  import type { RecalculationProposalResponse } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Diff from "@/ui/data/Diff.svelte";
  import type { ComponentProps } from "svelte";
  import Text from "@/ui/content/Text.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import List from "@/ui/data/List.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";

  /**
   * Corrections the bot read from edited build-log posts: the build it matched, how many
   * fields change, and when the proposal lapses or was applied.
   */
  let {
    proposals,
    label,
  }: {
    proposals: (RecalculationProposalResponse & { rows: ComponentProps<typeof Diff>["rows"] })[];
    label: string;
  } = $props();

  const DAY_MS = 24 * 60 * 60 * 1000;
</script>

<List {label}>
  {#each proposals as proposal (proposal.id)}
    <ListItem
      href={proposal.build_id == null ? undefined : buildHref(proposal.build_id)}
      hoverCard={proposal.build_id == null ? undefined : linkPreview.build(proposal.build_id)}
    >
      {#snippet title()}
        {#if proposal.build}<OpeningHint
            title={proposal.build.catalogue_name.inline}
            opening={proposal.build.catalogue_name.opening}
          />{:else}{proposal.build_id == null
            ? m.reviewUnmatched()
            : m.submissionBuildNumber({ id: proposal.build_id })}{/if}
      {/snippet}
      {#snippet meta()}
        <Badge>{m.reviewChangedFields({ count: proposal.rows.length })}</Badge>
      {/snippet}
      {#if proposal.status === "applied"}
        <Text
          >{m.reviewApplied({ revision: proposal.applied_revision ?? 0 })} · {proposal.applied_at !=
          null
            ? m.reviewDecidedOn({ date: proposal.applied_at })
            : m.submissionSubmittedOn({ date: proposal.created_at })}</Text
        >
      {:else if proposal.status === "expired"}
        <Text>{m.reviewExpired({ date: proposal.expires_at })}</Text>
      {:else}
        <Text
          size="sm"
          tone={Date.parse(proposal.expires_at) - Date.now() < DAY_MS ? "warning" : "muted"}
        >
          {m.reviewExpires({ date: new Date(proposal.expires_at) })}
        </Text>
      {/if}
      {#if proposal.rows.length > 0}<details>
          <summary>{m.submissionReviewedChanges()}</summary>
          <Diff
            rows={proposal.rows}
            caption={m.submissionReviewedChanges()}
            labels={{
              field: m.submissionDiffField(),
              before: m.submissionDiffCurrent(),
              after: m.submissionDiffProposed(),
              empty: m.submissionDiffEmpty(),
              added: m.submissionDiffAdded(),
              removed: m.submissionDiffRemoved(),
              changed: m.submissionDiffChanged(),
              unchanged: m.submissionDiffUnchanged(),
            }}
          />
        </details>{/if}
    </ListItem>
  {/each}
</List>
