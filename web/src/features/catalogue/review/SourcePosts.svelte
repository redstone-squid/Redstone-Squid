<script lang="ts">
  import type { IssueSource } from "@/generated/types.gen";
  import * as m from "@/locales/messages-workspace.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";

  /** The whole of each Discord message a build came from, with a way to its surroundings. */
  let { sources }: { sources: IssueSource[] } = $props();
</script>

<Layout pattern="stack" gap="sm">
  {#each sources as source (source.link)}
    <Layout pattern="stack" gap="2xs">
      <p class="wrap-anywhere whitespace-pre-wrap">{source.content ?? m.filesNoText()}</p>
      <Text as="span" size="sm"
        ><Link href={source.link} externalLabel={m.catalogueExternal()}
          >{m.buildOriginalMessage()}</Link
        ></Text
      >
    </Layout>
  {:else}<Notice tone="warning">{m.filesNoSource()}</Notice>{/each}
</Layout>
