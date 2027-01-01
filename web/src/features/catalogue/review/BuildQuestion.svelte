<script lang="ts">
  import { buildTitle } from "@/features/catalogue/builds/presentation";
  import type { BuildDetail, CatalogueIssue, MissingDoorFact } from "@/generated/types.gen";
  import * as m from "@/locales/messages-workspace.gen";
  import { buildEditRoute, buildRoute } from "@/navigation/builds";
  import { mergeReviewRoute } from "@/navigation/review";
  import Button from "@/ui/actions/Button.svelte";
  import InlineButton from "@/ui/actions/InlineButton.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Card from "@/ui/data/Card.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import { comparedFacts } from "./compared-facts";
  import { measuredRows } from "./corrections";
  import FilePreview from "./FilePreview.svelte";
  import MeasurementFields from "./MeasurementFields.svelte";
  import SourcePosts from "./SourcePosts.svelte";

  /**
   * One build with what its post left unclear, beside the post and the build's media. Saving
   * settles every question about the build. A door that only lacks the sizes it supports has
   * `needs` instead, which take the full editor.
   */
  type Props = {
    build: BuildDetail;
    issue: CatalogueIssue | null;
    needs: MissingDoorFact[];
    /** What a refused save had entered. */
    values?: Record<string, string>;
    canMerge: boolean;
  };
  let { build, issue, needs, values, canMerge }: Props = $props();
  const rows = $derived(measuredRows(build));
  const measured = $derived(new Set(rows.map(({ label }) => label)));
  // The media of an import can name a Discord address that has expired.
  const media = $derived(
    issue
      ? [
          ...issue.images.map((src) => ({ src, mime: "image/" })),
          ...issue.videos.map((src) => ({ src, mime: "video/" })),
        ]
      : build.media.map(({ url, medium_url, kind }) => ({
          src: medium_url ?? url,
          mime: `${kind}/`,
        })),
  );
  const missing = {
    tile: m.doorNeedTile,
    opening: m.doorNeedOpening,
    volume: m.doorNeedVolume,
    limits: m.doorNeedLimits,
  } satisfies Record<MissingDoorFact, () => string>;
  const facts = $derived(
    comparedFacts([build]).flatMap(({ label, values: [value] }) =>
      value == null || measured.has(label) ? [] : [{ term: label, value }],
    ),
  );
</script>

<Layout pattern="panes" align="start" gap="lg">
  <Card>
    <Layout pattern="stack" gap="md">
      <SourcePosts
        sources={issue?.sources ??
          (build.original_message_url == null
            ? []
            : [{ link: build.original_message_url, content: null }])}
      />
      {#each media as { src, mime } (src)}<FilePreview
          {src}
          {mime}
          name={buildTitle(build)}
        />{/each}
    </Layout>
  </Card>
  <Layout pattern="stack" gap="md">
    <PageHeader title={buildTitle(build)}>
      {#snippet meta()}
        <Text as="span" size="sm"
          ><InlineButton
            href={buildRoute({ id: build.id }).href()}
            target="_blank"
            rel="noopener noreferrer">#{build.id}</InlineButton
          ></Text
        >
      {/snippet}
    </PageHeader>
    {#each issue?.notes ?? [] as note, index (index)}<Notice tone="warning">{note}</Notice>{/each}
    {#each issue?.questions ?? [] as { question, excerpt }, index (index)}
      <Notice tone="warning">
        <Layout pattern="stack" gap="xs">
          <Text>{question}</Text>
          {#if excerpt}<Text size="sm">{m.questionsExcerpt({ text: excerpt })}</Text>{/if}
        </Layout>
      </Notice>
    {/each}
    {#if issue?.conflict}<Notice tone="warning">{m.issueConflict()}</Notice>{/if}
    {#if needs.length > 0}
      <Notice tone="warning"
        >{m.questionsNeeds({ facts: needs.map((need) => missing[need]()).join(", ") })}</Notice
      >
    {/if}
    {#if issue}
      <form method="post">
        <input type="hidden" name="build_id" value={build.id} />
        <input type="hidden" name="revision" value={build.revision} />
        <Layout pattern="stack" gap="md">
          {#if rows.length > 0}<MeasurementFields {rows} {values} />
          {:else}<Text size="sm" tone="muted">{m.submissionMeasurementsScaled()}</Text>{/if}
          <Layout pattern="cluster" gap="md">
            <Button type="submit" name="action" value="answer" variant="primary" size="sm"
              >{m.workspaceSave()}</Button
            >
            {#if issue.notes.length + issue.questions.length > 0}<Text as="span" size="sm"
                ><InlineButton type="submit" name="action" value="unclear"
                  >{m.questionsUnclear()}</InlineButton
                ></Text
              >{/if}
          </Layout>
        </Layout>
      </form>
    {/if}
    <DescriptionList items={facts} layout="inline" size="sm" />
    <Layout pattern="cluster" gap="md" align="end">
      <Text as="span" size="sm"
        ><InlineButton href={buildEditRoute({ id: build.id }).href()} data-hotkey="e"
          >{m.submissionEditAll()}</InlineButton
        ></Text
      >
      <form method="post" target="_blank">
        <input type="hidden" name="build_id" value={build.id} />
        <input type="hidden" name="revision" value={build.revision} />
        <input type="hidden" name="category" value={build.category} />
        <Text as="span" size="sm"
          ><InlineButton type="submit" name="action" value="split">{m.filesSplit()}</InlineButton
          ></Text
        >
      </form>
    </Layout>
    {#if canMerge}
      <form method="get" action={mergeReviewRoute.href()}>
        <input type="hidden" name="build" value={build.id} />
        <input type="hidden" name="from" value="questions" />
        <Layout pattern="cluster" gap="sm" align="end">
          <TextField
            name="other"
            size="sm"
            label={m.questionsDuplicate()}
            inputmode="numeric"
            pattern="[1-9][0-9]*"
            required
          />
          <Button type="submit" size="sm">{m.issueCompare()}</Button>
        </Layout>
      </form>
    {/if}
  </Layout>
</Layout>
