<script lang="ts">
  import { onMount, untrack } from "svelte";
  import { buildTitle } from "@/features/catalogue/builds/presentation";
  import type { BuildDetail, IssueSource } from "@/generated/types.gen";
  import * as m from "@/locales/messages-workspace.gen";
  import { buildEditRoute, buildRoute } from "@/navigation/builds";
  import Button from "@/ui/actions/Button.svelte";
  import InlineButton from "@/ui/actions/InlineButton.svelte";
  import Heading from "@/ui/content/Heading.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Image from "@/ui/data/Image.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import CompareTable from "@/ui/table/CompareTable.svelte";
  import { comparedFacts } from "./compared-facts";
  import FilePreview from "./FilePreview.svelte";
  import { DISMISSALS, fileField, NEW_BUILD, reasonField, type PostFile } from "./files";
  import SourcePosts from "./SourcePosts.svelte";

  /**
   * One post's files and the builds they might show. A file can show several builds, so each
   * build has its own box to tick. Files left alone stay in the queue.
   *
   * Hydrated, one file shows at a time and its boxes head the builds' columns. Without
   * JavaScript every file is listed, and each column has a box for each of them.
   *
   * Splitting a build adds a column for the new one, a copy until its draft is finished. Without
   * JavaScript the split opens that draft straight away, without files.
   */
  type Props = {
    sources: IssueSource[];
    files: PostFile[];
    builds: BuildDetail[];
    /** The ID a split's draft will have, so that saving twice makes one. */
    draft: string;
    /** What a refused save had chosen, by field. */
    chosen?: Record<string, string[]>;
  };
  let { sources, files, builds, draft, chosen = {} }: Props = $props();

  /** Why a file can't be put on a build. The preview explains one of an unsupported kind. */
  const BLOCKED: Partial<Record<PostFile["state"], () => string>> = {
    processing: m.filesProcessing,
    failed: m.filesFailed,
    too_large: m.filesTooLarge,
  };

  let hydrated = $state(false);
  onMount(() => (hydrated = true));
  let active = $state(0);
  const choices = $state(
    untrack(() =>
      Object.fromEntries(
        files.map(({ identity, candidates }) => [
          identity,
          {
            builds: (chosen[fileField(identity)] ?? [])
              .map(Number)
              .filter((id) => id === NEW_BUILD || candidates.includes(id)),
            reason: chosen[reasonField(identity)]?.[0] ?? "",
          },
        ]),
      ),
    ),
  );
  let splitFrom = $state(untrack(() => Number(chosen.split?.[0] ?? 0)));
  const original = $derived(builds.find(({ id }) => id === splitFrom));
  // The new build sits beside the one it copies, so it is in view when the columns scroll.
  const columns = $derived(
    builds.flatMap((build) => [
      { id: String(build.id), label: buildTitle(build) },
      ...(build === original ? [{ id: String(NEW_BUILD), label: m.filesNewBuild() }] : []),
    ]),
  );
  function cancelSplit() {
    splitFrom = 0;
    for (const { identity } of files) toggle(identity, NEW_BUILD, false);
  }
  const file = $derived(files[active]);
  const place = (identity: string): string => {
    const choice = choices[identity];
    if (choice === undefined) return "";
    const [first, ...more] = choice.builds;
    if (first !== undefined && more.length > 0) return m.filesOnBuilds({ count: more.length + 1 });
    if (first !== undefined) return first === NEW_BUILD ? m.filesNewBuild() : `#${String(first)}`;
    return choice.reason === "" ? m.filesUnsorted() : m.filesDismissed();
  };
  const left = $derived(
    files.filter(({ identity }) => {
      const choice = choices[identity];
      return choice?.builds.length === 0 && choice.reason === "";
    }).length,
  );
  function toggle(identity: string, build: number, on: boolean) {
    const choice = choices[identity];
    if (choice === undefined) return;
    choice.builds = on ? [...choice.builds, build] : choice.builds.filter((id) => id !== build);
    if (on) choice.reason = "";
  }
