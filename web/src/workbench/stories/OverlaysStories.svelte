<script lang="ts">
  import * as m from "@/locales/messages-overlays.gen";
  import ArrowDownUp from "@lucide/svelte/icons/arrow-down-up";
  import Bell from "@lucide/svelte/icons/bell";
  import Columns3 from "@lucide/svelte/icons/columns-3";
  import Copy from "@lucide/svelte/icons/copy";
  import Ellipsis from "@lucide/svelte/icons/ellipsis";
  import Flag from "@lucide/svelte/icons/flag";
  import ListFilter from "@lucide/svelte/icons/list-filter";
  import Info from "@lucide/svelte/icons/info";
  import Pencil from "@lucide/svelte/icons/pencil";
  import SlidersHorizontal from "@lucide/svelte/icons/sliders-horizontal";
  import Trash from "@lucide/svelte/icons/trash-2";
  import Button from "@/ui/actions/Button.svelte";
  import IconButton from "@/ui/actions/IconButton.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Dialog from "@/ui/overlays/Dialog.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import Menu from "@/ui/overlays/Menu.svelte";
  import Picker from "@/ui/overlays/Picker.svelte";
  import InfoTip from "@/ui/overlays/InfoTip.svelte";
  import Popover from "@/ui/overlays/Popover.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Sheet from "@/ui/overlays/Sheet.svelte";
  import Tooltip from "@/ui/overlays/Tooltip.svelte";
  import DraftDialog from "@/workbench/DraftDialog.svelte";
  import Story from "./Story.svelte";
  import Variant from "./Variant.svelte";

  let confirmOpen = $state(false);
  let controlledOpen = $state(false);
  let saving = $state(false);
  const columnLabels = { creator: m.storyCreator, version: m.storyVersion, date: m.storyDate };
  const columnKeys = ["creator", "version", "date"] as const;
  let columns = $state({ creator: true, version: true, date: false });
  let lastAction = $state("");
  const release = (name: string, current = false) => ({
    label: name,
    href: `#picker-${name}`,
    current,
  });
  const releases = ["1.21.4", "1.21.3", "1.21.1", "1.21", "1.20.6", "1.20.4", "1.20.1", "1.19.4"];
  const pickerLabels = $derived({
    sets: m.storyEdition(),
    search: m.storyFindVersion(),
    empty: m.storyNoMatches(),
    more: m.storyEveryRelease(),
  });

  function save(): void {
    saving = true;
    setTimeout(() => {
      saving = false;
      controlledOpen = false;
    }, 1500);
  }
</script>

