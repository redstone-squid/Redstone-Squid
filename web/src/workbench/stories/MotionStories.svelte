<script lang="ts">
  import Info from "@lucide/svelte/icons/info";
  import Play from "@lucide/svelte/icons/play";
  import * as m from "@/locales/messages-motion.gen";
  import Button from "@/ui/actions/Button.svelte";
  import IconButton from "@/ui/actions/IconButton.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Switch from "@/ui/forms/Switch.svelte";
  import SaveStatus from "@/ui/feedback/SaveStatus.svelte";
  import type { SaveState } from "@/ui/feedback/save-state";
  import Layout from "@/ui/layout/Layout.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import Tabs from "@/ui/navigation/Tabs.svelte";
  import Dialog from "@/ui/overlays/Dialog.svelte";
  import Menu from "@/ui/overlays/Menu.svelte";
  import Popover from "@/ui/overlays/Popover.svelte";
  import Sheet from "@/ui/overlays/Sheet.svelte";
  import Tooltip from "@/ui/overlays/Tooltip.svelte";
  import ResultsView from "@/ui/patterns/ResultsView.svelte";
  import Story from "./Story.svelte";
  import Variant from "./Variant.svelte";

  // Static class names so Tailwind detects them; each bar plays one token.
  const durations = [
    ["duration-fast", "duration-fast"],
    ["duration-normal", "duration-normal"],
    ["duration-slow", "duration-slow"],
  ] as const;
  const easings = [
    ["ease-standard", "ease-standard"],
    ["ease-emphasized", "ease-emphasized"],
  ] as const;
  let played = $state(false);

  // The tokens differ by tenths of a second, too little to compare side by side. Slow motion
  // stretches every token on the page, overlays included, while the switch is on.
  let slow = $state<boolean>(false);
  $effect(() => {
    if (!slow) return;
    const root = document.documentElement.style;
    for (const [token, ms] of [
      ["fast", 120],
      ["normal", 200],
      ["slow", 320],
    ] as const)
      root.setProperty(`--duration-${token}`, `${ms * 5}ms`);
    return () => {
      for (const token of ["fast", "normal", "slow"]) root.removeProperty(`--duration-${token}`);
    };
  });

  const menuItems = [
    { label: m.collectionEdit() },
    { label: m.storyMotionDuplicate() },
    { label: m.recordReport() },
  ];
  const linkItems = [
    { label: "English", href: "#overlays", current: true },
    { label: "简体中文", href: "#overlays" },
  ];

  let unit = $state("ticks");
  const tabs = [
    { id: "opening", label: m.storyMotionOpening() },
    { id: "closing", label: m.buildClosing() },
    { id: "evidence", label: m.storyMotionEvidence() },
  ];
  const tabText: Record<string, string> = {
    opening: m.storyMotionOpens(),
    closing: m.storyMotionCloses(),
    evidence: m.storyMotionRecording(),
  };

  let results = $state<"ready" | "loading">("ready");
  function reload(): void {
    results = "loading";
    setTimeout(() => (results = "ready"), 1200);
  }

  let saveState = $state<SaveState>("dirty");
  const saveLabels = {
    idle: m.storyMotionClean(),
    dirty: m.draftSaveDirty(),
    saving: m.storySaving(),
    saved: m.draftSaveSaved(),
    offline: m.storyMotionOffline(),
    error: m.storyCouldNotSave(),
    conflict: m.storyChangedElsewhere(),
    retry: m.storyRetry(),
  };
  function save(): void {
    saveState = "saving";
    setTimeout(() => (saveState = "saved"), 900);
  }
</script>

