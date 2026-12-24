<script lang="ts" module>
  /** A schematic measurement as the form would show it. */
  export type AttachmentSelection = { media: string[]; schematics: string[]; unsettled: boolean };
  export type Suggestion = { label: string; value: string };
</script>

<script lang="ts">
  import { isEqual } from "es-toolkit";
  import { onMount, untrack } from "svelte";
  import { SvelteMap } from "svelte/reactivity";
  import { ApiError, unwrap } from "@/api-client/api-error";
  import { BrowserApi, errorMessage } from "@/api-client/mutation";
  import {
    submissionMediaDiscard,
    submissionMediaList,
    submissionMediaUpload,
    submissionSchematicDiscard,
    submissionSchematicList,
    submissionSchematicPrimary,
    submissionSchematicSuggestions,
    submissionSchematicUpload,
  } from "@/generated/sdk.gen";
  import type {
    DraftMediaListResponse,
    DraftSchematicResponse,
    SchematicFieldSuggestion,
    SchematicSubmissionSuggestions,
  } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import type { MediaItem, MediaLabels, MediaStatus } from "@/ui/patterns/media";
  import MediaUploader from "@/ui/patterns/MediaUploader.svelte";

  /**
   * A draft's schematic and its images and videos, dropped in one place and told apart by
   * type. Files upload as soon as they are chosen, and the list refreshes while the server
   * processes them; until the server has a thumbnail, an image shows the chosen file. Removing waits a few seconds so it
   * can be undone. Once a schematic added here is read, its measurements go to `onmeasured`.
   * Those that `describe` still finds missing or different are offered, to use with `onapply`. Each upload first calls `save`, which an
   * unsaved draft needs to exist before it can hold files. `onfiles` is called when the
   * draft gains or loses a schematic, or an image or video is ready.
   */
  type Props = {
    baseUrl: string;
    draftId: string;
    save?: () => Promise<void>;
    editable?: boolean;
    schematics: DraftSchematicResponse[];
    media: DraftMediaListResponse;
    describe: (suggestion: SchematicFieldSuggestion, review?: boolean) => Suggestion | null;
    onapply: (suggestions: SchematicFieldSuggestion[]) => void;
    onmeasured?: (suggestions: SchematicFieldSuggestion[]) => void;
    onfiles?: () => void;
  };
  let {
    baseUrl,
    draftId,
    save,
    editable = true,
    schematics: initialSchematics,
    media: initialMedia,
    describe,
    onapply,
    onmeasured,
    onfiles,
  }: Props = $props();

  const api = new BrowserApi(baseUrl);
  const path = $derived({ draft_id: draftId });
  let schematics = $state(initialSchematics);
  let media = $state(initialMedia);
  let analysis = $state<SchematicSubmissionSuggestions>();
  let error = $state("");
  /** Files this page is uploading or failed to upload, by upload id. */
  const local = new SvelteMap<
    string,
    { file: File; schematic: boolean; status: MediaStatus; error?: string }
  >();
  /** Removals waiting out their undo window or, once `sent`, past it. */
  const removing = new SvelteMap<
    string,
    { timer: ReturnType<typeof setTimeout>; sent?: Promise<void> }
  >();
  /** Object URLs of images chosen here, shown until the server's thumbnail exists. */
  const previews = new SvelteMap<string, string>();
  const UNDO_MS = 6000;
  const POLL_MS = 3000;

  const SCHEMATIC_STATUS = {
    uploading: "uploading",
    pending: "processing",
    ready: "ready",
    rejected: "failed",
    failed: "failed",
    deleting: "removed",
    deleted: "removed",
  } as const satisfies Record<DraftSchematicResponse["state"], MediaStatus>;
  const MEDIA_STATUS = {
    processing: "processing",
    completed: "ready",
    dead: "failed",
    discarded: "removed",
  } as const satisfies Record<DraftMediaListResponse["media"][number]["status"], MediaStatus>;

  const live = (status: MediaStatus, id: string) => (removing.has(id) ? "removed" : status);
  const pendingFor = (schematic: boolean) =>
    [...local].flatMap(([id, item]) =>
      item.schematic === schematic && !listed(id)
        ? [
            {
              id,
              name: item.file.name,
              status: item.status,
              error: item.error,
              removable: item.status === "failed",
              thumb: localThumb(id),
            },
          ]
        : [],
    );
  const localThumb = (id: string) => {
    const src = previews.get(id);
    return src === undefined ? undefined : { src };
  };
  const listed = (id: string) =>
    schematics.some((item) => item.id === id) || media.media.some((item) => item.id === id);

  const schematicItems = $derived<MediaItem[]>([
    ...schematics
      .filter((item) => !item.discarded && item.state !== "deleted")
      .map((item) => ({
        id: item.id,
        name: item.filename,
        status: live(SCHEMATIC_STATUS[item.state], item.id),
        primary: item.primary ?? false,
        // Only bytes that never arrived can be sent again, and only by the page holding the file.
        retryable: item.state === "failed" && local.has(item.id),
        error:
          item.state === "rejected" || item.state === "failed"
            ? m.draftSchematicUnreadable()
            : undefined,
      })),
    ...pendingFor(true),
  ]);
  const mediaItems = $derived<MediaItem[]>([
    ...media.media
      .filter((item) => item.status !== "discarded")
      .map((item, index) => {
        const preview =
          item.artifacts.find((a) => a.role === "video_thumbnail") ??
          item.artifacts.find((a) => a.role === "output" && a.content_type.startsWith("image/"));
        return {
          id: item.id,
          name:
            local.get(item.id)?.file.name ??
            (item.kind === "video"
              ? m.draftVideoName({ n: index + 1 })
              : m.draftImageName({ n: index + 1 })),
          status: live(MEDIA_STATUS[item.status], item.id),
          thumb: preview
            ? {
                src: baseUrl === "" ? preview.url : new URL(preview.url, baseUrl).href,
                width: preview.width,
                height: preview.height,
              }
            : localThumb(item.id),
          error: item.status === "dead" ? m.draftMediaUnreadable() : undefined,
          retryable: false,
        };
      }),
    ...pendingFor(false),
  ]);
  const busy = $derived(
    [...schematicItems, ...mediaItems].some(
      (item) => item.status === "uploading" || item.status === "processing",
    ),
  );
  /** The files selected for this edit, with pending uploads and undoable removals settled before submit. */
  export function selection(): AttachmentSelection {
    return {
      media: mediaItems.filter((item) => item.status !== "removed").map((item) => item.name),
      schematics: schematicItems
        .filter((item) => item.status !== "removed")
        .map((item) => item.name),
      unsettled:
        removing.size > 0 ||
        [...mediaItems, ...schematicItems].some((item) => item.status !== "ready"),
    };
  }

  /**
   * Send the removals still open to undo, so a submission leaves their files out. Returns
   * whether there were any.
   */
  export async function finishRemovals(): Promise<boolean> {
    const waiting = removing.keys().toArray();
    await Promise.all(waiting.map(sendRemoval));
    return waiting.length > 0;
  }

  const primary = $derived(
    schematics.find((item) => item.primary && item.state === "ready" && !item.discarded),
  );
  const offered = $derived(
    (analysis?.suggestions ?? []).flatMap((suggestion) => {
      const shown = describe(suggestion);
      return shown ? [{ suggestion, shown }] : [];
    }),
  );

  const alternatives = $derived.by(() => {
    const patterns = analysis?.detections?.find(
      (item) => item.field_id === "patterns" && item.status === "ambiguous",
    );
    if (!Array.isArray(patterns?.value)) return [];
    return patterns.value.flatMap((value) => {
      if (!Array.isArray(value)) return [];
      if (value.length === 0) return [m.draftPatternUnknown()];
      const shown = describe(
        { field_id: "patterns", value, evidence: patterns.reason ?? "" },
        true,
      );
      return shown ? [shown.value] : [];
    });
  });

  const settled = () => [
    ...schematics.filter((item) => !item.discarded).map((item) => item.id),
    ...media.media.filter((item) => item.status === "completed").map((item) => item.id),
  ];

  let asked = 0;
  let answered = 0;
  async function refresh(): Promise<void> {
    const request = ++asked;
    const [nextSchematics, nextMedia] = await Promise.all([
      submissionSchematicList({ client: api.client, path }).then(unwrap),
      submissionMediaList({ client: api.client, path }).then(unwrap),
    ]);
    // A slow poll must not bring back a file removed since it was sent.
    if (request < answered) return;
    answered = request;
    const before = settled();
    schematics = nextSchematics;
    media = nextMedia;
    if (!isEqual(before, settled())) onfiles?.();
  }

  // Poll while anything is uploading or processing; the server has no push for this.
  $effect(() => {
    if (!busy) return;
    const timer = setInterval(() => void refresh().catch(() => undefined), POLL_MS);
    return () => clearInterval(timer);
  });

  // A schematic read before this visit may have had its measurements undone or cleared.
  const openedWith = untrack(() => primary?.id);
  // Ask for the main schematic's measurements whenever a different one becomes ready.
  $effect(() => {
    const id = primary?.id;
    analysis = undefined;
    if (id === undefined) return;
    const controller = new AbortController();
    submissionSchematicSuggestions({
      client: api.client,
      path: { ...path, upload_id: id },
      signal: controller.signal,
    })
      .then(unwrap)
      .then((result) => {
        if (controller.signal.aborted) return;
        analysis = result;
        if (id !== openedWith) onmeasured?.(result.suggestions ?? []);
      })
      .catch(() => undefined);
    return () => controller.abort();
  });

  onMount(() => () => {
    removing.forEach(({ timer }) => clearTimeout(timer));
    previews.forEach((url) => URL.revokeObjectURL(url));
  });

  async function upload(id: string): Promise<void> {
    const item = local.get(id);
    if (!item) return;
    local.set(id, { ...item, status: "uploading", error: undefined });
    try {
      await save?.();
      if (item.schematic)
        await api.mutate(
          (headers) =>
            submissionSchematicUpload({
              client: api.client,
              headers,
              path: { ...path, upload_id: id },
              query: { filename: item.file.name },
              body: item.file,
            }),
          { idempotencyKey: id },
        );
      else
        await api.mutate(
          (headers) =>
            submissionMediaUpload({
              client: api.client,
              headers: { ...headers, "Content-Type": item.file.type },
              path: { ...path, kind: item.file.type.startsWith("video/") ? "video" : "image" },
              query: { upload_id: id },
              body: item.file,
            }),
          { idempotencyKey: id },
        );
      local.set(id, { ...item, status: "processing" });
      await refresh();
    } catch (caught) {
      local.set(id, { ...item, status: "failed", error: errorMessage(ApiError.from(caught)) });
    }
  }

  const SCHEMATIC_TYPES = ".litematic,.schem,.schematic,.nbt,.mcstructure";
  const isSchematic = (file: File) =>
    SCHEMATIC_TYPES.split(",").some((extension) => file.name.toLowerCase().endsWith(extension));

  function choose(files: File[], rejected: File[]): void {
    const tooLarge = files.filter(
      (file) =>
        !isSchematic(file) &&
        file.size >
          (file.type.startsWith("video/")
            ? media.limits.max_video_bytes
            : media.limits.max_image_bytes),
    );
    error =
      rejected.length + tooLarge.length > 0
        ? [...rejected, ...tooLarge].some(isSchematic)
          ? m.draftSchematicRejected()
          : m.draftMediaRejected()
        : "";
    for (const file of files) {
      if (tooLarge.includes(file)) continue;
      const id = crypto.randomUUID();
      const schematic = isSchematic(file);
      if (file.type.startsWith("image/")) previews.set(id, URL.createObjectURL(file));
      local.set(id, { file, schematic, status: "queued" });
      void upload(id);
    }
  }

  function remove(id: string): void {
    if (local.has(id) && !listed(id)) {
      local.delete(id);
      return;
    }
    const timer = setTimeout(() => {
      sendRemoval(id).catch((caught: unknown) => (error = errorMessage(ApiError.from(caught))));
    }, UNDO_MS);
    removing.set(id, { timer });
  }

  async function sendRemoval(id: string): Promise<void> {
    const removal = removing.get(id);
    if (removal === undefined) return;
    clearTimeout(removal.timer);
    removal.sent ??= discard(id);
    await removal.sent;
  }

  async function discard(id: string): Promise<void> {
    const schematic = schematics.some((item) => item.id === id);
    try {
      await api.mutate(
        (headers) =>
          schematic
            ? submissionSchematicDiscard({
                client: api.client,
                headers,
                path: { ...path, upload_id: id },
              })
            : submissionMediaDiscard({
                client: api.client,
                headers,
                path: { ...path, upload_id: id },
              }),
        { idempotencyKey: crypto.randomUUID() },
      );
      await refresh();
    } finally {
      removing.delete(id);
    }
  }

  function undo(id: string): void {
    const removal = removing.get(id);
    // Too late: the file is already being removed.
    if (removal?.sent !== undefined) return;
    clearTimeout(removal?.timer);
    removing.delete(id);
  }

  async function makePrimary(id: string): Promise<void> {
    try {
      await api.mutate(
        (headers) =>
          submissionSchematicPrimary({
            client: api.client,
            headers,
            path: { ...path, upload_id: id },
          }),
        { idempotencyKey: crypto.randomUUID() },
      );
      await refresh();
    } catch (caught) {
      error = errorMessage(ApiError.from(caught));
    }
  }

  const labels: MediaLabels = {
    drop: m.draftDropFiles(),
    browse: m.draftBrowseFiles(),
    status: {
      queued: m.draftFileQueued(),
      uploading: m.draftFileUploading(),
      processing: m.draftFileProcessing(),
      ready: m.draftFileReady(),
      failed: m.draftFileFailed(),
      removed: m.draftFileRemoved(),
    },
    primary: m.draftSchematicPrimary(),
    remove: (name) => m.draftFileRemove({ name }),
    undo: m.draftFileUndo(),
    retry: m.draftFileRetry(),
    setPrimary: (name) => m.draftSchematicMakePrimary({ name }),
    summary: ({ ready, failed }) => m.draftFileSummary({ ready, failed }),
  };
  const megabytes = (bytes: number) => Math.floor(bytes / (1024 * 1024));
