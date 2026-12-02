<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import { formatList } from "@/locales/format";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import RangeField from "@/ui/forms/RangeField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import FilterButton from "@/ui/patterns/FilterButton.svelte";
  import { buildsRoute, type BuildsState } from "./builds-route";
  import { ANY_DOOR_SIZE, doorSizeLabel, isAnyDoorSize } from "./door-size";
  import DoorSizeFilter from "./DoorSizeFilter.svelte";

  /**
   * The builds page's filters, one pill each, as on the records page. Door sizes work now, and
   * tags arrive from tag pages. The rest wait for the builds listing to take them and count
   * their choices (api-gaps item 82), so they render disabled under "More filters".
   */
  type Props = {
    url: URL;
    state: BuildsState;
    /** Names of the chosen tags by slug; a tag missing here shows its slug. */
    tagNames: Record<string, string>;
  };
  let { url, state, tagNames }: Props = $props();

  const nav = $derived(buildsRoute.at(url));
  // Changing what is listed starts again from the first page.
  const go = (changes: Parameters<typeof nav.update>[0]) => nav.update({ ...changes, page: null });
  const bound = (name: string, label: string) => ({ name, value: "", label });
</script>

<Layout pattern="cluster" gap="xs" align="center">
  {#if state.kind === "door"}
    <FilterButton
      label={m.buildsOpening()}
      value={doorSizeLabel(state.size)}
      active={!isAnyDoorSize(state.size)}
      clearHref={go(ANY_DOOR_SIZE)}
      labels={{ clear: m.buildsRemoveFilter({ filter: m.buildsOpening() }) }}
      wide
    >
      <DoorSizeFilter {url} size={state.size} counts={[]} />
    </FilterButton>
  {/if}
  {#if state.tags.length > 0}
    <FilterButton
      label={m.buildsTags()}
      value={formatList(state.tags.map((tag) => tagNames[tag] ?? tag))}
      active
      clearHref={go({ tag: null })}
      labels={{ clear: m.buildsRemoveFilter({ filter: m.buildsTags() }) }}
    >
      <Text size="sm" tone="muted">{m.buildsComingSoon()}</Text>
    </FilterButton>
  {/if}
  <FilterButton label={m.buildsMoreFilters()} wide>
    <Layout pattern="stack" gap="sm">
      <Text size="sm" tone="muted">{m.buildsComingSoon()}</Text>
      <TextField name="q" label={m.buildsWords()} width="md" disabled />
      {#if state.tags.length === 0}
        <TextField name="tag" label={m.buildsTags()} width="md" disabled />
      {/if}
      <RangeField
        label={m.buildsOpeningTime()}
        min={bound("min_time", m.buildsMinTime())}
        max={bound("max_time", m.buildsMaxTime())}
        separator={m.doorSizeTo()}
        unit={m.buildsTicks()}
        disabled
      />
      <RangeField
        label={m.buildsWidth()}
        min={bound("min_build_width", m.buildsMinWidth())}
        max={bound("max_build_width", m.buildsMaxWidth())}
        separator={m.doorSizeTo()}
        unit={m.doorSizeBlocks()}
        disabled
      />
      <SelectField
        name="version"
        label={m.buildsVersion()}
        options={[{ value: "", label: m.buildsVersionAny() }]}
        disabled
      />
      <TextField name="creator" label={m.buildsCreator()} width="md" disabled />
    </Layout>
  </FilterButton>
  {#if !isAnyDoorSize(state.size) || state.tags.length > 0}
    <Link href={go({ ...ANY_DOOR_SIZE, tag: null })} variant="standalone"
      >{m.buildsClearFilters()}</Link
    >
  {/if}
</Layout>
