<script lang="ts">
  import { onMount, untrack } from "svelte";
  import { ApiError, unwrap } from "@/api-client/api-error";
  import { BrowserApi, errorMessage } from "@/api-client/mutation";
  import {
    catalogueIssue,
    catalogueReviewIndex,
    catalogueReviewSave,
    catalogueReviewUndo,
    catalogueReviewCandidate,
  } from "@/generated/sdk.gen";
  import type {
    CatalogueIssue,
    ReviewIndex,
    ReviewGroup,
    ReviewTopic,
    ReviewCandidate,
  } from "@/generated/types.gen";
  import * as m from "@/locales/messages-workspace.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import { initialSelection, selectionPatch, topics, type Selection } from "./workspace";
  import FileReview from "./FileReview.svelte";
  import BuildEvidence from "./BuildEvidence.svelte";

  let {
    apiBaseUrl,
    account,
    canMerge,
  }: { apiBaseUrl: string; account: string; canMerge: boolean } = $props();
  const api = new BrowserApi(untrack(() => apiBaseUrl));
  const storageKey = untrack(() => `catalogue-review:${account}`);
  let index = $state.raw<ReviewIndex>();
  let topic = $state<ReviewTopic>("attachments");
  let cursor = $state(0);
  let query = $state("");
  let later = $state(false);
  let batch = $state(false);
  let deferred = $state<Record<string, string>>({});
  let reminder = $state("");
  let receipt = $state("");
  let saving = $state(false);
  let loading = $state(true);
  let error = $state("");
  let notice = $state("");
  let issues = $state.raw<CatalogueIssue[]>([]);
  let selections = $state<Record<string, Selection>>({});
  let activeFile = $state(0);
  let generation = 0;
  let stopped = false;
  const all = $derived(index?.groups ?? []);
  const builds = $derived(new Map(index?.builds.map((b) => [b.id, b])));
  const groupKey = (g: ReviewGroup) =>
    `${g.topic}-${g.builds.map((id) => `${id}.${builds.get(id)?.revision ?? 0}`).join("-")}`;
  const groups = $derived(
    all.filter(
      (g) =>
        g.topic === topic &&
        Boolean(deferred[groupKey(g)]) === later &&
        g.builds.some((id) => {
          const b = builds.get(id);
          return (
            b &&
            [String(id), b.date, ...b.creators, ...b.sources, ...b.notes].some((s) =>
              s.toLowerCase().includes(query.trim().toLowerCase().replace(/^#/, "")),
            )
          );
        }),
    ),
  );
  const step = $derived(batch && topic !== "attachments" ? 5 : 1);
  const current = $derived(groups.slice(cursor, cursor + step));
  const focus = $derived(current[0]);
  const keyFor = (issue: CatalogueIssue) => [topic, issue.id, issue.revision].join("-");
  const plan = $derived.by(() => {
    try {
      return issues.flatMap((issue) => {
        const draft = selections[keyFor(issue)];
        const patch = draft && selectionPatch(issue, draft);
        return patch ? [patch] : [];
      });
    } catch {
      return null;
    }
  });
  function failure(caught: unknown) {
    const e = ApiError.from(caught);
    return e.status === 404 || e.status === 409 ? m.workspaceStale() : errorMessage(e);
  }
  function remember() {
    try {
      sessionStorage.setItem(
        storageKey,
        JSON.stringify({ topic, build: focus?.builds[0], deferred, receipt, query, batch, later }),
      );
    } catch {
      /* The workspace still works without tab storage. */
    }
  }
  onMount(() => {
    try {
      const saved = JSON.parse(sessionStorage.getItem(storageKey) ?? "null");
      if (saved != null && Object.hasOwn(topics, saved.topic)) {
        topic = saved.topic;
        deferred = saved.deferred;
        receipt = saved.receipt;
        query = saved.query;
        batch = saved.batch;
        later = saved.later;
      }
      void reload(saved?.build);
    } catch {
      void reload();
    }
    return () => {
      stopped = true;
      generation++;
    };
  });
  async function reload(prefer?: number) {
    loading = true;
    error = "";
    try {
      index = unwrap(await catalogueReviewIndex({ client: api.client }));
      const found = groups.findIndex((g) => g.builds.includes(prefer ?? -1));
      await open(found < 0 ? Math.min(cursor, Math.max(0, groups.length - 1)) : found);
    } catch (e) {
      error = failure(e);
      loading = false;
    }
  }
  async function open(at: number) {
    const request = ++generation;
    cursor = Math.max(at, 0);
    activeFile = 0;
    reminder = "";
    error = "";
    issues = [];
    loading = true;
    remember();
    const ids = current.flatMap((g) => g.builds);
    try {
      const rows = await Promise.all(
        ids.map(async (id) =>
          unwrap(await catalogueIssue({ client: api.client, path: { build_id: id } })),
        ),
      );
      if (request !== generation) return;
      if (rows.some((row) => row.revision !== builds.get(row.id)?.revision)) {
        error = m.workspaceStale();
        return;
      }
      for (const row of rows) selections[keyFor(row)] ??= initialSelection(row);
      issues = rows;
    } catch (e) {
      if (request === generation) error = failure(e);
    } finally {
      if (request === generation) loading = false;
    }
  }
  function switchQueue(next: ReviewTopic) {
    topic = next;
    later = false;
    query = "";
    notice = "";
    void open(0);
  }
  function move(direction: number) {
    const to = cursor + step * direction;
    if (to < groups.length && !saving) void open(Math.max(0, to));
  }
  async function write(action: "save" | "undo" | ReviewCandidate) {
    if (saving || loading) return;
    saving = true;
    error = "";
    notice = "";
    const next = groups[cursor + step]?.builds[0] ?? groups[0]?.builds[0];
    try {
      if (action === "undo") {
        await api.mutate(
          (headers) => catalogueReviewUndo({ client: api.client, headers, path: { receipt } }),
          { idempotencyKey: crypto.randomUUID() },
        );
        receipt = "";
        notice = m.workspaceUndone();
        await reload();
      } else if (action === "save") {
        if (plan === null || plan.length === 0) return;
        const changes = $state.snapshot(plan);
        for (let attempt = 0; attempt < 40 && !stopped; attempt++) {
          const result = await api.mutate(
            (headers) => catalogueReviewSave({ client: api.client, headers, body: { changes } }),
            { idempotencyKey: crypto.randomUUID() },
          );
          if (result.data.receipt !== null) {
            receipt = result.data.receipt;
            notice = m.issueSaved();
            remember();
            await reload(next);
            return;
          }
          notice = m.workspacePreparing();
          await new Promise((resolve) => setTimeout(resolve, 3000));
        }
        notice = "";
        error = m.issueRetry();
      } else {
        const result = await api.mutate(
          (headers) => catalogueReviewCandidate({ client: api.client, headers, body: action }),
          { idempotencyKey: crypto.randomUUID() },
        );
        receipt = result.data.receipt ?? "";
        notice = m.workspaceAdded();
        remember();
        await reload(action.source);
      }
    } catch (e) {
      error = failure(e);
      notice = "";
    } finally {
      saving = false;
    }
  }
  function keydown(event: KeyboardEvent) {
    if (saving || loading || event.isComposing || event.defaultPrevented || event.repeat) return;
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter" && (plan?.length ?? 0) > 0) {
      event.preventDefault();
      void write("save");
      return;
    }
    if (
      event.altKey ||
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      !(event.target instanceof HTMLElement) ||
      event.target.closest("input,textarea,select,button,video,[contenteditable]")
    )
      return;
    if (event.key === "j") move(1);
    if (event.key === "k") move(-1);
    if (topic === "attachments" && focus && ["ArrowRight", "ArrowLeft"].includes(event.key)) {
      event.preventDefault();
      activeFile = (activeFile + (event.key === "ArrowRight" ? 1 : -1) + focus.count) % focus.count;
    }
  }
</script>

<svelte:window onkeydown={keydown} />
<div class="@container noscript:hidden">
  <Layout pattern="stack" gap="md">
    <p class="text-fg-muted">{m.workspaceIntro()}</p>
    <Layout pattern="cluster" gap="xs" wrap>
      {#each Object.entries(topics) as [name, label] (name)}
        {@const count = all
          .filter((g) => g.topic === name)
          .reduce((sum, g) => sum + (name === "attachments" ? 1 : g.count), 0)}
        <Button
          variant={topic === name ? "primary" : "secondary"}
          aria-pressed={topic === name}
          disabled={saving}
          onclick={() => switchQueue(name as ReviewTopic)}>{label()} · {count}</Button
        >
      {/each}
    </Layout>
    <Layout pattern="cluster" align="end" wrap>
      <div class="grow">
        <TextField
          label={m.workspaceFilter()}
          value={query}
          disabled={saving}
          onchange={(event) => {
            query = event.currentTarget.value;
            void open(0);
          }}
        />
      </div>
      <Button disabled={saving} onclick={() => void reload(focus?.builds[0])}
        >{m.workspaceReload()}</Button
      >
      <Button
        disabled={saving}
        aria-pressed={later}
        onclick={() => {
          later = !later;
          void open(0);
        }}
        >{later ? m.workspaceContinue() : m.workspaceDeferred()} · {all.filter(
          (g) => g.topic === topic && Boolean(deferred[groupKey(g)]),
        ).length}</Button
      >
    </Layout>
    {#if topic !== "attachments"}<CheckField
        label={m.workspaceBatch()}
        checked={batch}
        disabled={saving}
        onchange={(e) => {
          batch = e.currentTarget.checked;
          void open(0);
        }}
      />{/if}
    <Layout pattern="split" wrap>
      <Layout pattern="cluster" gap="sm">
        <Button size="sm" disabled={saving || cursor === 0} onclick={() => move(-1)}
          >{m.commonPrevious()}</Button
        >
        <strong
          >{m.workspacePosition({ current: focus ? cursor + 1 : 0, total: groups.length })}</strong
        >
        <Button
          size="sm"
          disabled={saving || cursor + step >= groups.length}
          onclick={() => move(1)}>{m.commonNext()}</Button
        >
      </Layout>
      {#if receipt}<Button disabled={saving || loading} onclick={() => void write("undo")}
          >{m.workspaceUndo()}</Button
        >{/if}
    </Layout>
    {#if notice}<Notice role="status" tone={saving ? "info" : "success"}>{notice}</Notice>{/if}
    {#if error}<Notice tone="danger" role="alert">{error}</Notice>{/if}
    {#if loading}<p role="status">{m.workspaceLoading()}</p>
    {:else if !focus}<p>{m.workspaceEmpty()}</p>
    {:else if issues.length}
      <FieldGroup label={topics[topic]()} labelVisibility="hidden" disabled={saving}>
        <Layout pattern="stack" gap="lg">
          {#if later}<Notice>{deferred[groupKey(focus)]}</Notice>{/if}
          {#if topic === "attachments"}
            {#key focus}
              <FileReview
                {issues}
                {api}
                bind:activeFile
                {canMerge}
                bind:selections
                {keyFor}
                add={(candidate) => void write(candidate)}
              />
            {/key}
          {:else}
            {#each issues as issue, i (issue.id)}
              <BuildEvidence
                {issue}
                {canMerge}
                {topic}
                notes={current[i]?.notes ?? []}
                bind:draft={selections[keyFor(issue)]}
              />
            {/each}
          {/if}
          <Layout pattern="cluster" wrap align="end">
            {#if !later}<TextField
                label={m.workspaceReason()}
                bind:value={reminder}
                maxlength={400}
              />{/if}
            <Button
              disabled={!later && reminder.trim() === ""}
              onclick={() => {
                if (later) deferred[groupKey(focus)] = "";
                else deferred[groupKey(focus)] = reminder.trim();
                void open(Math.min(cursor, Math.max(0, groups.length - 1)));
              }}>{later ? m.workspaceReopen() : m.workspaceLater()}</Button
            >
          </Layout>
          <p class="text-sm text-fg-muted">{m.workspaceKeys()}</p>
        </Layout>
      </FieldGroup>
      <div class="sticky bottom-0 z-10">
        <Notice tone={plan ? "info" : "warning"}>
          <Layout pattern="split" wrap>
            <span>{plan ? m.workspaceChanges({ count: plan.length }) : m.workspaceInvalid()}</span>
            <Layout pattern="cluster" wrap>
              <Button
                disabled={saving}
                onclick={() => {
                  for (const issue of issues) selections[keyFor(issue)] = initialSelection(issue);
                }}>{m.workspaceReset()}</Button
              >
              <Button
                variant="primary"
                disabled={(plan?.length ?? 0) === 0 || saving}
                onclick={() => void write("save")}
                >{saving ? m.workspaceSaving() : m.workspaceSave()}</Button
              >
            </Layout></Layout
          >
        </Notice>
      </div>
    {/if}
  </Layout>
</div>