</script>

<Layout pattern="stack" gap="lg">
  {#if error}<Notice tone="danger" role="alert">{error}</Notice>{/if}
  <MediaUploader
    label={m.draftFiles()}
    limitsLabel={m.draftMediaLimits({
      images: media.limits.max_images,
      videos: media.limits.max_videos,
      imageMegabytes: megabytes(media.limits.max_image_bytes),
      videoMegabytes: megabytes(media.limits.max_video_bytes),
      totalMegabytes: megabytes(media.limits.max_source_bytes),
    })}
    accept={`${SCHEMATIC_TYPES},image/*,video/*`}
    disabled={!editable}
    items={[...schematicItems, ...mediaItems]}
    {labels}
    onFiles={choose}
    onRetry={(id) => void upload(id)}
    onRemove={remove}
    onUndoRemove={undo}
    onSetPrimary={schematicItems.filter((item) => item.status === "ready").length > 1
      ? (id) => {
          if (schematicItems.some((item) => item.id === id)) void makePrimary(id);
        }
      : undefined}
  />
  {#if offered.length > 0}
    <Notice title={m.draftSuggestionsTitle()} actions={editable ? applyAll : undefined}>
      {#if offered.some(({ suggestion }) => suggestion.field_id === "restrictions")}
        <p>{m.draftRestrictionInventory()}</p>
      {/if}
      <DescriptionList
        items={offered.map(({ shown }) => ({ term: shown.label, value: shown.value }))}
      />
    </Notice>
  {/if}
  {#if alternatives.length > 1}
    <Notice title={m.draftPatternReview()} role="status">
      <ul class="list-inside list-disc">
        {#each alternatives as combination, index (index)}
          <li>{combination}</li>
        {/each}
      </ul>
    </Notice>
  {/if}
</Layout>

{#snippet applyAll()}
  <Button size="sm" onclick={() => onapply(offered.map(({ suggestion }) => suggestion))}>
    {m.draftSuggestionsApply()}
  </Button>
{/snippet}
