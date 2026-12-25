<script lang="ts">
  import type { Snippet } from "svelte";
  import type { PublicBuildCreator } from "@/generated/types.gen";
  import { formatListParts } from "@/locales/format";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import { creatorHref, linkPreview } from "@/features/catalogue/links";

  /** A build's creators as a sentence of links, joined the way the locale writes a list. */
  type Props = {
    creators: Pick<PublicBuildCreator, "name" | "account_id" | "no_one">[];
    as?: "p" | "span";
    size?: "xs" | "sm";
    highlight?: Snippet<[string, string]>;
  };
  let { creators, as = "p", size = "sm", highlight }: Props = $props();
  const parts = $derived.by(() => {
    let next = 0;
    return formatListParts(creators.map((creator) => creator.name)).map((part) =>
      part.type === "element"
        ? { ...part, creator: creators[next++] }
        : { ...part, creator: undefined },
    );
  });
</script>

<Text {as} {size} tone="muted">
  {#each parts as part, index (index)}{#if part.creator && !part.creator.no_one}<Link
        href={creatorHref(part.creator)}
        hoverCard={linkPreview.creator(part.creator)}
        variant="subtle"
        >{#if highlight}{@render highlight(part.value, "creator")}{:else}{part.value}{/if}</Link
      >{:else}{part.value}{/if}{/each}
</Text>
