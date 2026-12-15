<script lang="ts">
  import { buildHref, linkPreview } from "@/features/catalogue/presentation";
  import type { ReviewedNameView } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import List from "@/ui/data/List.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";

  /**
   * Tag names waiting on staff: names on builds that match no tag, proposed showcase tags, or
   * both. Showcase names can be approved as new tags; any name can be mapped to an approved tag
   * of its kind, from `choices`, or removed from its builds.
   */
  type Props = {
    names: ReviewedNameView[];
    choices: Record<ReviewedNameView["kind"], { key: string; name: string }[]>;
    label: string;
    canApprove: boolean;
    canReject: boolean;
  };
  let { names, choices, label, canApprove, canReject }: Props = $props();
</script>

<List {label}>
  {#each names as item (`${item.kind}:${item.name}`)}
    <ListItem
      title={item.name}
      description={m.reviewTagSummary({ kind: item.kind, count: item.builds })}
    >
      <Layout pattern="stack" gap="sm">
        {#if item.proposal}
          <Text size="sm" tone="muted">
            {m.reviewProposedBy({
              name: item.proposal.proposer?.display_name ?? m.reportsFormerMember(),
            })}
          </Text>
        {/if}
        {#if item.examples.length > 0}
          <Layout pattern="cluster" gap="xs">
            <Text size="sm" weight="semibold">{m.reviewTagUsedOn()}</Text>
            {#each item.examples as build (build.id)}
              <Link href={buildHref(build.id)} hoverCard={linkPreview.build(build.id)}
                >{build.catalogue_name.inline}</Link
              >
            {/each}
          </Layout>
        {/if}
        {#if (canApprove && item.kind === "showcase") || canReject}
          <form method="post">
            <input type="hidden" name="kind" value={item.kind} />
            <input type="hidden" name="name" value={item.name} />
            <input type="hidden" name="tag_id" value={item.proposal?.id ?? ""} />
            <input type="hidden" name="revision" value={item.proposal?.revision ?? ""} />
            <Layout pattern="cluster" gap="xs">
              {#if canApprove && item.kind === "showcase"}
                <Button type="submit" name="action" value="tag-approve" variant="primary" size="sm">
                  {m.reviewTagApprove()}
                </Button>
              {/if}
              {#if canReject}
                <Button type="submit" name="action" value="tag-drop" size="sm">
                  {item.builds > 0 ? m.reviewTagDrop() : m.reviewTagReject()}
                </Button>
              {/if}
            </Layout>
          </form>
        {/if}
        {#if canApprove && choices[item.kind].length > 0}
          <form method="post">
            <input type="hidden" name="kind" value={item.kind} />
            <input type="hidden" name="name" value={item.name} />
            <Layout pattern="cluster" gap="xs" align="end">
              <SelectField
                name="tag_key"
                label={m.reviewTagMapTo()}
                placeholder={m.reviewTagChoose()}
                options={choices[item.kind].map((tag) => ({ value: tag.key, label: tag.name }))}
                required
              />
              <Button type="submit" name="action" value="tag-map" size="sm">
                {m.reviewTagMap()}
              </Button>
            </Layout>
          </form>
        {/if}
      </Layout>
    </ListItem>
  {/each}
</List>
