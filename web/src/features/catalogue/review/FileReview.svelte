<script lang="ts">
  import { unwrap, ApiError } from "@/api-client/api-error";
  import { errorMessage, type BrowserApi } from "@/api-client/mutation";
  import { buildsList, buildsGet } from "@/generated/sdk.gen";
  import type { CatalogueIssue, ReviewCandidate, PublicBuildSummary } from "@/generated/types.gen";
  import { buildName } from "@/features/catalogue/builds/presentation";
  import { originalFileRoute } from "@/navigation/review";
  import { myBuildsRoute, buildRoute } from "@/navigation/builds";
  import * as m from "@/locales/messages-workspace.gen";
  import Layout from "@/ui/layout/Layout.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Button from "@/ui/actions/Button.svelte";
  import Image from "@/ui/data/Image.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import DataTable from "@/ui/table/DataTable.svelte";
  import { tableLabels } from "@/features/catalogue/tables";
  import BuildEvidence from "./BuildEvidence.svelte";
  import type { Selection } from "./workspace";

  let {
    issues,
    api,
    activeFile = $bindable(),
    selections = $bindable(),
    keyFor,
    canMerge,
    add,
  }: {
    issues: CatalogueIssue[];
    api: BrowserApi;
    activeFile: number;
    selections: Record<string, Selection>;
    keyFor: (issue: CatalogueIssue) => string;
    canMerge: boolean;
    add: (input: ReviewCandidate) => void;
  } = $props();
  const files = $derived(
    Array.from(
      new Map(
        issues.flatMap((issue) =>
          issue.attachments.map(
            (file, index) =>
              [
                file.identity,
                {
                  ...file,
                  issue,
                  src: originalFileRoute.href({
                    query: { build: issue.id, index, revision: issue.revision },
                  }),
                },
              ] as const,
          ),
        ),
      ).values(),
    ),
  );
  const chosen = $derived(files[activeFile]);
  const sources = $derived(
    Array.from(
      new Map(
        issues.flatMap((issue) => issue.sources.map((source) => [source.link, source] as const)),
      ).values(),
    ),
  );
  let zoom = $state(false);
  let viewer = $state<HTMLDivElement>();
  let query = $state("");
  let matches = $state.raw<PublicBuildSummary[]>();
  let error = $state("");
  let busy = $state(false);
  let reason = $state("");
  let videoError = $state("");
  async function search() {
    if (query.trim() === "") return;
    busy = true;
    error = "";
    try {
      const q = query.trim().replace(/^#/, "");
      matches = /^[1-9]\d*$/.test(q)
        ? [unwrap(await buildsGet({ client: api.client, path: { build_id: Number(q) } }))]
        : unwrap(await buildsList({ client: api.client, query: { q, page_size: 8 } })).items;
    } catch (e) {
      error = errorMessage(ApiError.from(e));
    } finally {
      busy = false;
    }
  }
  async function include(target: number) {
    const file = chosen;
    if (!file) return;
    busy = true;
    error = "";
    try {
      const detail = unwrap(await buildsGet({ client: api.client, path: { build_id: target } }));
      add({
        source: file.issue.id,
        source_revision: file.issue.revision,
        attachment: file.identity,
        target,
        target_revision: detail.revision,
      });
    } catch (e) {
      error = errorMessage(ApiError.from(e));
    } finally {
      busy = false;
    }
  }
  function mark(issue: CatalogueIssue, id: string, value: string) {
    const draft = selections[keyFor(issue)];
    if (draft) draft.files[id] = value;
  }
  function excludeRest() {
    if (!chosen || reason.trim() === "") return;
    for (const issue of issues) {
      if (
        issue.attachments.some((f) => f.identity === chosen.identity) &&
        (selections[keyFor(issue)]?.files[chosen.identity] ?? "") === ""
      )
        mark(issue, chosen.identity, reason.trim());
    }
    reason = "";
  }
</script>

{#snippet decision(issue: CatalogueIssue, id: string)}
  {@const file = issue.attachments.find((f) => f.identity === id)}
  {#if file}
    <SelectField
      label={m.workspaceFileFor({ file: file.filename, id: issue.id })}
      labelVisibility="hidden"
      value={selections[keyFor(issue)]?.files[id] ?? ""}
      onchange={(e) => mark(issue, id, e.currentTarget.value)}
    >
      <option value="">{m.workspaceMark()}</option>
      <option value="assign" disabled={file.mime === null}>{m.workspaceAssign()}</option>
      {#each [m.workspaceWrong(), m.workspaceRepeat(), m.workspaceUnrelated()] as label (label)}
        <option value={label}>{label}</option>
      {/each}
      {@const custom = selections[keyFor(issue)]?.files[id]}
      {#if custom !== undefined && custom !== "" && !["assign", m.workspaceWrong(), m.workspaceRepeat(), m.workspaceUnrelated()].includes(custom)}
        <option value={custom}>{custom}</option>
      {/if}
    </SelectField>
  {:else}—{/if}
{/snippet}

{#if chosen}
  <Layout pattern="stack" gap="md">
    <Card>
      <Layout pattern="stack" gap="xs">
        {#each sources as source, i (source.link)}
          <details open={i === 0}>
            <summary class="cursor-pointer font-semibold"
              >{m.issueSourceNumber({ number: i + 1 })}</summary
            >
            <div class="max-h-56 overflow-auto wrap-anywhere whitespace-pre-wrap">
              {source.content}
            </div>
            <a
              class="text-sm underline"
              href={source.link}
              target="_blank"
              rel="noopener noreferrer">{m.workspaceSource()} ↗</a
            >
          </details>
        {:else}<p>{m.workspaceMissing()}</p>{/each}
      </Layout>
    </Card>
    <Layout pattern="panes" align="start" gap="md">
      <div class="min-w-0 @4xl:sticky @4xl:top-20">
        <Layout pattern="stack" gap="sm">
          <Layout pattern="split" wrap>
            <strong class="wrap-anywhere">{chosen.filename}</strong>
            <span>{m.workspacePosition({ current: activeFile + 1, total: files.length })}</span>
          </Layout>
          <div bind:this={viewer} class="max-h-96 overflow-auto rounded-md bg-surface-muted">
            {#if chosen.mime?.startsWith("video/")}
              {#key chosen.src}
                <video
                  src={chosen.src}
                  playsinline
                  controls
                  preload="metadata"
                  class="max-h-96 w-full"
                  aria-label={chosen.filename}
                  {@attach (node) => {
                    const failed = () => {
                      videoError = node.getAttribute("src") ?? "";
                    };
                    node.addEventListener("error", failed);
                    return () => node.removeEventListener("error", failed);
                  }}><track kind="captions" /></video
                >
                {#if videoError === chosen.src}<Notice tone="warning">{m.issueUnavailable()}</Notice
                  >{/if}
              {/key}
            {:else if chosen.mime}
              <div class={zoom ? "min-w-5xl" : "w-full"}>
                {#key chosen.src}<Image
                    src={chosen.src}
                    alt={chosen.filename}
                    width={800}
                    height={540}
                    fit="contain"
                    priority
                    fallbackLabel={m.issueUnavailable()}
                  />{/key}
              </div>
            {:else}<Notice tone="warning">{m.workspaceNoPreview()}</Notice>{/if}
          </div>
          {#if chosen.mime}
            <Layout pattern="cluster" gap="sm">
              {#if chosen.mime.startsWith("image/")}<Button size="sm" onclick={() => (zoom = !zoom)}
                  >{zoom ? m.workspaceFit() : m.workspaceZoom()}</Button
                >{/if}
              <Button size="sm" onclick={() => void viewer?.requestFullscreen()}
                >{m.workspaceFullscreen()}</Button
              >
              <Button size="sm" href={chosen.src} target="_blank" rel="noopener noreferrer"
                >{m.issueOpen()} ↗</Button
              >
            </Layout>
          {/if}
          <Layout pattern="cluster" wrap gap="xs">
            {#each files as file, i (file.identity)}
              <Button
                size="sm"
                variant={activeFile === i ? "primary" : "secondary"}
                aria-pressed={i === activeFile}
                title={file.filename}
                onclick={() => {
                  activeFile = i;
                  zoom = false;
                  reason = "";
                }}
              >
                {#if file.mime?.startsWith("image/")}<span class="w-12"
                    ><Image
                      src={file.src}
                      alt={file.filename}
                      width={80}
                      height={48}
                      fit="contain"
                      fallback="icon"
                      fallbackLabel={m.issueUnavailable()}
                    /></span
                  >{/if}
                {m.workspaceOtherFile({ number: i + 1 })}
              </Button>
            {/each}
          </Layout>
          <details>
            <summary class="cursor-pointer underline">{m.workspaceExcludeRest()}</summary>
            <Layout pattern="stack" gap="xs">
              <TextField label={m.issueReason()} maxlength={400} bind:value={reason} />
              <Button
                disabled={reason.trim() === "" || reason.trim() === "assign"}
                onclick={excludeRest}>{m.workspaceExcludeRest()}</Button
              >
            </Layout>
          </details>
        </Layout>
      </div>
      <Layout pattern="stack" gap="md">
        <Layout pattern="split">
          <h3 class="font-semibold">{m.issueAssign()}</h3>
          <Button
            size="sm"
            href={myBuildsRoute.href({ fragment: "start" })}
            target="_blank"
            rel="noopener noreferrer">{m.issueCreate()} ↗</Button
          >
        </Layout>
        {#each issues as issue (issue.id)}
          <Layout pattern="stack" gap="xs">
            <Layout pattern="split" wrap>
              <strong>#{issue.id}</strong>
              {@render decision(issue, chosen.identity)}
            </Layout>
            <BuildEvidence
              {issue}
              {canMerge}
              topic="attachments"
              bind:draft={selections[keyFor(issue)]}
            />
          </Layout>
        {/each}
        <details>
          <summary class="cursor-pointer font-semibold underline">{m.workspaceAdd()}</summary>
          <Layout pattern="stack" gap="sm">
            <p>{m.workspaceCandidateHelp()}</p>
            <form
              onsubmit={(e) => {
                e.preventDefault();
                void search();
              }}
            >
              <Layout pattern="cluster" align="end">
                <TextField label={m.draftBuildSearch()} bind:value={query} />
                <Button type="submit" disabled={busy}>{m.navSearch()}</Button>
              </Layout>
            </form>
            {#if error}<Notice tone="danger">{error}</Notice>{/if}
            {#if matches}
              {#each matches as match (match.id)}
                <Layout pattern="split" wrap>
                  <a
                    class="underline"
                    target="_blank"
                    rel="noopener noreferrer"
                    href={buildRoute({ id: match.id }).href()}>#{match.id} · {buildName(match)}</a
                  >
                  <Button
                    disabled={busy ||
                      issues.some(
                        (issue) =>
                          issue.id === match.id &&
                          issue.attachments.some((f) => f.identity === chosen.identity),
                      )}
                    onclick={() => void include(match.id)}>{m.workspaceAdd()}</Button
                  >
                </Layout>
              {:else}<p>{m.draftBuildNoMatches()}</p>{/each}
            {/if}
          </Layout>
        </details>
      </Layout>
    </Layout>
    <details open={files.length > 1 && issues.length > 1}>
      <summary class="cursor-pointer font-semibold">{m.workspaceMatrix()}</summary>
      <div class="overflow-x-auto">
        <DataTable
          caption={m.workspaceMatrix()}
          captionHidden
          rows={files}
          columns={[
            { id: "file", header: m.workspaceAttachments(), value: (row) => row.filename },
            ...issues.map((issue) => ({
              id: String(issue.id),
              header: `#${issue.id}`,
              value: () => null,
            })),
          ]}
          getRowId={(file) => file.identity}
          labels={tableLabels()}
        >
          {#snippet cell(file, column)}
            {#if column.id === "file"}
              {@const i = files.indexOf(file)}
              <Button
                size="sm"
                variant={activeFile === i ? "primary" : "secondary"}
                onclick={() => {
                  activeFile = i;
                  viewer?.scrollIntoView({ block: "center" });
                }}>{m.workspaceOtherFile({ number: i + 1 })}</Button
              >
            {:else}
              {@const issue = issues.find((row) => String(row.id) === column.id)}
              {#if issue}<div class="min-w-40">{@render decision(issue, file.identity)}</div>{/if}
            {/if}
          {/snippet}
        </DataTable>
      </div>
    </details>
  </Layout>
{/if}
