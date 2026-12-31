<script lang="ts">
  import { metricLabel } from "@/features/catalogue/measurements";
  import { formatList } from "@/locales/format";
  import { mergeReviewRoute, reviewRoute, originalFileRoute } from "@/navigation/review";
  import type { CatalogueIssue } from "@/generated/types.gen";
  import { buildRoute, buildEditRoute, myBuildsRoute } from "@/navigation/builds";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Image from "@/ui/data/Image.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";

  let {
    issue,
    skip,
    canMerge = false,
  }: { canMerge?: boolean; issue: CatalogueIssue; skip: string } = $props();
  const fields = {
    width: m.issueWidth,
    height: m.issueHeight,
    depth: m.issueDepth,
    reported: m.issueReported,
  };
</script>

{#snippet identity(index = 0)}
  <input type="hidden" name="build_id" value={issue.id} />
  <input type="hidden" name="revision" value={issue.revision} />
  <input type="hidden" name="index" value={index} />
{/snippet}

{#snippet preview(src: string, video: boolean, alt: string)}
  <div data-preview>
    {#if video}
      <video
        controls
        playsinline
        preload="metadata"
        class="max-h-96 w-full rounded-sm bg-surface-muted"
        {src}
        aria-label={alt}><track kind="captions" /></video
      >
    {:else}
      <a href={src} target="_blank" rel="noopener noreferrer"
        ><Image
          {src}
          {alt}
          width={800}
          height={450}
          fit="contain"
          fallbackLabel={m.issueUnavailable()}
        /></a
      >
    {/if}
    <p hidden>{m.issueUnavailable()}</p>
  </div>
{/snippet}

<Layout pattern="cluster" wrap>
  <h3 class="grow text-xl font-semibold">
    <a href={buildRoute({ id: issue.id }).href()}>#{issue.id} · {issue.title}</a>
  </h3>
  <Button href={buildEditRoute({ id: issue.id }).href()}>{m.issueEdit()}</Button>
  <Button href={myBuildsRoute.href({ fragment: "start" })}>{m.issueCreate()}</Button>
  <Button href={skip}>{m.issueSkip()}</Button>
</Layout>
<Layout pattern="cluster" wrap align="start">
  <details>
    <summary class="cursor-pointer font-medium underline">{m.issueSplit()}</summary>
    <form method="post" class="max-w-md">
      <Layout pattern="stack" gap="sm">
        <p>{m.issueSplitHelp()}</p>
        {@render identity()}
        <input type="hidden" name="category" value={issue.category} />
        <Button type="submit" name="action" value="split">{m.issueSplit()}</Button>
      </Layout>
    </form>
  </details>
  {#if canMerge}
    <details>
      <summary class="cursor-pointer font-medium underline">{m.issueMerge()}</summary>
      <form method="get" action={mergeReviewRoute.href()}>
        <Layout pattern="cluster" wrap align="end">
          <input type="hidden" name="build" value={issue.id} />
          <TextField
            name="other"
            label={m.issueOther()}
            inputmode="numeric"
            pattern="[1-9][0-9]*"
            required
          />
          <Button type="submit">{m.issueCompare()}</Button>
        </Layout>
      </form>
    </details>
  {/if}
</Layout>
<Layout pattern="panes" align="start" gap="lg">
  <Card
    ><Layout pattern="stack" gap="sm">
      <h4 class="font-semibold">{m.issueEvidence()}</h4>
      {#each issue.sources as source, i (source.link)}
        <div>
          <a class="text-sm underline" href={source.link} target="_blank" rel="noopener noreferrer"
            >{m.issueSourceNumber({ number: i + 1 })} ↗</a
          >
          <p class="wrap-anywhere whitespace-pre-wrap">{source.content ?? ""}</p>
        </div>
      {/each}
      {#if issue.images.length + issue.videos.length > 0}
        <h4 class="font-semibold">{m.issuePublished()}</h4>
        {#each issue.images as src (src)}{@render preview(src, false, issue.title)}{/each}
        {#each issue.videos as src (src)}{@render preview(src, true, issue.title)}{/each}
      {/if}
    </Layout></Card
  >
  <Layout pattern="stack" gap="md">
    {#if issue.attachments.length > 0}
      <h4 class="font-semibold">{m.issueAttachmentCount({ count: issue.attachments.length })}</h4>
      {#each issue.attachments as file, i (i)}
        {@const src = originalFileRoute.href({
          query: { build: issue.id, index: i, revision: issue.revision },
        })}
        <Card
          ><Layout pattern="stack" gap="sm">
            <h5 class="font-medium wrap-anywhere">{file.filename}</h5>
            <p class="text-sm wrap-anywhere text-fg-muted">{file.detail}</p>
            {#if file.shared_with?.length}
              <Layout pattern="cluster" wrap gap="xs">
                <span class="text-sm">{m.issueShared()}</span>
                {#each file.shared_with as id (id)}
                  <a
                    class="underline"
                    href={reviewRoute.href({ query: { tab: "issues", build: id } })}>#{id}</a
                  >
                {/each}
              </Layout>
            {/if}
            {#if file.mime}
              {@render preview(src, file.mime.startsWith("video/"), file.filename)}
              <a class="text-sm underline" href={src} target="_blank" rel="noopener noreferrer"
                >{m.issueOpen()} ↗</a
              >
              <form method="post" data-assign>
                <Layout pattern="stack" gap="xs">
                  {@render identity(i)}
                  <input type="hidden" name="action" value="assign" />
                  <Button type="submit" variant="primary">{m.issueAssign()}</Button>
                  <p role="status" hidden>{m.issueProcessing()}</p>
                  <p role="alert" hidden>{m.issueRetry()}</p>
                </Layout>
              </form>
            {:else}
              <p>{m.issueUnavailable()}</p>
            {/if}
            <form method="post">
              <Layout pattern="cluster" align="end" wrap>
                {@render identity(i)}
                <TextField label={m.issueReason()} required maxlength={400} name="reason" />
                <Button type="submit" name="action" value="exclude">{m.issueExclude()}</Button>
              </Layout>
            </form>
          </Layout></Card
        >
      {/each}
    {/if}
    <Card
      ><Layout pattern="stack" gap="sm">
        {#if issue.credits.length > 0}<p class="font-medium">{formatList(issue.credits)}</p>{/if}
        {#if issue.description}<p class="wrap-anywhere whitespace-pre-wrap">
            {issue.description}
          </p>{/if}
        {#if Object.keys(issue.timings).length > 0}
          <h4 class="font-semibold">{m.issueTicks()}</h4>
          {#each Object.entries(issue.timings) as [name, ticks] (name)}
            <p>{metricLabel(name)} · {m.reviewCount({ count: ticks })}</p>
          {/each}
        {/if}
        {#if issue.conflict}<Notice tone="warning">{m.issueConflict()}</Notice>{/if}
        <form method="post">
          <Layout pattern="grid" columns={2} gap="sm" align="end">
            {@render identity()}
            {#each Object.entries(fields) as [field, label] (field)}
              <TextField
                label={label()}
                inputmode="numeric"
                pattern="0*[1-9][0-9]*"
                name={field}
                required={field !== "reported"}
                value={issue[field as keyof typeof fields] ?? ""}
              />
            {/each}
            <p class="col-span-2">
              {m.issueCalculated()} ·
              <strong
                >{issue.calculated === null
                  ? "—"
                  : m.buildBlocks({ count: issue.calculated })}</strong
              >
            </p>
            <div class="col-span-2">
              <Button type="submit" name="action" value="measurements"
                >{m.issueMeasurements()}</Button
              >
            </div>
          </Layout>
        </form>
      </Layout></Card
    >
    {#if issue.notes.length > 0}
      <h4 class="font-semibold">{m.issueNotes()}</h4>
      {#each issue.notes as note, i (i)}
        <Card
          ><form method="post">
            <Layout pattern="stack" gap="sm">
              {@render identity(i)}
              <p class="wrap-anywhere">{note}</p>
              <Button type="submit" name="action" value="resolve">{m.issueResolve()}</Button>
            </Layout>
          </form></Card
        >
      {/each}
    {/if}
  </Layout>
</Layout>
