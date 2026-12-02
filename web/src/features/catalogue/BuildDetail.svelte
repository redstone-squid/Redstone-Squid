<script lang="ts">
  import BuildLabel from "./BuildLabel.svelte";
  import Pencil from "@lucide/svelte/icons/pencil";
  import { groupBy } from "es-toolkit";
  import type { Snippet } from "svelte";
  import type { BuildDetail, CreditRole, VersionCompatibility } from "@/generated/types.gen";
  import { timeUnit } from "@/locales/durations";
  import { formatList } from "@/locales/format";
  import { localizePath } from "@/locales/locale";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import DiscordLogo from "@/ui/content/DiscordLogo.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import StatGroup from "@/ui/data/StatGroup.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Chip from "@/ui/feedback/Chip.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BuildMedia from "./BuildMedia.svelte";
  import CreatorLinks from "./CreatorLinks.svelte";
  import RecordRow from "./RecordRow.svelte";
  import {
    buildSize,
    buildVolume,
    categoryLabel,
    creditRoleLabel,
    galleryItem,
    timing,
  } from "./presentation";

  /**
   * A build's page: its media, headline timings and size, the records it holds and held,
   * its specifications, credits, downloads, and the server that sponsors it. The page passes
   * `media`, a hydrated `BuildMedia`, so only the gallery ships JavaScript. The edit form posts
   * to `/drafts`.
   */
  type Props = { build: BuildDetail; media?: Snippet };
  let { build, media }: Props = $props();
  const subtitle = $derived(build.catalogue_name.formal.second_line);
  const details = $derived(build.details);
  const timings = $derived.by(() => {
    const items = [
      { label: m.buildOpening(), value: build.opening_time },
      { label: m.buildClosing(), value: build.closing_time },
    ];
    if ("visible_opening_time" in details) {
      items.push(
        { label: m.buildVisibleOpening(), value: details.visible_opening_time },
        { label: m.buildVisibleClosing(), value: details.visible_closing_time },
      );
    }
    if ("extension_time" in details) {
      items.push(
        { label: m.buildExtension(), value: details.extension_time },
        { label: m.buildRetraction(), value: details.retraction_time },
      );
    }
    const unit = timeUnit(items.map((item) => item.value));
    return items
      .filter((item) => item.value !== null)
      .map((item) => ({ label: item.label, value: timing(item.value, unit) }));
  });
  const parameterization = $derived(
    "parameterization" in details ? details.parameterization : null,
  );
  const branches = $derived(parameterization?.branches ?? []);
  const volume = $derived(buildVolume(build.dimensions));
  const headline = $derived([
    ...timings,
    ...(!parameterization || Object.values(build.dimensions).some((axis) => axis !== null)
      ? [
          {
            label: parameterization ? m.buildSampleDimensions() : m.buildDimensions(),
            value: buildSize(build.dimensions),
          },
        ]
      : []),
    ...(volume === null
      ? []
      : [
          {
            label: parameterization ? m.buildSampleVolume() : m.catalogueVolume(),
            value: m.buildBlocks({ count: volume }),
          },
        ]),
  ]);
  const compatibility = $derived(build.compatibility_evidence ?? []);
  const specifications = $derived([
    ...("door_dimensions" in details
      ? [{ term: m.buildDoorSize(), value: buildSize(details.door_dimensions), numeric: true }]
      : []),
    ...("extension_length" in details && details.extension_length !== null
      ? [{ term: m.buildExtensionLength(), value: String(details.extension_length), numeric: true }]
      : []),
    ...("extender_type" in details && details.extender_type !== null
      ? [{ term: m.buildExtenderType(), value: details.extender_type }]
      : []),
    ...("orientation" in details && details.orientation !== null
      ? [{ term: m.buildOrientation(), value: details.orientation }]
      : []),
    ...("patterns" in details && details.patterns.length > 0
      ? [{ term: m.buildPatterns(), value: formatList(details.patterns) }]
      : []),
    ...(build.version_spec !== null || (compatibility.length === 0 && build.versions.length > 0)
      ? [{ term: m.recordVersionScope(), value: build.version_spec ?? formatList(build.versions) }]
      : []),
    // Plain creators are already named under the title; other roles are listed here.
    ...Object.entries(groupBy(build.credits ?? [], (credit) => credit.role))
      .filter(([role]) => role !== "creator")
      .map(([role, credits]) => ({
        term: creditRoleLabel(role as CreditRole),
        value: formatList(credits.map((credit) => credit.name)),
      })),
    ...[
      {
        term: m.buildWiringPlacementRestrictions(),
        values: build.restrictions.wiring_placement_restrictions,
      },
      { term: m.buildAnimationRestrictions(), values: build.restrictions.animated_restrictions },
      { term: m.buildComponentRestrictions(), values: build.restrictions.component_restrictions },
      {
        term: m.buildMiscellaneousRestrictions(),
        values: build.restrictions.miscellaneous_restrictions,
      },
    ].flatMap(({ term, values }) =>
      values !== undefined && values.length > 0 ? [{ term, value: formatList(values) }] : [],
    ),
  ]);
  function compatibilityNote(item: VersionCompatibility): string {
    let explanation: string;
    switch (item.origin) {
      case "assumed": {
        explanation = m.buildCompatibilityAssumed({ version: item.basis_version ?? item.version });
        break;
      }
      case "attested": {
        explanation = m.buildCompatibilityAttested();
        break;
      }
      case "incompatible": {
        explanation = m.buildCompatibilityIncompatible();
        break;
      }
      case "submission_date": {
        explanation = m.buildCompatibilitySubmissionDate();
        break;
      }
      default: {
        explanation = m.buildCompatibilityPreviouslyListed();
      }
    }
    return formatList([
      explanation,
      ...(item.server_key != null
        ? [
            item.server_only
              ? m.buildCompatibilityServerOnly({ server: item.server_key })
              : m.buildCompatibilityServer({ server: item.server_key }),
          ]
        : []),
      ...(item.reported_by != null ? [m.buildCompatibilityBy({ name: item.reported_by })] : []),
      ...(item.reported_at != null ? [m.catalogueDate({ date: item.reported_at })] : []),
    ]);
  }

  const records = $derived([
    ...(build.records_held ?? []).map((record) => ({ record, former: false })),
    ...(build.records_former ?? []).map((record) => ({ record, former: true })),
  ]);
  // Links are untrusted input: only HTTPS ones are offered, named by their file.
  const external = (url: string) =>
    URL.canParse(url) && url.startsWith("https://") ? [new URL(url)] : [];
  const downloads = $derived(
    [...build.links.world_downloads, ...build.links.schematics].flatMap(external),
  );
  // Videos the gallery cannot play stay links.
  const videos = $derived(
    build.media
      .filter((media) => media.kind === "video" && galleryItem(media) === null)
      .flatMap((media) => external(media.url)),
  );
  const fileName = (url: URL) => {
    const name = url.pathname.split("/").at(-1) ?? "";
    return name === "" ? url.host : name;
  };
  const website = $derived(external(build.sponsor?.website_url ?? "")[0]);
  const history = $derived([
    ...(build.submitted_at != null
      ? [{ term: m.buildSubmitted(), value: m.catalogueDate({ date: build.submitted_at }) }]
      : []),
    ...(build.approved_at != null
      ? [{ term: m.buildApproved(), value: m.catalogueDate({ date: build.approved_at }) }]
      : []),
    ...(build.last_edited
      ? [{ term: m.buildLastEdited(), value: m.catalogueDate({ date: build.last_edited.at }) }]
      : []),
  ]);
