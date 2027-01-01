<script lang="ts">
  import RotateCcw from "@lucide/svelte/icons/rotate-ccw";
  import { partition } from "es-toolkit";
  import type { AttachmentKind } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import BoundsFields from "./BoundsFields.svelte";
  import { ATTACHMENTS, boundsFor, SIZE } from "@/features/catalogue/filters/catalogue-filters";
  import FilterNote from "./FilterNote.svelte";
  import FilterPill from "./FilterPill.svelte";
  import type { ListingFilters } from "./listing-filters.svelte";
  import MatchField from "./MatchField.svelte";

  /**
   * The filters that every kind of build has: creator, tags, media, size and timings. Ends the
   * row with a link that clears every filter.
   */
  type Props = { bar: ListingFilters };
  let { bar }: Props = $props();

  const { creator_match: match, tags, attachments } = $derived(bar.chosen);
  const creators = $derived(bar.chosen.creators.map(String));
  const list = $derived(bar.props.creatorList);
  const creatorNames = $derived(
    new Map(bar.choices.creators.map(({ value, name }) => [value, name])),
  );
  const unknownCreator = $derived(
    bar.pending ? m.recordsFilterPending() : m.recordsFilterUnknownCreator(),
  );
  // Chosen creators come first, rather than somewhere in hundreds of names.
  const creatorOptions = $derived(
    bar.options(
      partition(bar.choices.creators, ({ value }) => creators.includes(value)).flat(),
      creators,
      { unknown: unknownCreator },
    ),
  );
  const empty = $derived({
    creator: list ? !list.any : bar.exhausted(bar.choices.creators),
    tags: bar.exhausted(bar.choices.tags),
    media: !bar.pending && bar.choices.attachments.length === 0,
  });
  const attachmentLabels: Record<AttachmentKind, () => string> = {
    image: m.recordsFilterImage,
    video: m.recordsFilterVideo,
    schematic: m.recordsFilterSchematic,
  };
  const measures = $derived(
    [
      { label: m.recordsFilterSize(), fields: SIZE },
      { label: m.recordsFilterSpeed(), fields: bar.measures.timings },
    ].filter(({ fields }) => fields.length > 0),
  );
  const load = $derived({ pending: bar.pending, failed: bar.props.failed });
</script>

{#if bar.props.creatorFilter ?? true}
  <FilterPill
    {bar}
    fields={["creator", "creator_match"]}
    label={m.recordsFilterCreator()}
    value={bar.named(creators, (count) => m.recordsFilterCreatorCount({ count }), {
      match,
      name: (value) => creatorNames.get(value) ?? unknownCreator,
    })}
    active={creators.length > 0}
    muted={empty.creator}
    onopen={list?.load}
  >
    <MatchField name="creator_match" value={match} />
    <ChoiceGroup
      type="checkbox"
      name="creator"
      label={m.recordsFilterCreator()}
      labelVisibility="hidden"
      hint={bar.builds ? undefined : m.recordsFilterCreatorHint()}
      options={creatorOptions}
      value={creators}
      search={{
        label: m.recordsFilterSearchCreators(),
        empty: m.recordsFilterNoChoices(),
        focusOnOpen: true,
      }}
    />
    <FilterNote empty={empty.creator} {...list ?? load} />
  </FilterPill>
{/if}
<FilterPill
  {bar}
  fields={["tag"]}
  label={m.recordsTags()}
  title={bar.builds ? m.buildsTags() : m.recordsTagsTitle()}
  value={bar.named(tags, (count) => m.recordsFilterTagCount({ count }))}
  active={tags.length > 0}
  muted={empty.tags}
>
  <ChoiceGroup
    type="checkbox"
    name="tag"
    label={m.recordsTags()}
    labelVisibility="hidden"
    options={bar.options(bar.choices.tags, tags)}
    value={tags}
    search={{
      label: m.recordsFilterSearch(),
      empty: m.recordsFilterNoChoices(),
      focusOnOpen: true,
    }}
  />
  <FilterNote empty={empty.tags} {...load} />
</FilterPill>
<FilterPill
  {bar}
  fields={["has"]}
  label={m.recordsFilterMedia()}
  title={bar.builds ? m.buildsFilterMediaTitle() : m.recordsFilterMediaTitle()}
  value={attachments.length === 0
    ? m.recordsFilterAny()
    : formatList(attachments.map((kind) => attachmentLabels[kind]()))}
  active={attachments.length > 0}
  muted={empty.media}
>
  <ChoiceGroup
    type="checkbox"
    name="has"
    label={m.recordsFilterMedia()}
    labelVisibility="hidden"
    options={ATTACHMENTS.map((kind) => ({
      value: kind,
      label: attachmentLabels[kind](),
      disabled:
        !bar.pending && !bar.choices.attachments.includes(kind) && !attachments.includes(kind),
    }))}
    value={attachments}
  />
  <FilterNote empty={empty.media} {...load} />
</FilterPill>
{#each measures as { label, fields } (label)}
  <FilterPill {bar} fields={boundsFor(fields)} {label} active={bar.bounded(fields)}>
    <BoundsFields {bar} {fields} />
  </FilterPill>
{/each}
{#if bar.props.filtered}
  <!-- At the row's end, so it stays put as the pills change width. -->
  <Button
    href={bar.cleared()}
    variant="quiet"
    size="sm"
    icon={RotateCcw}
    class="ms-auto text-fg-muted"
    >{bar.builds ? m.buildsClearFilters() : m.recordsClearFilters()}</Button
  >
{/if}
