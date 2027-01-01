<script lang="ts">
  import type { Snippet } from "svelte";
  import type { BuildDetail } from "@/generated/types.gen";
  import { durationText, timeUnit } from "@/locales/durations";
  import { formatNumber } from "@/locales/format";
  import { getLocale } from "@/locales/locale";
  import * as m from "@/locales/messages.gen";
  import { speedText, stepText } from "@/locales/movements";
  import { recordFactLabel } from "@/locales/vocabulary.gen";
  import Text from "@/ui/content/Text.svelte";
  import StatGroup from "@/ui/data/StatGroup.svelte";
  import Chip from "@/ui/feedback/Chip.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import BuildMedia from "./BuildMedia.svelte";
  import { exampleCaption } from "./door-sizes";
  import SupportedSizes from "./SupportedSizes.svelte";
  import { buildSize, buildVolume, catalogueVolume, openingFormula } from "./presentation";
  import { measurement, timing, type Measurement } from "@/features/catalogue/measurements";
  import { officialTagLink } from "@/features/catalogue/links";

  /**
   * A build's media beside its timings, size, configurations, description and tags. `media`
   * replaces the static gallery, such as with a hydrated one. `intro` heads the text column and
   * `children` end it.
   * `measurements` are the numbers a record is decided by: they lead, large, and the build's
   * other figures shrink beneath them. A door of more than one size says what it supports first,
   * and its own measurements come last, as an example's. A leading volume names the dimensions it comes from,
   * and a leading time its simulated value.
   */
  type Props = {
    build: BuildDetail;
    media?: Snippet;
    intro?: Snippet;
    measurements?: Measurement[];
    /** Replaces the plain sizes of an expandable door, such as with hydrated ones. */
    sizes?: Snippet;
    children?: Snippet;
  };
  let { build, media, intro, measurements = [], sizes, children }: Props = $props();
  const details = $derived(build.details);
  // Keys match record metric keys, so a record's measurement replaces the build's own.
  const timings = $derived.by(() => {
    const simulated: Record<string, number | null | undefined> = {
      opening_time: build.schematics?.door_cycle?.opening_time,
      closing_time: build.schematics?.door_cycle?.closing_time,
    };
    const items = [
      {
        key: "opening_time",
        label: m.buildOpening(),
        value: build.opening_time,
        approximate: build.opening_time_approximate,
      },
      {
        key: "closing_time",
        label: m.buildClosing(),
        value: build.closing_time,
        approximate: build.closing_time_approximate,
      },
    ];
    if ("visible_opening_time" in details) {
      items.push(
        {
          key: "visible_opening_time",
          label: m.buildVisibleOpening(),
          value: details.visible_opening_time,
          approximate: details.visible_opening_time_approximate,
        },
        {
          key: "visible_closing_time",
          label: m.buildVisibleClosing(),
          value: details.visible_closing_time,
          approximate: details.visible_closing_time_approximate,
        },
        {
          key: "opening_reset_time",
          label: m.buildOpeningReset(),
          value: details.opening_reset_time ?? null,
          approximate: details.opening_reset_time_approximate,
        },
        {
          key: "closing_reset_time",
          label: m.buildClosingReset(),
          value: details.closing_reset_time ?? null,
          approximate: details.closing_reset_time_approximate,
        },
      );
    }
    if ("extension_time" in details) {
      items.push(
        {
          key: "extension_time",
          label: m.buildExtension(),
          value: details.extension_time,
          approximate: details.extension_time_approximate,
        },
        {
          key: "retraction_time",
          label: m.buildRetraction(),
          value: details.retraction_time,
          approximate: details.retraction_time_approximate,
        },
        {
          key: "extension_reset_time",
          label: recordFactLabel("extension_reset"),
          value: details.extension_reset_time,
          approximate: details.extension_reset_time_approximate,
        },
        {
          key: "retraction_reset_time",
          label: recordFactLabel("retraction_reset"),
          value: details.retraction_reset_time,
          approximate: details.retraction_reset_time_approximate,
        },
      );
    }
    const unit = timeUnit(items.map((item) => item.value ?? simulated[item.key] ?? null));
    return items
      .filter((item) => item.value !== null || simulated[item.key] != null)
      .map((item) => {
        const evidence = simulated[item.key];
        return {
          key: item.key,
          label: item.label,
          value: timing(item.value, unit, item.approximate),
          hint:
            evidence == null
              ? undefined
              : m.buildSimulatedTiming({ value: durationText(evidence, unit) }),
        };
      });
  });
  const form = $derived("form" in details ? details.form : null);
  // Any other door's own numbers are those of one example.
  const sample = $derived(form !== null && form.kind !== "fixed");
  const formulas = $derived(form?.kind === "expandable" ? form.formulas : null);
  const branches = $derived(formulas?.branches ?? []);
  const tile = $derived(form?.kind === "tileable" ? form.tile : null);
  const tileFacts = $derived.by(() => {
    if (tile === null) return [];
    const unit = timeUnit([tile.opening_time, tile.closing_time]);
    const sized = (size: typeof tile.dimensions) =>
      Object.values(size).some((axis) => axis !== null) ? buildSize(size) : null;
    return [
      { label: m.buildDoorSize(), value: sized(tile.door_dimensions) },
      { label: m.buildDimensions(), value: sized(tile.dimensions) },
      {
        label: m.catalogueVolume(),
        value:
          tile.volume === null ? null : measurement(String(tile.volume), tile.volume_approximate),
      },
      {
        label: m.buildOpening(),
        value:
          tile.opening_time === null
            ? null
            : timing(tile.opening_time, unit, tile.opening_time_approximate),
      },
      {
        label: m.buildClosing(),
        value:
          tile.closing_time === null
            ? null
            : timing(tile.closing_time, unit, tile.closing_time_approximate),
      },
    ].flatMap(({ label, value }) => (value === null ? [] : [{ label, value }]));
  });
  const volume = $derived(catalogueVolume(build));
  const calculatedVolume = $derived(buildVolume(build.dimensions));
  const dimensions = $derived(
    Object.values(build.dimensions).some((axis) => axis !== null)
      ? {
          key: "dimensions",
          label: m.buildDimensions(),
          value: measurement(buildSize(build.dimensions), build.dimensions_approximate),
        }
      : null,
  );
  const leads = $derived(
    measurements.map((item) => {
      if (item.key === "volume" && dimensions && !sample)
        return { ...item, hint: dimensions.value };
      return { ...item, hint: timings.find(({ key }) => key === item.key)?.hint };
    }),
  );
  // The fastest movement comes first; the specifications list the rest.
  const flight = $derived.by(() => {
    const mode = "modes" in details ? details.modes[0] : undefined;
    if (mode === undefined) return [];
    const facts = [
      { key: "push_limit", label: m.buildPushLimit(), value: mode.push_limit },
      {
        key: "pinhole_size",
        label: m.buildPinholeSize(),
        value: mode.pinhole_size,
        help: {
          label: m.draftHelpAbout({ label: m.buildPinholeSize() }),
          text: m.draftMovementPinholeHelp(),
        },
      },
    ];
    return [
      { key: "speed", label: m.buildSpeed(), value: speedText(mode), hint: stepText(mode) },
      ...facts.flatMap(({ key, label, value, help }) =>
        value === null ? [] : [{ key, label, value: m.buildBlocks({ count: value }), help }],
      ),
    ];
  });
  const pistons = $derived("piston_count" in details ? details.piston_count : null);
  const headline = $derived(
    [
      ...flight,
      ...(pistons === null
        ? []
        : [
            {
              key: "piston_count",
              label: m.buildPistons(),
              value: formatNumber(getLocale(), pistons),
            },
          ]),
      ...timings,
      ...(dimensions === null ? [] : [dimensions]),
      ...(volume === null
        ? []
        : [
            {
              key: "volume",
              label: m.catalogueVolume(),
              value: volume,
            },
          ]),
    ].filter(
      (item) =>
        !measurements.some(
          (lead) => lead.key === item.key || (lead.key === "volume" && item.key === "dimensions"),
        ),
    ),
  );
  const tagLinks = $derived(
    new Map((build.tag_links ?? []).map((tag) => [tag.key, officialTagLink(tag)])),
  );
