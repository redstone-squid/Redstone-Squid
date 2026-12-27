<script lang="ts">
  import { draftRoute, myBuildsRoute } from "@/navigation/builds";
  import type { DraftSummaryResponse } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { submissionOriginLabel } from "@/locales/vocabulary.gen";
  import Text from "@/ui/content/Text.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import List from "@/ui/data/List.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import ConfirmForm from "@/ui/patterns/ConfirmForm.svelte";

  /**
   * Drafts the viewer can open, one row each: its name, what kind of draft it is, how many
   * required answers it has, its problems, and when it was last edited or expires. Owners can
   * delete a draft; without JavaScript that confirms on My builds, which passes the draft's ID
   * as `confirming`.
   */
  type Props = {
    drafts: DraftSummaryResponse[];
    categories: Record<string, string>;
    label: string;
    confirming?: string;
    draftPage?: number;
  };
  let { drafts, categories, label, confirming, draftPage }: Props = $props();

  const DAY_MS = 24 * 60 * 60 * 1000;
  const category = (draft: DraftSummaryResponse) => categories[draft.category] ?? draft.category;
  const progress = (draft: DraftSummaryResponse) =>
    (draft.progress?.sections ?? []).reduce(
      (total, section) => ({
        filled: total.filled + section.filled,
        required: total.required + section.required,
      }),
      { filled: 0, required: 0 },
    );
  const title = (draft: DraftSummaryResponse) =>
    draft.display_name ?? m.draftUntitled({ category: category(draft) });
</script>

{#snippet discard(draft: DraftSummaryResponse)}
  <ConfirmForm
    action={myBuildsRoute.href()}
    fields={{ delete: draft.id }}
    trigger={{ label: m.draftDelete(), variant: "quiet", size: "sm" }}
    title={m.draftDeleteNamed({ name: title(draft) })}
    description={m.draftDiscardDescription()}
    consequences={draft.source_build_id != null ? [m.draftPublishedSafe()] : []}
    confirmLabel={m.draftDelete()}
    cancelLabel={m.draftKeep()}
    closeLabel={m.draftClose()}
    pendingLabel={m.draftDiscarding()}
    fallbackHref={myBuildsRoute.href({
      query: { confirm: draft.id, drafts_page: draftPage },
      fragment: `draft-${draft.id}`,
    })}
    cancelHref={myBuildsRoute.href({ query: { drafts_page: draftPage } })}
    confirming={confirming === draft.id}
  />
{/snippet}

<List {label}>
  {#each drafts as draft (draft.id)}
    {@const answered = progress(draft)}
    {@const deletable =
      draft.role === "owner" && ["editing", "needs_attention"].includes(draft.status)}
    <ListItem id="draft-{draft.id}" title={title(draft)} href={draftRoute({ id: draft.id }).href()}>
      {#snippet trailing()}
        {#if deletable && confirming !== draft.id}{@render discard(draft)}{/if}
      {/snippet}
      {#snippet meta()}
        <Layout pattern="cluster" gap="xs">
          <Badge>{category(draft)}</Badge>
          {#if draft.source_build_id != null}<Badge tone="info">{m.draftEditBadge()}</Badge>{/if}
          {#if draft.origin !== "web"}<Badge>{submissionOriginLabel(draft.origin)}</Badge>{/if}
          {#if draft.role === "editor"}<Badge tone="info">{m.draftSharedWithYou()}</Badge>{/if}
          {#if draft.issue_count > 0}
            <Badge tone="warning">{m.draftIssueCount({ count: draft.issue_count })}</Badge>
          {/if}
        </Layout>
      {/snippet}
      <Layout pattern="cluster" gap="md">
        {#if answered.required > 0}
          <Text size="sm" tone="muted">
            {m.draftRequiredProgress({ filled: answered.filled, required: answered.required })}
          </Text>
        {/if}
        {#if draft.expires_at !== null && Date.parse(draft.expires_at) - Date.now() < DAY_MS}
          <Text size="sm" tone="warning"
            >{m.draftExpiresSoon({ date: new Date(draft.expires_at) })}</Text
          >
        {:else}
          <Text size="sm" tone="muted">{m.draftEdited({ date: new Date(draft.updated_at) })}</Text>
        {/if}
      </Layout>
      {#if deletable && confirming === draft.id}{@render discard(draft)}{/if}
    </ListItem>
  {/each}
</List>
