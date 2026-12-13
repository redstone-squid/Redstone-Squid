<script lang="ts">
  import BuildLabel from "./BuildLabel.svelte";
  import type { Snippet } from "svelte";
  import type { PublicBuildSummary } from "@/generated/types.gen";
  import { timeUnit } from "@/locales/durations";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Heading from "@/ui/content/Heading.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import StatGroup from "@/ui/data/StatGroup.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import BuildPreview from "./BuildPreview.svelte";
  import CreatorLinks from "./CreatorLinks.svelte";
  import { buildHref, buildSize, timing, type Measurement } from "./presentation";

  /**
   * One build shown large: a record's only holder, or a build picked for the home page.
   * `featureLabel` says why it is featured, such as "Record holder". `measurements` are the
   * numbers it is featured for, shown large; `since` is when it took the record. `media`
   * replaces the preview, such as with a hydrated gallery. Without either the text stands
   * alone rather than beside an empty frame.
   */
  type Props = {
    build: PublicBuildSummary;
    featureLabel?: string;
    measurements?: Measurement[];
    since?: string | null;
    media?: Snippet;
  };
  let { build, featureLabel, measurements = [], since = null, media }: Props = $props();
  const unit = $derived(timeUnit([build.opening_time, build.closing_time]));
</script>

<article class="@container">
  <Layout
    pattern="grid"
    class={build.preview === null && !media ? undefined : "@2xl:grid-cols-2"}
    min="card-wide"
    align="center"
    gap="lg"
  >
    {#if media}
      <div class="min-w-0">{@render media()}</div>
    {:else if build.preview !== null}
      <BuildPreview {build} priority class="rounded-md border border-line" />
    {/if}
    <Layout pattern="stack" gap="md">
      <Layout pattern="stack" gap="xs">
        <Heading level={2}>
          <Link href={buildHref(build.id)} variant="standalone"><BuildLabel {build} /></Link>
        </Heading>
        {#if featureLabel}<Text size="sm" tone="muted">{featureLabel}</Text>{/if}
        {#if build.creators.length > 0}<CreatorLinks creators={build.creators} />{/if}
      </Layout>
      {#if measurements.length > 0}
        <StatGroup layout="inline" size="lg" lead items={measurements} />
      {/if}
      <DescriptionList
        layout="inline"
        size="sm"
        items={[
          { term: m.buildDimensions(), value: buildSize(build.dimensions), numeric: true },
          { term: m.buildOpening(), value: timing(build.opening_time, unit), numeric: true },
          { term: m.buildClosing(), value: timing(build.closing_time, unit), numeric: true },
        ]}
      />
      {#if since !== null}
        <Text size="sm" tone="muted">{m.recordSince({ date: since })}</Text>
      {/if}
      <!-- The linked title is easy to miss beside a gallery, whose images open a lightbox. -->
      <div><Button href={buildHref(build.id)} variant="primary">{m.buildView()}</Button></div>
    </Layout>
  </Layout>
</article>
