<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import RangeField from "@/ui/forms/RangeField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import type { BuildsState } from "./builds-route";
  import DoorSizeFilter from "./DoorSizeFilter.svelte";

  /**
   * The builds page's filters. Door sizes work now. The rest wait for the builds listing to
   * take them and count their choices (api-gaps item 82), so they render disabled where they
   * will go.
   */
  type Props = { url: URL; state: BuildsState };
  let { url, state }: Props = $props();

  const bound = (name: string, label: string) => ({ name, value: "", label });
</script>

<Layout pattern="stack" gap="sm">
  <TextField name="q" label={m.buildsWords()} hint={m.buildsComingSoon()} width="md" disabled />
  {#if state.kind === "door"}
    <DoorSizeFilter {url} size={state.size} counts={[]} />
  {/if}
  <Disclosure summary={m.buildsTags()}>
    <Layout pattern="stack" gap="sm">
      <Text size="sm" tone="muted">{m.buildsComingSoon()}</Text>
      <TextField name="tag" label={m.buildsTags()} labelVisibility="hidden" width="md" disabled />
    </Layout>
  </Disclosure>
  <Disclosure summary={m.buildsOpeningTime()}>
    <Layout pattern="stack" gap="sm">
      <Text size="sm" tone="muted">{m.buildsComingSoon()}</Text>
      <RangeField
        label={m.buildsOpeningTime()}
        min={bound("min_time", m.buildsMinTime())}
        max={bound("max_time", m.buildsMaxTime())}
        separator={m.doorSizeTo()}
        unit={m.buildsTicks()}
        disabled
      />
    </Layout>
  </Disclosure>
  <Disclosure summary={m.buildsWidth()}>
    <Layout pattern="stack" gap="sm">
      <Text size="sm" tone="muted">{m.buildsComingSoon()}</Text>
      <RangeField
        label={m.buildsWidth()}
        min={bound("min_build_width", m.buildsMinWidth())}
        max={bound("max_build_width", m.buildsMaxWidth())}
        separator={m.doorSizeTo()}
        unit={m.doorSizeBlocks()}
        disabled
      />
    </Layout>
  </Disclosure>
  <Disclosure summary={m.buildsVersion()}>
    <Layout pattern="stack" gap="sm">
      <Text size="sm" tone="muted">{m.buildsComingSoon()}</Text>
      <SelectField
        name="version"
        label={m.buildsVersion()}
        labelVisibility="hidden"
        options={[{ value: "", label: m.buildsVersionAny() }]}
        disabled
      />
    </Layout>
  </Disclosure>
  <Disclosure summary={m.buildsCreator()}>
    <Layout pattern="stack" gap="sm">
      <Text size="sm" tone="muted">{m.buildsComingSoon()}</Text>
      <TextField
        name="creator"
        label={m.buildsCreator()}
        labelVisibility="hidden"
        width="md"
        disabled
      />
    </Layout>
  </Disclosure>
</Layout>
