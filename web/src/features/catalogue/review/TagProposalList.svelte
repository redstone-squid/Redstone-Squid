<script lang="ts">
  import { waitingSince } from "@/features/catalogue/presentation";
  import type { TagProposalDetail, TagValueType } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import List from "@/ui/data/List.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Layout from "@/ui/layout/Layout.svelte";

  /**
   * Proposed showcase tags with their decisions. Each form sends the revision shown, so a tag
   * changed since the page loaded is refused instead of decided blind. Rejecting asks again.
   */
  type Props = {
    tags: TagProposalDetail[];
    label: string;
    canApprove: boolean;
    canReject: boolean;
  };
  let { tags, label, canApprove, canReject }: Props = $props();

  const valueTypes: Record<TagValueType, () => string> = {
    none: m.reviewTagValueNone,
    numeric: m.reviewTagValueNumeric,
    text: m.reviewTagValueText,
    boolean: m.reviewTagValueBoolean,
  };
</script>

<List {label}>
  {#each tags as tag (tag.id)}
    <ListItem
      title={tag.name}
      description={m.reviewProposedBy({
        name: tag.proposer?.display_name ?? m.reportsFormerMember(),
      })}
    >
      {#snippet meta()}
        <Layout pattern="cluster" gap="xs">
          <Badge>{valueTypes[tag.value_type]()}</Badge>
          {#if tag.edition}<Badge>{tag.edition}</Badge>{/if}
        </Layout>
      {/snippet}
      <Layout pattern="stack" gap="sm">
        <Text size="sm" tone="muted">{waitingSince(tag.created_at)}</Text>
        {#if canApprove}
          <form method="post">
            <input type="hidden" name="tag_id" value={tag.id} />
            <input type="hidden" name="revision" value={tag.revision} />
            <Layout pattern="cluster" gap="xs">
              <Button type="submit" name="action" value="tag-approve" variant="primary" size="sm">
                {m.submissionApprove()}
              </Button>
            </Layout>
          </form>
        {/if}
        {#if canReject}
          <Disclosure summary={m.submissionReject()}>
            <form method="post">
              <input type="hidden" name="tag_id" value={tag.id} />
              <input type="hidden" name="revision" value={tag.revision} />
              <Layout pattern="stack" gap="sm">
                <Text size="sm">{m.reviewTagRejectHint({ name: tag.name })}</Text>
                <Layout pattern="cluster" gap="xs">
                  <Button type="submit" name="action" value="tag-reject" variant="danger" size="sm">
                    {m.reviewTagReject()}
                  </Button>
                </Layout>
              </Layout>
            </form>
          </Disclosure>
        {/if}
      </Layout>
    </ListItem>
  {/each}
</List>
