<script lang="ts">
  import { groupBy } from "es-toolkit";
  import type { BuildDetail, CreditRole } from "@/generated/types.gen";
  import { formatFileSize, formatList, formatPartialDate } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import { launchHeading, launchSteps } from "@/locales/launches";
  import { movementText } from "@/locales/movements";
  import { creditRoleLabel, schematicLicenseLabel } from "@/locales/vocabulary.gen";
  import BulletList from "@/ui/content/BulletList.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import FileRow from "@/ui/data/FileRow.svelte";
  import List from "@/ui/data/List.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { buildSize } from "./presentation";
  import { galleryItem } from "./media";
  import { tagListParts } from "@/features/catalogue/links";

  /**
   * A build's specifications (a door of one size's doorway, patterns, completion, credits beyond its creators,
   * restrictions), how to start a flying machine, and its downloads, each a section shown only when it has something.
   * `schematicUrl` is the absolute address of the build's schematic, if people may download it.
   */
  let { build, schematicUrl }: { build: BuildDetail; schematicUrl?: string } = $props();
  const schematic = $derived(build.schematics?.primary);
  const details = $derived(build.details);
  const starts = $derived(build.schematics?.starts ?? []);

  const modes = $derived("modes" in details ? details.modes : []);

  const tagList = (names: string[], kind: "pattern" | "restriction") =>
    tagListParts(
      names,
      build.tag_links?.filter((link) => link.kind === kind),
    );
  // A date reads as precisely as it was given; older free-text notes read as written.
  function completed(when: string, evidence: string | null | undefined): string {
    const date = formatPartialDate(when) ?? when;
    return evidence != null && evidence !== ""
      ? m.buildCompletedEvidence({ date, evidence })
      : date;
  }

  const specifications = $derived([
    ...("door_dimensions" in details && !("form" in details && details.form.kind !== "fixed")
      ? [{ term: m.buildDoorSize(), value: buildSize(details.door_dimensions), numeric: true }]
      : []),
    ...(modes.length > 1
      ? modes.map((mode, index) => ({
          term: m.draftMovementRow({ n: index + 1 }),
          value: movementText(mode),
          numeric: true,
        }))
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
      ? [{ term: m.buildPatterns(), value: tagList(details.patterns, "pattern") }]
      : []),
    ...(build.completed != null && build.completed !== ""
      ? [{ term: m.buildCompleted(), value: completed(build.completed, build.completion_evidence) }]
      : []),
    // Creators are already named beside the build; other roles, and creators' own words for
    // their part, are listed here.
    ...Object.entries(
      groupBy(
        (build.credits ?? []).filter(
          (credit) => credit.role !== "creator" || credit.display_role != null,
        ),
        (credit) => credit.role,
      ),
    ).map(([role, credits]) => ({
      term: creditRoleLabel(role as CreditRole),
      value: formatList(
        credits.map((credit) =>
          credit.display_role == null
            ? credit.name
            : m.buildCreditPart({ name: credit.name, part: credit.display_role }),
        ),
      ),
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
      values !== undefined && values.length > 0
        ? [{ term, value: tagList(values, "restriction") }]
        : [],
    ),
    ...(build.catalogue_entries ?? []).map(({ label, reference, url }) => ({
      term: label,
      value: [{ text: reference, href: url, externalLabel: m.catalogueExternal() }],
    })),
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
</script>

{#if specifications.length > 0}
  <Section title={m.buildSpecifications()}>
    <DescriptionList layout="grid" items={specifications} />
  </Section>
{/if}
{#if starts.length > 0}
  <Section title={m.buildLaunchTitle()} description={m.buildLaunchHint()}>
    {#each starts as start, index (index)}
      {@const steps = launchSteps(start.launch)}
      <Layout pattern="stack" gap="2xs">
        {#if starts.length > 1}
          <Text weight="semibold">{launchHeading(start) ?? m.buildLaunchWay({ n: index + 1 })}</Text
          >
        {/if}
        {#if steps.length === 1}
          <Text size="sm">{steps[0]}</Text>
        {:else}
          <BulletList ordered items={steps} />
        {/if}
      </Layout>
    {/each}
  </Section>
{/if}
{#if schematic != null || downloads.length > 0 || videos.length > 0}
  <Section title={m.buildDownloads()}>
    <List>
      {#if schematic != null}
        <FileRow name={m.buildSchematicFile({ format: schematic.format })} href={schematicUrl}>
          {#snippet meta()}
            <span>{formatFileSize(schematic.byte_size)}</span>
            {#if schematic.license === null}
              {m.buildSchematicViewOnly()}
            {:else if schematic.license_url === null}
              {schematicLicenseLabel(schematic.license)}
            {:else}
              <Link href={schematic.license_url} externalLabel={m.catalogueExternal()}
                >{schematicLicenseLabel(schematic.license)}</Link
              >
            {/if}
          {/snippet}
        </FileRow>
      {/if}
      {#each downloads as url (url.href)}
        <FileRow name={fileName(url)} href={url.href}>
          {#snippet meta()}{url.host}{/snippet}
        </FileRow>
      {/each}
      {#each videos as url (url.href)}
        <FileRow name={m.buildVideo()} href={url.href} kind="video">
          {#snippet meta()}{url.host}{/snippet}
        </FileRow>
      {/each}
    </List>
  </Section>
{/if}