{#snippet reducedNote()}
  <!-- Only shown when the device asks for reduced motion, which turns all of this off. -->
  <div class="hidden motion-reduce:block">
    <Notice>{m.storyMotionReduced()}</Notice>
  </div>
{/snippet}

<Story
  name="Tokens"
  heading={m.storyMotionTokens()}
  source="app.css"
  description={m.storyMotionTokensDescription()}
>
  {@render reducedNote()}
  <div class="flex flex-wrap items-center gap-6">
    <Button icon={Play} onclick={() => (played = !played)} aria-pressed={played}
      >{m.storyPlay()}</Button
    >
    <Switch label={m.storyMotionSlow()} bind:checked={slow} />
  </div>
  <Variant label="durations, ease-standard">
    <div class="grid gap-3">
      {#each durations as [token, duration] (token)}
        <div class="grid gap-1">
          <code class="font-mono text-xs text-fg-muted">{token}</code>
          <span
            class={[
              "block h-2 origin-left rounded-full bg-accent ease-standard motion-safe:transition-transform",
              duration,
              played ? "scale-x-100" : "scale-x-10",
            ]}
          ></span>
        </div>
      {/each}
    </div>
  </Variant>
  <Variant label="easings, duration-slow">
    <div class="grid gap-3">
      {#each easings as [token, easing] (token)}
        <div class="grid gap-1">
          <code class="font-mono text-xs text-fg-muted">{token}</code>
          <span
            class={[
              "block h-2 origin-left rounded-full bg-accent duration-slow motion-safe:transition-transform",
              easing,
              played ? "scale-x-100" : "scale-x-10",
            ]}
          ></span>
        </div>
      {/each}
    </div>
  </Variant>
</Story>

<Story
  name="Overlays"
  heading={m.storyMotionOverlays()}
  source="overlays/Dialog"
  description={m.storyMotionOverlaysDescription()}
>
  {@render reducedNote()}
  <div class="flex flex-wrap items-center gap-3">
    <Dialog
      title={m.storyRenameBuild()}
      closeLabel={m.collectionsClose()}
      trigger={{ label: m.storyMotionDialog() }}
    >
      <p>{m.storyMotionLinksAndVotes()}</p>
    </Dialog>
    <Sheet
      title={m.storyFilters()}
      closeLabel={m.collectionsClose()}
      trigger={{ label: m.storyMotionSheet() }}
    >
      <p>{m.storyMotionMatch()}</p>
    </Sheet>
    <Popover trigger={{ label: m.storyMotionPopover() }}>{m.storyMotionChecksEvidence()}</Popover>
    <Menu trigger={{ label: m.navMenu() }} label={m.storyBuildActions()} items={menuItems} />
    <Menu trigger={{ label: m.navLanguage() }} label={m.navLanguage()} items={linkItems} nojs />
    <Tooltip content={m.storyStatusHelp()}>
      {#snippet children(props)}<IconButton
          {...props}
          variant="quiet"
          icon={Info}
          label={m.storyStatusHelp()}
        />{/snippet}
    </Tooltip>
  </div>
</Story>

<Story
  name="Disclosure"
  heading={m.storyMotionDisclosure()}
  source="data/Disclosure"
  description={m.storyMotionDisclosureDescription()}
>
  {@render reducedNote()}
  <Disclosure summary={m.storyDoorEvidence()} variant="card">
    <p>{m.storyMotionMeasured()}</p>
    <p class="mt-2">{m.storyMotionBothDirections()}</p>
  </Disclosure>
</Story>

<Story
  name="Selection"
  heading={m.storyMotionSelection()}
  source="navigation/Tabs"
  description={m.storyMotionSelectionDescription()}
>
  {@render reducedNote()}
  <Tabs mode="panel" label={m.storyMotionRecordDetails()} items={tabs}>
    {#snippet panel(tab)}<p class="text-sm text-fg-muted">{tabText[tab.id]}</p>{/snippet}
  </Tabs>
  <SegmentedControl
    mode="radio"
    label={m.storyMotionTimeUnit()}
    name="motion-unit"
    bind:value={unit}
    items={[
      { label: m.storyMotionTicks(), value: "ticks" },
      { label: m.storySeconds(), value: "seconds" },
      { label: m.storyMotionRedstoneTicks(), value: "redstone" },
    ]}
  />
</Story>

<Story
  name="Loading"
  heading={m.storyMotionLoading()}
  source="patterns/ResultsView"
  description={m.storyMotionLoadingDescription()}
>
  {@render reducedNote()}
  <Variant label="ResultsView">
    <div class="grid gap-3">
      <Button class="w-fit" onclick={reload} pending={results === "loading"}
        >{m.storyMotionReload()}</Button
      >
      <ResultsView view="cards" status={results} busyLabel={m.storyLoadingBuilds()}>
        {#snippet cards()}
          <Layout pattern="grid">
            {#each ["Copper Bolt 5×5", m.storyMotionFlush(), m.storyMotionSeamless()] as title (title)}
              <Card {title}><p class="text-sm text-fg-muted">{m.trialDoor()}</p></Card>
            {/each}
          </Layout>
        {/snippet}
      </ResultsView>
    </div>
  </Variant>
  <Variant label="SaveStatus">
    <div class="flex flex-wrap items-center gap-3">
      <Button onclick={save} disabled={saveState === "saving"}>{m.collectionsSave()}</Button>
      <Button variant="quiet" onclick={() => (saveState = "dirty")}>{m.collectionEdit()}</Button>
      <SaveStatus state={saveState} labels={saveLabels} />
    </div>
  </Variant>
</Story>