</script>

<Layout pattern="stack" gap="xl">
  <PageHeader description={subtitle ?? undefined}>
    {#snippet title()}<BuildLabel {build} formal />{/snippet}
    {#snippet meta()}
      {#if build.author_name}<Text as="span" size="sm">{build.author_name}</Text>{/if}
      <Text as="span" size="sm" tone="muted">{categoryLabel(build.category)}</Text>
      {#if (build.records_held ?? []).length > 0}
        <Badge tone="success"
          >{m.buildRecordCount({ count: (build.records_held ?? []).length })}</Badge
        >
      {/if}
    {/snippet}
    {#snippet actions()}
      {#if build.original_message_url}
        <Button href={build.original_message_url} variant="discord" icon={DiscordLogo}>
          {m.buildOriginalMessage()}
        </Button>
      {/if}
      {#if build.viewer && build.viewer.edit_mode !== "unavailable"}
        <form method="post" action={localizePath("/drafts")}>
          <input type="hidden" name="source_build_id" value={build.id} />
          <input type="hidden" name="category" value={build.category.toLowerCase()} />
          <Button type="submit" icon={Pencil}>
            {build.viewer.edit_mode === "propose" ? m.submissionEdit() : m.submissionEditBuild()}
          </Button>
        </form>
      {/if}
    {/snippet}
  </PageHeader>
  {#if build.creators.length > 0}<CreatorLinks creators={build.creators} />{/if}
  <Layout pattern="grid" min="card-wide" gap="xl" class="@container">
    <div class="min-w-0">
      {#if media}
        {@render media()}
      {:else}
        <BuildMedia {build} />
      {/if}
    </div>
    <Layout pattern="stack" gap="lg">
      <StatGroup layout="inline" items={headline} />
      {#each branches as branch, index (index)}
        {@const axes = [branch.opening_width, branch.opening_height, branch.opening_depth]}
        {@const hasOpening = axes.some((axis) => axis != null)}
        {#if hasOpening || branch.build_dimensions != null || branch.volume != null}
          <Layout pattern="stack" gap="xs">
            {#if branch.label != null || branches.length > 1}
              <Text weight="semibold"
                >{branch.label ?? m.buildConfiguration({ number: index + 1 })}</Text
              >
            {/if}
            {#if branch.domain}<Text size="sm">{branch.domain}</Text>{/if}
            <StatGroup
              layout="inline"
              items={[
                ...(hasOpening
                  ? [
                      {
                        label: m.buildOpeningFormulas(),
                        value: axes
                          .slice(
                            0,
                            branch.opening_depth == null || branch.opening_depth === "1" ? 2 : 3,
                          )
                          .map((axis) => axis ?? "?")
                          .join(" × "),
                      },
                    ]
                  : []),
                ...(branch.build_dimensions
                  ? [{ label: m.buildDimensions(), value: buildSize(branch.build_dimensions) }]
                  : []),
                ...(branch.volume != null
                  ? [{ label: m.buildReportedVolume(), value: branch.volume }]
                  : []),
              ]}
            />
          </Layout>
        {/if}
      {/each}
      {#if parameterization?.raw_description != null && !branches.some((branch) => branch.opening_width != null || branch.opening_height != null || branch.opening_depth != null)}
        <DescriptionList
          items={[{ term: m.buildOpeningFormulas(), value: parameterization.raw_description }]}
        />
      {/if}
      {#each parameterization?.parameters ?? [] as parameter (parameter.name)}
        {#if parameter.meaning}<Text size="sm">{parameter.name} = {parameter.meaning}</Text>{/if}
      {/each}
      {#if build.description}<Text>{build.description}</Text>{/if}
      {#if build.tags.length > 0}
        <Layout as="ul" pattern="cluster" gap="xs" aria-label={m.buildTags()}>
          {#each build.tags as tag (tag.key)}
            <li>
              <Chip size="sm">
                {tag.value === null || typeof tag.value === "boolean"
                  ? tag.name
                  : m.buildTagValue({
                      name: tag.name,
                      value: tag.unit === null ? tag.value : `${tag.value} ${tag.unit}`,
                    })}
              </Chip>
            </li>
          {/each}
        </Layout>
      {/if}
    </Layout>
  </Layout>
  {#if records.length > 0}
    <Section title={m.buildRecords()}>
      <List>
        {#each records as { record, former } (record.record_id)}
          <RecordRow {record} {former} />
        {/each}
      </List>
    </Section>
  {/if}
  {#if specifications.length > 0 || compatibility.length > 0}
    <Section title={m.buildSpecifications()}>
      {#if specifications.length > 0}
        <DescriptionList layout="grid" items={specifications} />
      {/if}
      {#if compatibility.length > 0}
        <Disclosure summary={m.buildCompatibilityEvidence()}>
          <List>
            {#each compatibility as item (`${item.version}:${item.origin}:${item.server_key ?? ""}`)}
              <ListItem
                title={item.version}
                description={compatibilityNote(item)}
                density="compact"
              />
            {/each}
          </List>
        </Disclosure>
      {/if}
    </Section>
  {/if}
  {#if downloads.length > 0 || videos.length > 0}
    <Section title={m.buildDownloads()}>
      <List>
        {#each downloads as url (url.href)}
          <ListItem
            title={fileName(url)}
            href={url.href}
            description={url.host}
            density="compact"
          />
        {/each}
        {#each videos as url (url.href)}
          <ListItem
            title={m.buildVideo()}
            href={url.href}
            description={url.host}
            density="compact"
          />
        {/each}
      </List>
    </Section>
  {/if}
  {#if build.sponsor}
    <Section title={m.buildSponsor()} surface>
      <Layout pattern="stack" gap="xs">
        <Text weight="semibold">{build.sponsor.display_name ?? build.sponsor.address ?? ""}</Text>
        {#if build.sponsor.address}<Text size="sm" tone="muted">{build.sponsor.address}</Text>{/if}
        {#if build.sponsor.description}<Text size="sm">{build.sponsor.description}</Text>{/if}
        {#if website}
          <Link href={website.href} variant="standalone" externalLabel={m.catalogueExternal()}>
            {website.host}
          </Link>
        {/if}
      </Layout>
    </Section>
  {/if}
  {#if history.length > 0}
    <DescriptionList layout="inline" size="sm" items={history} />
  {/if}
</Layout>
