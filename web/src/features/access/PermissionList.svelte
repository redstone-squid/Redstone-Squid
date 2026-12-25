<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import { accessPermissionRoute } from "@/navigation/access";
  import Code from "@/ui/content/Code.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import type { AccessDirectory } from "./directory";

  /**
   * Permissions by name, each with a `note` such as where it comes from. Destructive ones come
   * first, and those past `limit` are folded away.
   */
  type Props = {
    label: string;
    items: { node: string; note?: string }[];
    directory: AccessDirectory;
    limit?: number;
  };
  let { label, items, directory, limit = Infinity }: Props = $props();
  const destructive = (node: string) => directory.node(node)?.tags.includes("destructive") === true;
  const sorted = $derived(
    items.toSorted((a, b) => Number(destructive(b.node)) - Number(destructive(a.node))),
  );
  // Folding away a single row saves nothing.
  const shown = $derived(sorted.length <= limit + 1 ? sorted.length : limit);
</script>

{#snippet rows(part: typeof items)}
  <Layout as="ul" pattern="stack" gap="xs" aria-label={label}>
    {#each part as { node, note } (node)}
      <li>
        <Layout pattern="cluster" gap="sm" rowGap="2xs" align="baseline" wrap>
          <Link href={accessPermissionRoute({ name: node }).href()} variant="standalone"
            ><Code>{node}</Code></Link
          >
          {#if destructive(node)}<Badge tone="warning">{m.accessDestructive()}</Badge>{/if}
          {#if note !== undefined}<Text as="span" size="sm" tone="muted">{note}</Text>{/if}
        </Layout>
      </li>
    {/each}
  </Layout>
{/snippet}

{@render rows(sorted.slice(0, shown))}
{#if shown < sorted.length}
  <Disclosure summary={m.accessMore({ count: sorted.length - shown })}>
    {@render rows(sorted.slice(shown))}
  </Disclosure>
{/if}
