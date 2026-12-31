<script lang="ts">
  import type { BuildDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { reviewRoute } from "@/navigation/review";
  import Image from "@/ui/data/Image.svelte";
  import { buildName } from "@/features/catalogue/builds/presentation";
  import { formatList } from "@/locales/format";
  import { buildRoute } from "@/navigation/builds";
  import Button from "@/ui/actions/Button.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  let { first, second }: { first: BuildDetail; second: BuildDetail } = $props();
  const valid = $derived(
    first.id !== second.id &&
      first.category === second.category &&
      first.status === "approved" &&
      second.status === "approved",
  );
</script>

{#if !valid}<Notice tone="warning">{m.issueMergeInvalid()}</Notice>{/if}
<Layout pattern="panes" align="start">
  {#each [first, second] as keep, i (i)}
    {@const duplicate = i === 0 ? second : first}
    {@const preview = keep.preview}
    {@const src =
      preview?.medium_url ??
      preview?.thumbnail_url ??
      (preview?.kind === "image" ? preview.url : null)}
    <Card>
      <Layout pattern="stack" gap="sm">
        <h2 class="text-xl font-semibold">
          <a class="underline" href={buildRoute({ id: keep.id }).href()}
            >#{keep.id} · {buildName(keep)}</a
          >
        </h2>
        {#if src}<Image
            {src}
            alt={buildName(keep)}
            width={640}
            height={360}
            fit="contain"
            fallbackLabel={m.issueUnavailable()}
          />{/if}
        <p>{formatList(keep.creators.map((c) => c.name))}</p>
        <p>
          {[keep.dimensions.width, keep.dimensions.height, keep.dimensions.depth]
            .map((n) => n ?? "—")
            .join(" × ")}
        </p>
        <p class="wrap-anywhere whitespace-pre-wrap">{keep.description}</p>
        {#if valid}
          <form method="post" action={reviewRoute.href({ query: { tab: "issues" } })}>
            <input type="hidden" name="keep" value={keep.id} />
            <input type="hidden" name="duplicate" value={duplicate.id} />
            <input type="hidden" name="keep_revision" value={keep.revision} />
            <input type="hidden" name="duplicate_revision" value={duplicate.revision} />
            <Button type="submit" variant="danger" name="action" value="merge"
              >{m.issueMergeConfirm({ keep: keep.id, duplicate: duplicate.id })}</Button
            >
          </form>
        {/if}
      </Layout>
    </Card>
  {/each}
</Layout>
