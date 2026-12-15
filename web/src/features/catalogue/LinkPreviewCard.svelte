<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import MetaList from "@/ui/content/MetaList.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Avatar from "@/ui/data/Avatar.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import BuildCard from "./BuildCard.svelte";
  import type { LinkPreview } from "./link-preview-cards";
  import PatternPicture from "./PatternPicture.svelte";
  import RecordCard from "./RecordCard.svelte";

  /** The hover card for a link to a build, record, tag or creator: the card its listing shows. */
  let { preview }: { preview: LinkPreview } = $props();
</script>

{#if preview.kind === "build"}
  <BuildCard build={preview.build} as="div" />
{:else if preview.kind === "record"}
  <RecordCard record={preview.record} as="div" />
{:else if preview.kind === "tag"}
  {@const tag = preview.tag}
  <Card as="div" title={tag.name} padding="sm">
    {#snippet media()}
      {#if tag.kind === "pattern" && (tag.illustration != null || tag.example != null)}
        <PatternPicture pattern={tag} />
      {/if}
    {/snippet}
    {#if tag.description}<Text size="sm" lines={3}>{tag.description}</Text>{/if}
    <Text size="sm" tone="muted">{m.tagsBuildCount({ count: tag.build_count })}</Text>
  </Card>
{:else}
  {@const { name, avatar, bio, stats } = preview}
  <Card as="div" title={name} padding="sm">
    <Layout pattern="cluster" gap="sm" align="center" wrap={false}>
      <Avatar src={avatar} {name} />
      <MetaList
        items={[
          m.creatorPreviewBuilds({ count: stats.build_count }),
          ...(stats.record_builds > 0
            ? [m.creatorPreviewRecordBuilds({ count: stats.record_builds })]
            : []),
        ]}
      />
    </Layout>
    {#if bio}<Text size="sm" lines={2}>{bio}</Text>{/if}
  </Card>
{/if}
