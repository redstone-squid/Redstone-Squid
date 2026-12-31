<script lang="ts">
  import type { CatalogueIssue, ReviewTopic } from "@/generated/types.gen";
  import { buildRoute, buildEditRoute } from "@/navigation/builds";
  import { reviewRoute, mergeReviewRoute } from "@/navigation/review";
  import { formatList } from "@/locales/format";
  import { metricLabel } from "@/features/catalogue/measurements";
  import * as m from "@/locales/messages-workspace.gen";
  import Layout from "@/ui/layout/Layout.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Button from "@/ui/actions/Button.svelte";
  import Image from "@/ui/data/Image.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import { initialSelection, type Selection } from "./workspace";

  let {
    issue,
    topic,
    notes = [],
    canMerge,
    draft = $bindable(initialSelection(issue)),
  }: {
    issue: CatalogueIssue;
    topic: ReviewTopic;
    notes?: number[];
    canMerge: boolean;
    draft?: Selection;
  } = $props();
  const dimensions = $derived(
    [issue.width, issue.height, issue.depth].map((v) => v ?? "—").join(" × "),
  );
  const fields = {
    width: m.issueWidth,
    height: m.issueHeight,
    depth: m.issueDepth,
    reported: m.issueReported,
  };
  const product = $derived(Number(draft.width) * Number(draft.height) * Number(draft.depth));
  const fixed = $derived(issue.fixed !== false);
</script>

