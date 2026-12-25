<script lang="ts">
  import ArrowLeft from "@lucide/svelte/icons/arrow-left";
  import { groupBy } from "es-toolkit";
  import type { RecordEditionReleases } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { editionLabel, releaseNumber } from "@/features/catalogue/releases";
  import { readRecordsState, recordReleaseChoices, scopeHref } from "./records-route";

  /**
   * Every release an edition's catalogue lists, newest first under its minor version, for the
   * version picker without JavaScript. `url` carries the listing's query, so each release
   * lists the same records and the current one is marked.
   */
  type Props = { url: URL; releases: RecordEditionReleases };
  let { url, releases }: Props = $props();
  const edition = $derived(releases.edition);

  const scope = $derived(readRecordsState(edition, url.searchParams).scope);
  // The API lists releases newest first, so the groups come out newest first too.
  const groups = $derived(
    Object.entries(
      groupBy(
        recordReleaseChoices(url, releases),
        ({ release }) =>
          `${(release.label ?? "") !== "" ? "Beta " : ""}${release.major}.${release.minor}`,
      ),
    ),
  );
</script>

<Layout pattern="stack" gap="lg">
  <PageHeader
    title={m.recordsReleasesTitle({ edition: editionLabel(edition) })}
    description={m.recordsReleasesDescription()}
  >
    {#snippet actions()}
      <Button href={scopeHref(url, edition, scope)} icon={ArrowLeft} size="sm"
        >{m.recordsReleasesBack()}</Button
      >
    {/snippet}
  </PageHeader>
  {#each groups as [minor, members] (minor)}
    <Section title={minor}>
      <Layout pattern="cluster" gap="md">
        {#each members as { release, href } (release.version_id)}
          {@const key = String(release.version_id)}
          <Link variant="standalone" {href} current={key === scope}>{releaseNumber(release)}</Link>
        {/each}
      </Layout>
    </Section>
  {/each}
</Layout>