<Story name="Dialog" source="overlays/Dialog" description={m.storyDialogDescription()}>
  <Variant label={m.storyForm()}>
    <DraftDialog />
  </Variant>
  <Variant label={m.storySizes()}>
    <div class="flex flex-wrap gap-3">
      {#each ["sm", "md", "lg", "full-mobile"] as const as size (size)}
        <Dialog
          {size}
          title={m.storyPendingReview()}
          description={m.storyStaffWillReview()}
          closeLabel={m.storyClose()}
          trigger={{ label: size }}
        >
          <p>{m.storyAModeratorChecksTheEvidenceBeforeTheRecord()}</p>
        </Dialog>
      {/each}
    </div>
  </Variant>
  <Variant label={m.storyDestructiveFocusOnCancel()}>
    <Dialog
      bind:open={confirmOpen}
      size="sm"
      title={m.storyRevokeLaptopCli()}
      description={m.storyTheDeviceSignsOutAtOnceYouCan()}
      closeLabel={m.storyClose()}
      initialFocus="[data-cancel]"
      trigger={{ label: m.storyRevoke(), variant: "danger", icon: Trash }}
      fallbackHref="#dialog"
    >
      <p>{m.storyTokensIssuedToThisDeviceStopWorking()}</p>
      {#snippet footer()}
        <Button variant="danger" onclick={() => (confirmOpen = false)}
          >{m.storyRevokeDevice()}</Button
        >
        <Button data-cancel onclick={() => (confirmOpen = false)}>{m.storyKeepDevice()}</Button>
      {/snippet}
    </Dialog>
  </Variant>
  <Variant label={m.storyControlledLockedWhileSaving()}>
    <div class="flex flex-wrap gap-3">
      <Button onclick={() => (controlledOpen = true)}>{m.storyRenameBuild()}</Button>
      <Dialog
        bind:open={controlledOpen}
        title={m.storyRenameBuild()}
        closeLabel={m.storyClose()}
        dismissible={!saving}
      >
        <TextField label={m.storyTitle()} value={m.storyCopperBolt55()} />
        {#snippet footer()}
          <Button variant="primary" pending={saving} pendingLabel={m.storySaving()} onclick={save}
            >{m.storySave()}</Button
          >
        {/snippet}
      </Dialog>
    </div>
  </Variant>
  <Variant label={m.storyLongContent()}>
    <Dialog
      title={m.storyChangelog()}
      closeLabel={m.storyClose()}
      trigger={{ label: m.storyShowChangelog() }}
      size="lg"
    >
      {#each { length: 24 }, index (index)}
        <p class="mb-3">{m.storyChangelogEntry({ version: 24 - index })}</p>
      {/each}
      {#snippet footer()}<Button variant="primary">{m.storyDone()}</Button>{/snippet}
    </Dialog>
  </Variant>
</Story>

<Story name="Sheet" source="overlays/Sheet" description={m.storySheetDescription()}>
  <div class="flex flex-wrap gap-6">
    {#each ["start", "end", "bottom"] as const as side (side)}
      <Variant label={side}>
        <Sheet
          {side}
          title={m.storyFilters()}
          description={m.storyShowOnlyBuildsThatMatch()}
          closeLabel={m.storyClose()}
          trigger={{ label: m.storyFilters(), icon: SlidersHorizontal }}
        >
          <div class="grid gap-3">
            <CheckField label={m.storyHasAWorldDownload()} />
            <CheckField label={m.storySurvivalFriendlyLabel()} />
            <CheckField label={m.storySilent()} />
          </div>
          {#snippet footer()}<Button variant="primary">{m.storyShow42Builds()}</Button>{/snippet}
        </Sheet>
      </Variant>
    {/each}
  </div>
</Story>

<Story name="Menu" source="overlays/Menu" description={m.storyMenuDescription()}>
  <Variant label={m.storyActionsIconsDanger()}>
    <div class="flex flex-wrap items-center gap-3">
      <Menu
        label={m.storyBuildActions()}
        align="start"
        trigger={{ label: m.storyActions() }}
        items={[
          { label: m.storyEdit(), icon: Pencil, onSelect: () => (lastAction = m.storyEdit()) },
          {
            label: m.storyCopyLink(),
            icon: Copy,
            onSelect: () => (lastAction = m.storyCopyLink()),
          },
          { label: m.storyReport(), icon: Flag, disabled: true },
          { kind: "separator" },
          {
            label: m.storyDelete(),
            icon: Trash,
            danger: true,
            onSelect: () => (lastAction = m.storyDelete()),
          },
        ]}
      />
      <Menu
        label={m.storyRowActions()}
        trigger={{ label: m.storyMoreActions(), iconOnly: true, icon: Ellipsis, variant: "quiet" }}
        items={[
          { label: m.storyOpen(), href: "#menu" },
          { label: m.storyArchive(), action: "#menu" },
        ]}
      />
      <p role="status" class="text-sm text-fg-muted">
        {lastAction === "" ? "" : m.storyChoseAction({ lastAction })}
      </p>
    </div>
  </Variant>
  <Variant label={m.storyCheckboxItems()}>
    <Menu
      label={m.storyColumns()}
      align="start"
      trigger={{ label: m.storyColumns(), icon: Columns3, size: "sm" }}
      items={columnKeys.map((column) => ({
        kind: "checkbox",
        label: columnLabels[column](),
        checked: columns[column],
        onCheckedChange: (next: boolean) => (columns = { ...columns, [column]: next }),
      }))}
    />
  </Variant>
  <Variant label={m.storyNojsLinks()}>
    <Menu
      nojs
      label={m.storySortOrder()}
      align="start"
      trigger={{ label: m.storyNewest(), name: m.storySortNewest(), icon: ArrowDownUp, size: "sm" }}
      items={[
        { label: m.storyNewest(), href: "#menu-newest", current: true },
        { label: m.storyMostVotes(), href: "#menu-votes" },
        { label: m.storyFastest(), href: "#menu-fastest" },
      ]}
    />
  </Variant>
</Story>

<Story
  name="Text triggers"
  source="overlays/TriggerButton"
  description={m.storyTextTriggersDescription()}
>
  {#each [[m.storyTextTriggersNow(), { size: "sm" }], [m.storyTextTriggersText(), { variant: "text" }]] as const as [caption, look] (caption)}
    <Variant label={caption}>
      <div class="flex flex-wrap items-center gap-x-5 gap-y-2">
        <p class="me-auto text-sm font-semibold text-fg-muted">{m.story312Builds()}</p>
        <SegmentedControl
          label={caption}
          size="sm"
          items={[
            { label: m.recordsViewSeries(), href: "#text-triggers-series", current: true },
            { label: m.recordsViewGrid(), href: "#text-triggers-grid" },
          ]}
        />
        <Menu
          nojs
          label={m.recordsCriterion()}
          trigger={{
            label: m.recordsCriterionCurrent({ criterion: m.storyFastest() }),
            icon: ListFilter,
            ...look,
          }}
          items={[{ label: m.storyFastest(), href: "#text-triggers-fastest", current: true }]}
        />
        <Menu
          nojs
          label={m.storySortOrder()}
          trigger={{ label: m.storySortNewest(), icon: ArrowDownUp, ...look }}
          items={[
            { label: m.storyNewest(), href: "#text-triggers-newest", current: true },
            { label: m.storyMostVotes(), href: "#text-triggers-votes" },
          ]}
        />
        <Picker
          label={m.storyVersion()}
          trigger={{ label: `${m.storyJava()} · ${m.storyAllTime()}`, ...look }}
          labels={pickerLabels}
          items={[
            { label: m.storyAllTime(), href: "#text-triggers-all", current: true },
            ...releases.slice(0, 4).map((name) => release(name)),
          ]}
        />
      </div>
    </Variant>
  {/each}
</Story>

<Story name="Picker" source="overlays/Picker" description={m.storyPickerDescription()}>
  <Variant label={m.storyPickerSets()}>
    <Picker
      label={m.storyVersion()}
      align="start"
      trigger={{ label: `${m.storyJava()} · ${m.storyAllTime()}`, size: "sm" }}
      labels={pickerLabels}
      sets={[
        {
          label: m.storyJava(),
          href: "#picker-java",
          current: true,
          items: [
            { label: m.storyAllTime(), href: "#picker-java-all", current: true },
            { label: m.storyCurrentVersion(), description: "1.21.4", href: "#picker-java-latest" },
          ],
          rest: releases.map((name) => release(name)),
          restHref: "#picker-java-releases",
        },
        {
          label: m.storyBedrock(),
          href: "#picker-bedrock",
          items: [
            { label: m.storyAllTime(), href: "#picker-bedrock-all" },
            {
              label: m.storyCurrentVersion(),
              description: "1.21.50",
              href: "#picker-bedrock-latest",
            },
          ],
          rest: [release("1.21.50"), release("1.20.80")],
          restHref: "#picker-bedrock-releases",
        },
      ]}
    />
  </Variant>
  <Variant label={m.storyPickerList()}>
    <Picker
      label={m.storyVersion()}
      align="start"
      trigger={{ label: "1.20.1", size: "sm" }}
      labels={pickerLabels}
      items={[
        { label: m.storyAllTime(), href: "#picker-all" },
        ...releases.slice(4).map((name) => release(name, name === "1.20.1")),
      ]}
    />
  </Variant>
  <Variant label={m.recordsFilterRestrictions()}>
    <Picker
      label={m.recordsFilterRestrictions()}
      align="start"
      trigger={{ label: m.recordsFilterRestrictions(), size: "sm" }}
      labels={pickerLabels}
      items={[
        {
          label: "Full Seamless",
          description: m.recordVariantRemove(),
          href: "#picker-full",
          current: true,
        },
        { label: "Flush", href: "#picker-flush" },
        { label: "Spiral", description: m.recordVariantNone() },
      ]}
      footer={{ label: m.recordVariantListing(), href: "#picker-listing" }}
    />
  </Variant>
</Story>

<Story name="Popover" source="overlays/Popover" description={m.storyPopoverDescription()}>
  <div class="flex flex-wrap gap-6">
    {#each ["start", "end"] as const as align (align)}
      <Variant label={align}>
        <Popover
          {align}
          trigger={{ label: m.storyStatusHelp(), icon: Info, variant: "quiet", size: "sm" }}
          >{m.storyAModeratorChecksTheEvidenceBeforeTheRecord()}</Popover
        >
      </Variant>
    {/each}
    <Variant label={m.storyNotifications()}>
      <Popover
        panel
        align="end"
        trigger={{
          label: m.storyNotifications(),
          name: m.notificationsBell({ count: 1 }),
          icon: Bell,
          iconOnly: true,
          variant: "quiet",
          size: "sm",
          badge: m.notificationsBadge({ count: 1 }),
        }}
      >
        <List label={m.storyNotifications()} surface={false}>
          <ListItem
            title={m.storyYourDoorCopperBoltNowHolds2Records()}
            href="#popover"
            unread
            unreadLabel={m.storyUnread()}
            density="compact"
          >
            {#snippet meta()}<time datetime="2026-01-12">{m.story3DaysAgo()}</time>{/snippet}
          </ListItem>
          <ListItem title={m.storyIrisDoorWasApproved()} href="#popover" density="compact" />
        </List>
      </Popover>
    </Variant>
  </div>
</Story>

<Story name="InfoTip" source="overlays/InfoTip" description={m.storyInfotipDescription()}>
  <Variant label={m.storyInfotipHeading()}>
    <h3 class="flex items-start gap-1.5 text-xl font-bold">
      {m.storyDoorSize()}
      <InfoTip label={m.storyAboutDoorSize()}>{m.storyDoorSizeHelp()}</InfoTip>
    </h3>
  </Variant>
  <Variant label={m.storyInfotipLabel()}>
    <div class="flex items-start gap-1 text-sm font-semibold">
      {m.storyDoorSize()}
      <InfoTip label={m.storyAboutDoorSize()}>{m.storyDoorSizeHelp()}</InfoTip>
    </div>
  </Variant>
  <Variant label={m.storyInSentence()}>
    <p class="max-w-prose">
      {m.storyCreatorHelp()}
      <InfoTip label={m.storyAboutDoorSize()}>{m.storyDoorSizeHelp()}</InfoTip>
      {m.storyAModeratorChecksTheEvidenceBeforeTheRecord()}
    </p>
  </Variant>
</Story>

<Story name="Tooltip" source="overlays/Tooltip" description={m.storyTooltipDescription()}>
  <div class="flex flex-wrap gap-3">
    <Tooltip content={m.storyEdit()}>
      {#snippet children(props)}<IconButton
          {...props}
          icon={Pencil}
          label={m.storyEdit()}
        />{/snippet}
    </Tooltip>
    <Tooltip content={m.storyDelete()} placement="bottom">
      {#snippet children(props)}<IconButton
          {...props}
          variant="danger"
          icon={Trash}
          label={m.storyDelete()}
        />{/snippet}
    </Tooltip>
  </div>
</Story>
