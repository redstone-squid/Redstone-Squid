<script lang="ts">
  import Trophy from "@lucide/svelte/icons/trophy";
  import type { CreatorYear, RecordFamily, RecordHolderSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import MetaList from "@/ui/content/MetaList.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Heading from "@/ui/content/Heading.svelte";
  import Avatar from "@/ui/data/Avatar.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import BuildCard from "@/features/catalogue/builds/BuildCard.svelte";
  import BuildPreview from "@/features/catalogue/builds/BuildPreview.svelte";
  import type { LinkPreview } from "./link-preview-cards";
  import PatternPicture from "@/features/catalogue/tags/PatternPicture.svelte";
  import { holderBuild } from "@/features/catalogue/builds/presentation";
  import RecordCard from "@/features/catalogue/records/RecordCard.svelte";

  /** The hover card for a link to a build, record, tag or creator: the card its listing shows. */
  let { preview }: { preview: LinkPreview } = $props();

  // A creator's records, held now first, as the ones they are known for.
  const RECORDS_SHOWN = 3;

  const familyHolder = (family: RecordFamily, holders: RecordHolderSummary[]) =>
    holders.find((holder) => family.titles.some((title) => title.build_id === holder.build_id));

  /** The span of years with builds, or nothing when there are none. */
  function activeYears(years: CreatorYear[]): string[] {
    if (years.length === 0) return [];
    const sorted = years.map(({ year }) => year).toSorted((a, b) => a - b);
    const [from, until] = [String(sorted[0]), String(sorted.at(-1))];
    return [from === until ? from : m.creatorPreviewYears({ from, until })];
  }
</script>

{#if preview.kind === "build"}
  <BuildCard build={preview.build} as="div" detailed />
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
  {@const { name, avatar, pronouns, bio, stats } = preview}
  {@const shown = stats.records.slice(0, RECORDS_SHOWN)}
  <Card as="div" padding="sm">
    <Layout pattern="stack" gap="sm">
      <Layout pattern="cluster" gap="sm" align="center" wrap={false}>
        <Avatar src={avatar} {name} />
        <Layout pattern="stack" gap="none" class="min-w-0">
          <Heading level={3} size="sm" class="truncate">{name}</Heading>
          <MetaList
            items={[
              ...(pronouns == null ? [] : [pronouns]),
              m.creatorPreviewBuilds({ count: stats.build_count }),
              ...activeYears(stats.builds_by_year),
            ]}
          />
        </Layout>
      </Layout>
      {#if bio}<Text size="sm" lines={2}>{bio}</Text>{/if}
      {#if shown.length > 0}
        <Layout pattern="stack" gap="2xs">
          <Text size="xs" tone="muted">{m.creatorRecordsHeld()}</Text>
          <Layout as="ul" pattern="stack" gap="xs">
            {#each shown as family (`${family.name.inline}|${family.criterion}|${family.edition}`)}
              {@const holder = familyHolder(family, stats.record_holders)}
              <Layout as="li" pattern="cluster" gap="xs" align="center" wrap={false}>
                {#if holder}
                  <BuildPreview
                    build={holderBuild(holder)}
                    thumbnail="square"
                    class="size-8 shrink-0 rounded-xs"
                  />
                {:else}
                  <span class="grid size-8 shrink-0 place-items-center text-fg-muted">
                    <Trophy class="size-4" aria-hidden="true" />
                  </span>
                {/if}
                <Text size="sm" lines={1}>{family.name.inline}</Text>
              </Layout>
            {/each}
            {#if stats.records.length > RECORDS_SHOWN}
              <li>
                <Text size="sm" tone="muted"
                  >{m.creatorPreviewMoreRecords({
                    count: stats.records.length - RECORDS_SHOWN,
                  })}</Text
                >
              </li>
            {/if}
          </Layout>
        </Layout>
      {/if}
    </Layout>
  </Card>
{/if}