<Card>
  <Layout pattern="stack" gap="sm">
    <Layout pattern="split" wrap>
      <h3 class="font-semibold wrap-anywhere">
        <a
          class="underline"
          href={buildRoute({ id: issue.id }).href()}
          target="_blank"
          rel="noopener noreferrer">#{issue.id} · {issue.title}</a
        >
      </h3>
      <Button
        size="sm"
        href={buildEditRoute({ id: issue.id }).href()}
        target="_blank"
        rel="noopener noreferrer">{m.issueEdit()} ↗</Button
      >
    </Layout>
    {#if issue.credits.length}<p>{formatList(issue.credits)}</p>{/if}
    <Layout pattern="cluster" wrap gap="sm">
      <strong>{dimensions}</strong>
      {#if issue.calculated !== null}<span>{m.buildBlocks({ count: issue.calculated })}</span>{/if}
      {#if issue.reported !== null}<span>{m.issueReported()} · {issue.reported}</span>{/if}
      {#each Object.entries(issue.timings) as [key, value] (key)}
        <span class="text-sm">{metricLabel(key)} · {m.buildTicks({ ticks: value })}</span>
      {/each}
    </Layout>
    {#if issue.description}<p class="text-sm wrap-anywhere whitespace-pre-wrap">
        {issue.description}
      </p>{/if}
    {#if issue.images.length + issue.videos.length > 0}
      <Layout pattern="cluster" wrap>
        {#each issue.images as src (src)}
          <a href={src} target="_blank" rel="noopener noreferrer" class="w-32"
            ><Image
              {src}
              alt={issue.title}
              width={160}
              height={90}
              fit="contain"
              fallbackLabel={m.issueUnavailable()}
            /></a
          >
        {/each}
        {#each issue.videos as src (src)}
          <video
            controls
            playsinline
            preload="metadata"
            class="max-h-52 max-w-full"
            {src}
            aria-label={issue.title}><track kind="captions" /></video
          >
        {/each}
      </Layout>
    {/if}
    {#if topic !== "attachments"}
      <Layout pattern="panes" align="start" gap="lg">
        <Layout pattern="stack" gap="sm">
          <h4 class="font-semibold">{m.issueEvidence()}</h4>
          {#each issue.sources as source, i (source.link)}
            <a class="underline" href={source.link} target="_blank" rel="noopener noreferrer"
              >{m.issueSourceNumber({ number: i + 1 })} ↗</a
            >
            <p class="wrap-anywhere whitespace-pre-wrap">{source.content}</p>
          {:else}<p>{m.workspaceMissing()}</p>{/each}
        </Layout>
        <Layout pattern="stack" gap="sm">
          {#if issue.conflict}<Notice tone="warning">{m.issueConflict()}</Notice>{/if}
          {#each notes as i (i)}
            <Notice>{issue.notes[i]}</Notice>
            <CheckField
              label={m.issueResolve()}
              checked={draft.notes.includes(i)}
              onchange={(e) =>
                (draft.notes =
                  e.currentTarget.checked === true
                    ? [...draft.notes, i]
                    : draft.notes.filter((n) => n !== i))}
            />
          {/each}
          {#if !fixed}<p>{m.workspaceFixed()}</p>
          {:else}
            <details open={topic === "size"}>
              <summary class="cursor-pointer font-semibold">{m.workspaceSize()}</summary>
              <Layout pattern="stack" gap="sm">
                <Layout pattern="grid" columns={2} gap="sm">
                  {#each Object.entries(fields) as [field, label] (field)}
                    <TextField
                      label={label()}
                      inputmode="numeric"
                      value={draft[field as keyof typeof fields]}
                      oninput={(e) => {
                        draft[field as keyof typeof fields] = e.currentTarget.value;
                        draft.measure = true;
                      }}
                    />
                  {/each}
                </Layout>
                <p>
                  {m.issueCalculated()} · {product > 0 ? product : "—"}
                </p>
                <CheckField label={m.workspaceApplySize()} bind:checked={draft.measure} />
              </Layout>
            </details>
            {#if issue.category === "entrance" || issue.category === "door"}
              <details open={topic === "timings"}>
                <summary class="cursor-pointer font-semibold">{m.workspaceTimings()}</summary>
                <Layout pattern="stack" gap="sm">
                  <p class="text-sm">{m.workspaceTimingHelp()}</p>
                  <Layout pattern="grid" columns={2} gap="sm">
                    <TextField
                      label={m.workspaceOpening()}
                      inputmode="numeric"
                      bind:value={draft.opening}
                      oninput={() => (draft.time = true)}
                    />
                    <TextField
                      label={m.workspaceClosing()}
                      inputmode="numeric"
                      bind:value={draft.closing}
                      oninput={() => (draft.time = true)}
                    />
                  </Layout>
                  <SelectField
                    label={m.workspaceConvention()}
                    bind:value={draft.convention}
                    onchange={() => (draft.time = true)}
                    options={[
                      { value: "", label: m.workspaceUnknown() },
                      { value: "oldest", label: m.workspaceOldest() },
                      { value: "mid", label: m.workspaceMid() },
                      { value: "newest", label: m.workspaceNewest() },
                    ]}
                  />
                  <CheckField label={m.workspaceApplyTime()} bind:checked={draft.time} />
                </Layout>
              </details>
            {/if}
          {/if}
        </Layout>
      </Layout>
    {/if}
    <Layout pattern="cluster" gap="md" align="start" wrap>
      <details>
        <summary class="cursor-pointer text-sm underline">{m.issueSplit()}</summary>
        <form
          method="post"
          target="_blank"
          rel="noopener"
          action={reviewRoute.href({ query: { tab: "issues" } })}
        >
          <Layout pattern="stack" gap="xs">
            <p>{m.workspaceSplitConfirm()}</p>
            <input type="hidden" name="category" value={issue.category} />
            <input type="hidden" name="build_id" value={issue.id} />
            <input type="hidden" name="revision" value={issue.revision} />
            <Button type="submit" name="action" value="split" size="sm">{m.workspaceSplit()}</Button
            >
          </Layout>
        </form>
      </details>
      {#if canMerge}
        <details>
          <summary class="cursor-pointer text-sm underline">{m.issueMerge()}</summary>
          <form method="get" target="_blank" rel="noopener" action={mergeReviewRoute.href()}>
            <Layout pattern="cluster" align="end" wrap>
              <input type="hidden" name="build" value={issue.id} />
              <TextField
                label={m.issueOther()}
                name="other"
                inputmode="numeric"
                pattern="[1-9][0-9]*"
                required
              />
              <Button type="submit" size="sm">{m.issueCompare()} ↗</Button>
            </Layout>
          </form>
        </details>
      {/if}
    </Layout>
  </Layout>
</Card>
