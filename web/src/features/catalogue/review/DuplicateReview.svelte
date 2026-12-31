<script lang="ts">
  import { buildTitle } from "@/features/catalogue/builds/presentation";
  import type { BuildDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages-workspace.gen";
  import { buildRoute } from "@/navigation/builds";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Image from "@/ui/data/Image.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import CompareTable from "@/ui/table/CompareTable.svelte";
  import { comparedFacts } from "./compared-facts";

  /** Two builds that might be the same, to keep one and reject the other. */
  let { first, second }: { first: BuildDetail; second: BuildDetail } = $props();
  const valid = $derived(
    first.id !== second.id &&
      first.category === second.category &&
      first.status === "approved" &&
      second.status === "approved",
  );
  const pair = (id: string) => (id === String(first.id) ? [first, second] : [second, first]);
</script>

{#if !valid}
  <Notice tone="warning">{m.issueMergeInvalid()}</Notice>
{:else}
  <CompareTable
    label={m.filesCompare()}
    columns={[first, second].map((build) => ({ id: String(build.id), label: buildTitle(build) }))}
    rows={comparedFacts([first, second])}
    unknown={m.workspaceUnknown()}
  >
    {#snippet header(id)}
      {@const [build] = pair(id)}
      {#if build}
        {@const src = build.preview?.medium_url ?? build.preview?.thumbnail_url}
        <Layout pattern="stack" gap="xs">
          <Link href={buildRoute({ id: build.id }).href()}>#{build.id} · {buildTitle(build)}</Link>
          {#if src != null}<Image
              {src}
              alt=""
              width={640}
              height={360}
              fit="contain"
              fallbackLabel={m.issueUnavailable()}
            />{/if}
        </Layout>
      {/if}
    {/snippet}
    {#snippet footer(id)}
      {@const [keep, duplicate] = pair(id)}
      {#if keep && duplicate}
        <form method="post">
          <input type="hidden" name="keep" value={keep.id} />
          <input type="hidden" name="duplicate" value={duplicate.id} />
          <input type="hidden" name="keep_revision" value={keep.revision} />
          <input type="hidden" name="duplicate_revision" value={duplicate.revision} />
          <Button type="submit" variant="danger" size="sm"
            >{m.issueMergeConfirm({ keep: keep.id, duplicate: duplicate.id })}</Button
          >
        </form>
      {/if}
    {/snippet}
  </CompareTable>
{/if}
