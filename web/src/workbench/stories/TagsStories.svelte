<script lang="ts">
  import * as m from "@/locales/messages-tags.gen";
  import CollectionCard from "@/features/catalogue/collections/CollectionCard.svelte";
  import CollectionEntry from "@/features/catalogue/collections/CollectionEntry.svelte";
  import PatternPicture from "@/features/catalogue/tags/PatternPicture.svelte";
  import TagsHeader from "@/features/catalogue/tags/TagsHeader.svelte";
  import TierLadder from "@/features/catalogue/tags/TierLadder.svelte";
  import List from "@/ui/data/List.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { collectionFixtures } from "@/workbench/fixtures";
  import { collectionEntries, tagFixtures } from "@/workbench/tag-fixtures";
  import Story from "./Story.svelte";
  import Variant from "./Variant.svelte";

  const tags = tagFixtures();
  const [build, record, creator, tag, unavailable] = collectionEntries();
</script>

<Story name="PatternPicture" source="features/catalogue/tags/PatternPicture.svelte">
  <Layout pattern="grid">
    <Variant label={m.storyClosedAndOpen()}><PatternPicture pattern={tags.illustrated} /></Variant>
    <Variant label={m.storyExampleBuild()}><PatternPicture pattern={tags.byExample} /></Variant>
    <Variant label={m.storyNoPreview()}><PatternPicture pattern={tags.unpictured} /></Variant>
  </Layout>
</Story>

<Story name="TierLadder" source="features/catalogue/tags/TierLadder.svelte">
  <TierLadder tiers={tags.tiers} label={m.storySeamless()} current={5} />
</Story>

<Story name="TagsHeader" source="features/catalogue/tags/TagsHeader.svelte">
  <TagsHeader current="patterns" title={m.tagsPatterns()} description={m.storySeamless()} q="" />
</Story>

<Story name="CollectionCard" source="features/catalogue/collections/CollectionCard.svelte">
  <Layout as="ul" pattern="grid">
    {#each collectionFixtures() as collection (collection.id)}
      <CollectionCard
        title={collection.title}
        href="#collectioncard"
        previews={collection.thumbnails}
        facts={[m.collectionEntryCount({ count: collection.entry_count })]}
      />
    {/each}
  </Layout>
</Story>

<Story name="CollectionEntry" source="features/catalogue/collections/CollectionEntry.svelte" inert>
  <Variant label={m.storyAsReadersSeeIt()}>
    <List>
      {#each [build, record, creator, tag] as entry (entry?.id)}
        {#if entry}<CollectionEntry {entry} />{/if}
      {/each}
    </List>
  </Variant>
  <Variant label={m.storyAsTheOwnerEditsIt()}>
    <List>
      {#if build}
        <CollectionEntry
          entry={build}
          edit={{ etag: "1", down: "end", next: "gone", draggable: true }}
        />
      {/if}
      {#if unavailable}
        <CollectionEntry entry={unavailable} edit={{ etag: "1", up: "build", next: null }} />
      {/if}
    </List>
  </Variant>
</Story>