</script>

<form method="post" id="files">
  <Layout pattern="panes" align="start" gap="lg">
    {#each builds as build (build.id)}
      <input type="hidden" name="build" value={`${String(build.id)}:${String(build.revision)}`} />
    {/each}
    {#if original}
      <input type="hidden" name="split" value={original.id} />
      <input type="hidden" name="draft" value={draft} />
    {/if}
    <Card>
      <Layout pattern="stack" gap="md">
        <SourcePosts {sources} />
        {#each files as item, index (item.identity)}
          <div class={[index !== active && "not-noscript:hidden"]}>
            <Layout pattern="stack" gap="2xs">
              <!-- Mounting only the shown file keeps a post of videos from loading them all. -->
              {#if !hydrated || index === active}<FilePreview
                  src={item.src}
                  name={item.filename}
                  mime={item.mime}
                />{/if}
              {#if item.state in BLOCKED}<Notice
                  tone={item.state === "processing" ? "info" : "warning"}
                  >{BLOCKED[item.state]?.()}</Notice
                >{/if}
              <Text size="sm" tone="muted"
                >{m.filesNamed({ number: index + 1, name: item.filename })}</Text
              >
            </Layout>
          </div>
        {/each}
        {#if files.length > 1}
          <div class="not-noscript:block noscript:hidden">
            <Layout pattern="cluster" gap="sm">
              {#each files as item, index (item.identity)}
                <Button
                  size="xs"
                  variant={index === active ? "secondary" : "quiet"}
                  aria-pressed={index === active}
                  onclick={() => (active = index)}
                >
                  {#if item.mime?.startsWith("image/")}<span class="w-12"
                      ><Image
                        src={item.src}
                        alt=""
                        width={96}
                        height={56}
                        fit="contain"
                        fallback="icon"
                        fallbackLabel={m.issueUnavailable()}
                      /></span
                    >{/if}
                  <span>{m.filesPlaced({ number: index + 1, place: place(item.identity) })}</span>
                </Button>
              {/each}
            </Layout>
          </div>
        {/if}
      </Layout>
    </Card>
    <Layout pattern="stack" gap="md">
      <Heading level={1} size="lg"
        >{hydrated && files.length > 1
          ? m.filesWhich({ number: active + 1 })
          : m.filesWhichAny()}</Heading
      >
      <CompareTable
        label={m.filesCompare()}
        {columns}
        rows={comparedFacts(
          builds.flatMap((build) => (build === original ? [build, build] : [build])),
        )}
        unknown={m.workspaceUnknown()}
      >
        {#snippet header(id)}
          {@const build = builds.find((item) => String(item.id) === id)}
          {#if build === undefined}
            <Layout pattern="stack" gap="2xs">
              {#each files as item, index (item.identity)}
                <div class={[index !== active && "hidden"]}>
                  <CheckField
                    name={fileField(item.identity)}
                    value={String(NEW_BUILD)}
                    label={m.filesNewBuild()}
                    disabled={item.state !== "ready"}
                    checked={choices[item.identity]?.builds.includes(NEW_BUILD) ?? false}
                    onchange={({ currentTarget }) =>
                      toggle(item.identity, NEW_BUILD, currentTarget.checked)}
                  />
                </div>
              {/each}
              <Text as="span" size="sm" tone="muted">{m.filesNewCopied({ id: splitFrom })}</Text>
            </Layout>
          {:else}
            <Layout pattern="stack" gap="2xs">
              {#each files as item, index (item.identity)}
                <div class={[index !== active && "not-noscript:hidden"]}>
                  <CheckField
                    name={fileField(item.identity)}
                    value={String(build.id)}
                    label={hydrated
                      ? buildTitle(build)
                      : m.filesOnBuild({ number: index + 1, build: buildTitle(build) })}
                    disabled={item.state !== "ready" || !item.candidates.includes(build.id)}
                    checked={choices[item.identity]?.builds.includes(build.id) ?? false}
                    onchange={({ currentTarget }) =>
                      toggle(item.identity, build.id, currentTarget.checked)}
                  />
                </div>
              {/each}
              <Text as="span" size="sm"
                ><Link
                  href={buildRoute({ id: build.id }).href()}
                  target="_blank"
                  rel="noopener noreferrer">#{build.id}</Link
                >
                · {m.filesMedia({ count: build.media.length })}</Text
              >
            </Layout>
          {/if}
        {/snippet}
        {#snippet footer(id)}
          {#if id === String(NEW_BUILD)}
            <Text as="span" size="sm"
              ><InlineButton type="button" onclick={cancelSplit}
                >{m.filesSplitCancel()}</InlineButton
              ></Text
            >
          {:else}
            <Layout pattern="stack" gap="2xs">
              {#if splitFrom === 0}<Text as="span" size="sm"
                  >{#if hydrated}<InlineButton
                      type="button"
                      onclick={() => (splitFrom = Number(id))}>{m.filesSplit()}</InlineButton
                    >{:else}<InlineButton type="submit" form={`split-${id}`}
                      >{m.filesSplit()}</InlineButton
                    >{/if}</Text
                >{/if}
              <Text as="span" size="sm"
                ><InlineButton
                  href={buildEditRoute({ id: Number(id) }).href()}
                  target="_blank"
                  rel="noopener noreferrer">{m.issueEdit()}</InlineButton
                ></Text
              >
            </Layout>
          {/if}
        {/snippet}
      </CompareTable>
      {#each files as item, index (item.identity)}
        {@const choice = choices[item.identity]}
        {#if choice}
          <div class={[index !== active && "not-noscript:hidden"]}>
            <SelectField
              name={reasonField(item.identity)}
              label={hydrated ? m.filesNone() : m.filesNoneOf({ number: index + 1 })}
              value={choice.reason}
              onchange={({ currentTarget }) => {
                choice.reason = currentTarget.value;
                if (choice.reason !== "") choice.builds = [];
              }}
              options={[
                { value: "", label: m.filesNoneUnset() },
                ...Object.entries(DISMISSALS).map(([value, label]) => ({ value, label: label() })),
              ]}
            />
          </div>
        {/if}
      {/each}
      <Layout pattern="cluster" gap="sm" align="end">
        <TextField
          form="add-build"
          name="target"
          size="sm"
          label={m.filesOther()}
          inputmode="numeric"
          pattern="[1-9][0-9]*"
          required
        />
        <Button type="submit" form="add-build" name="action" value="add" size="sm"
          >{m.filesAdd()}</Button
        >
      </Layout>
      <Layout pattern="cluster" gap="sm">
        <Button
          type="submit"
          disabled={hydrated && left === files.length && !original}
          name="action"
          value="save"
          variant="primary"
          size="sm">{m.workspaceSave()}</Button
        >
        {#if hydrated}<span role="status"
            ><Text as="span" size="sm" tone="muted"
              >{left === 0 ? m.filesAllSorted() : m.filesLeft({ count: left })}</Text
            ></span
          >{/if}
      </Layout>
    </Layout>
  </Layout>
</form>
{#each builds as build (build.id)}
  <form method="post" id={`split-${String(build.id)}`} target="_blank" hidden>
    <input type="hidden" name="action" value="split" />
    <input type="hidden" name="build_id" value={build.id} />
    <input type="hidden" name="revision" value={build.revision} />
    <input type="hidden" name="category" value={build.category} />
  </form>
{/each}
{#if file}
  <form method="post" id="add-build" hidden>
    <input type="hidden" name="attachment" value={file.identity} />
    <input type="hidden" name="source" value={`${String(file.build)}:${String(file.revision)}`} />
  </form>
{/if}