</script>

<Layout pattern="panes" class="@container">
  <div class="min-w-0">
    {#if media}
      <div data-morph-media>{@render media()}</div>
    {:else}
      <BuildMedia {build} caption={exampleCaption(build)} />
    {/if}
  </div>
  <Layout pattern="stack" gap="lg">
    {@render intro?.()}
    {#if measurements.length > 0}
      <StatGroup layout="inline" size="lg" lead items={leads} />
    {/if}
    {#if build.volume_conflict && calculatedVolume !== null && build.reported_volume != null}
      <Text size="sm" tone="warning">
        {m.buildVolumeDiscrepancy({
          calculated: calculatedVolume,
          submitted: build.reported_volume,
        })}
      </Text>
    {/if}
    {#if headline.length > 0 && !sample}
      <StatGroup layout="inline" size={measurements.length > 0 ? "sm" : "md"} items={headline} />
    {/if}
    {#if build.schematics?.timing_disputed && build.viewer?.can_measure_timing}
      <Text size="sm" tone="warning">{m.buildTimingDisputed()}</Text>
    {/if}
    {#if build.scaling != null && "variants" in build.scaling}
      {#if sizes}{@render sizes()}{:else}<SupportedSizes {build} scaling={build.scaling} />{/if}
    {/if}
    {#if tileFacts.length > 0}
      <Layout pattern="stack" gap="xs">
        <Text weight="semibold">{m.buildTile()}</Text>
        <StatGroup layout="inline" items={tileFacts} />
      </Layout>
    {/if}
    {#each branches as branch, index (index)}
      {@const opening = openingFormula(branch)}
      {#if opening !== null || branch.build_dimensions != null || branch.volume != null}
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
              ...(opening === null ? [] : [{ label: m.buildOpeningFormulas(), value: opening }]),
              ...(branch.build_dimensions
                ? [{ label: m.buildDimensions(), value: buildSize(branch.build_dimensions) }]
                : []),
              ...(branch.volume != null
                ? [{ label: m.catalogueVolume(), value: branch.volume }]
                : []),
            ]}
          />
        </Layout>
      {/if}
    {/each}
    {#if formulas?.raw_description}
      <Text size="sm" class="whitespace-pre-line">{formulas.raw_description}</Text>
    {/if}
    {#each formulas?.parameters ?? [] as parameter (parameter.name)}
      {#if parameter.meaning}<Text size="sm">{parameter.name} = {parameter.meaning}</Text>{/if}
    {/each}
    {#if headline.length > 0 && sample}
      <Layout pattern="stack" gap="xs">
        <Text weight="semibold">{m.buildExample()}</Text>
        <StatGroup layout="inline" size="sm" items={headline} />
      </Layout>
    {/if}
    {#if build.description}
      <Text class="whitespace-pre-line">{build.description}</Text>
    {/if}
    {#if build.tags.length > 0}
      <Layout as="ul" pattern="cluster" gap="xs" aria-label={m.buildTags()}>
        {#each build.tags as tag (tag.key)}
          {@const link = tagLinks.get(tag.key)}
          <li>
            <Chip size="xs" href={link?.href} hoverCard={link?.hoverCard}>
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
    {#if (build.unofficial_tags ?? []).length > 0}
      <Layout pattern="cluster" gap="xs">
        <Text size="sm" tone="muted">{m.buildUnofficialTags()}</Text>
        <Layout as="ul" pattern="cluster" gap="xs" aria-label={m.buildUnofficialTags()}>
          {#each build.unofficial_tags ?? [] as name (name)}
            <li><Chip size="xs" tone="muted">{name}</Chip></li>
          {/each}
        </Layout>
      </Layout>
    {/if}
    {@render children?.()}
  </Layout>
</Layout>
