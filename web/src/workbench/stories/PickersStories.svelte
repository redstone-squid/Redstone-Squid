<script lang="ts">
  import { handleFieldLabels, platformOptions, visibilityOptions } from "@/locales/people";
  import HandleFields from "@/ui/forms/HandleFields.svelte";
  import * as m from "@/locales/messages-pickers.gen";
  import Autocomplete from "@/ui/forms/Autocomplete.svelte";
  import CodeEntry from "@/ui/forms/CodeEntry.svelte";
  import Combobox from "@/ui/forms/Combobox.svelte";
  import DateField from "@/ui/forms/DateField.svelte";
  import DateRangeField from "@/ui/forms/DateRangeField.svelte";
  import FileDrop from "@/ui/forms/FileDrop.svelte";
  import ListField from "@/ui/forms/ListField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import TimeField from "@/ui/forms/TimeField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { versionOptions } from "@/workbench/draft-fixture";
  import Story from "./Story.svelte";
  import Variant from "./Variant.svelte";

  const versions = versionOptions.map((version) => ({ value: version, label: version }));
  const tags = [
    { value: "flush", label: m.storyFlush() },
    { value: "seamless", label: m.storySeamless() },
    { value: "tileable", label: m.storyTileable() },
    { value: "silent", label: m.storySilent() },
    { value: "compact", label: m.storyCompactTag() },
    { value: "survival friendly", label: m.storySurvivalFriendly() },
  ];
  const comboboxLabels = {
    toggle: m.storyShowOptions(),
    noResults: m.storyNoMatches(),
    loading: m.storyLoading(),
    error: m.storyOptionsAreUnavailable(),
    remove: (label: string) => m.storyRemoveOption({ label }),
  };
  const dateLabels = {
    segments: {
      year: m.storyDateYear(),
      month: m.storyDateMonth(),
      day: m.storyDateDay(),
      hour: m.storyDateHour(),
      minute: m.storyDateMinute(),
      dayPeriod: m.storyDateDayPeriod(),
      empty: m.storyDateEmpty(),
    },
    clear: m.storyClearField(),
    calendar: m.storyChooseDate(),
    previousMonth: m.storyPreviousMonth(),
    nextMonth: m.storyNextMonth(),
    today: m.storyToday(),
  };
  let code = $state("");
  let version = $state<string | string[]>(versionOptions[0]);
  let chosenTags = $state<string | string[]>(["flush", "seamless"]);
  let links = $state([{ url: "https://youtube.com/@circuitsage" }]);
  let files = $state<string[]>([]);
  let rejected = $state<string[]>([]);
  let builtOn = $state("2025-06-14");
  let closes = $state("2026-12-01T18:00");
  let starts = $state("19:30");
  let submittedFrom = $state({ name: "submitted-from", value: "2026-01-01", label: m.storyFrom() });
  let submittedUntil = $state({ name: "submitted-until", value: "", label: m.storyUntil() });
  let handles = $state([{ platform: "youtube", text: "@circuitsage", visibility: "public" }]);
</script>

<Story name="DateField" source="forms/DateField" description={m.storyDateFieldDescription()}>
  <Layout pattern="grid" min="card-wide">
    <Variant label={m.storyDateOnly()}>
      <DateField
        label={m.storyBuiltOn()}
        name="story-built-on"
        hint={m.storyTheDayTheBuildFirstWorked()}
        max="2026-11-26"
        bind:value={builtOn}
        labels={dateLabels}
      />
    </Variant>
    <Variant label={m.storyWithTimeAndZone()}>
      <DateField
        label={m.storyVotingCloses()}
        name="story-voting-closes"
        time
        timeZone="Europe/Berlin"
        bind:value={closes}
        labels={dateLabels}
      />
    </Variant>
    <Variant label={m.storyError()}>
      <DateField
        label={m.storyBuiltOn()}
        name="story-built-on-error"
        value="2030-01-01"
        error={m.storyEnterADateThatHasPassed()}
        labels={dateLabels}
      />
    </Variant>
    <Variant label={m.storyDisabled()}>
      <DateField
        label={m.storyBuiltOn()}
        name="story-built-on-disabled"
        value="2025-06-14"
        disabled
        labels={dateLabels}
      />
    </Variant>
  </Layout>
</Story>

<Story name="TimeField" source="forms/TimeField" description={m.storyTimeFieldDescription()}>
  <TimeField
    label={m.storyEventStarts()}
    name="story-event-starts"
    bind:value={starts}
    labels={dateLabels}
  />
</Story>

<Story
  name="DateRangeField"
  source="forms/DateRangeField"
  description={m.storyDateRangeFieldDescription()}
>
  <DateRangeField
    label={m.storySubmittedBetween()}
    hint={m.storyLeaveEitherEndEmptyForNoLimit()}
    separator={m.storyTo()}
    bind:start={submittedFrom}
    bind:end={submittedUntil}
    labels={dateLabels}
  />
</Story>

<Story
  name="Autocomplete"
  source="forms/Autocomplete"
  description={m.storyAutocompleteDescription()}
>
  <Layout pattern="grid" min="card-wide">
    <Variant label={m.storySuggestionsWithDescriptions()}>
      <Autocomplete
        name="story-version"
        label={m.workbenchMinecraftVersion()}
        hint={m.storyTypeToSeeVersions()}
        minQueryLength={0}
        labels={{
          suggestions: m.searchSuggestions(),
          loading: m.storyLoading(),
          error: m.searchSuggestionError(),
          noResults: m.storyNoMatchingVersions(),
          count: (count) => m.storySuggestionCount({ count }),
        }}
        load={(query) =>
          Promise.resolve({
            items: versionOptions
              .filter((value) => value.toLowerCase().includes(query.trim().toLowerCase()))
              .map((value) => ({ value, label: value, description: m.storyRelease() })),
          })}
      />
    </Variant>
    <Variant label={m.storyError()}>
      <Autocomplete
        name="story-credit"
        label={m.storyCreditedBuilder()}
        error={m.storyEnterABuilderName()}
        labels={{
          suggestions: m.storyBuilders(),
          loading: m.storyLoading(),
          error: m.storySuggestionsAreUnavailable(),
          noResults: m.storyNoBuildersFound(),
          count: (count) => m.storySuggestionCount({ count }),
        }}
        load={() => Promise.resolve({ items: [] })}
      />
    </Variant>
  </Layout>
</Story>

<Story name="Combobox" source="forms/Combobox" description={m.storyComboboxDescription()}>
  <Layout pattern="grid" min="card-wide">
    <Variant label={m.storySingle()}>
      <Combobox
        label={m.storyGameVersion()}
        name="story-combobox-version"
        options={versions}
        bind:value={version}
        labels={comboboxLabels}
      />
    </Variant>
    <Variant label={m.storyMultipleCanAddNew()}>
      <Combobox
        label={m.storyTags()}
        name="story-combobox-tags"
        hint={m.storyPickTagsOrAddYourOwn()}
        options={tags}
        multiple
        bind:value={chosenTags}
        labels={{ ...comboboxLabels, create: (text) => m.storyAddOption({ text }) }}
      />
    </Variant>
    <Variant label={m.storyLoadedFromTheServer()}>
      <Combobox
        label={m.storyBuildToMatch()}
        name="story-combobox-build"
        placeholder={m.storySearchBuilds()}
        labels={comboboxLabels}
        load={(query) =>
          Promise.resolve(
            [m.storyCopperBolt(), "Seamless Vault", "Tiny Flush"]
              .filter((title) => title.toLowerCase().includes(query.toLowerCase()))
              .map((title) => ({ value: title, label: title, description: m.story33Door() })),
          )}
      />
    </Variant>
    <Variant label={m.storyDisabled()}>
      <Combobox
        label={m.storyFeatures()}
        name="story-combobox-disabled"
        options={tags}
        multiple
        disabled
        value={["flush", "seamless"]}
        labels={comboboxLabels}
      />
    </Variant>
    <Variant label={m.storyError()}>
      <Combobox
        label={m.storyChannel()}
        name="story-combobox-channel"
        options={[{ value: "records", label: "#records" }]}
        error={m.storyChooseAChannel()}
        labels={comboboxLabels}
      />
    </Variant>
  </Layout>
</Story>

<Story name="HandleFields" source="forms/HandleFields">
  <HandleFields
    bind:rows={handles}
    labels={handleFieldLabels()}
    platforms={platformOptions()}
    visibilities={visibilityOptions()}
  />
</Story>

<Story name="ListField" source="forms/ListField" description={m.storyListFieldDescription()}>
  <div class="max-w-form">
    <ListField
      label={m.storyProfileLinks()}
      hint={m.storyUpToFourLinks()}
      bind:items={links}
      newItem={() => ({ url: "" })}
      max={4}
      reorderable
      labels={{
        add: m.storyAddLink(),
        remove: (row) => m.storyRemoveRow({ row }),
        moveUp: (row) => m.storyMoveRowUp({ row }),
        moveDown: (row) => m.storyMoveRowDown({ row }),
        rowLabel: (n) => m.storyLinkNumber({ n }),
        removed: (n) => m.storyLinkRemoved({ n }),
      }}
    >
      {#snippet row(link)}
        <TextField
          label={m.storyAddress()}
          type="url"
          value={link.url}
          oninput={(event) => (link.url = event.currentTarget.value)}
        />
      {/snippet}
    </ListField>
  </div>
</Story>

<Story name="CodeEntry" source="forms/CodeEntry" description={m.storyCodeEntryDescription()}>
  <Layout pattern="grid" min="card">
    <Variant label={m.storyGroupedLettersAndDigits()}>
      <CodeEntry
        label={m.storyMergeCode()}
        hint={m.storyShownOnYourOtherAccount()}
        name="story-merge"
        length={8}
        groups={[4, 4]}
        bind:value={code}
      />
    </Variant>
    <Variant label={m.storyDigits()}>
      <CodeEntry label={m.storySignInCode()} name="story-login" length={6} charset="digits" />
    </Variant>
    <Variant label={m.storyError()}>
      <CodeEntry
        label={m.storyLinkCode()}
        name="story-link"
        length={8}
        groups={[4, 4]}
        value="K7Q2"
        error={m.storyThisCodeHasExpiredAskForANew()}
      />
    </Variant>
  </Layout>
</Story>

<Story name="FileDrop" source="forms/FileDrop" description={m.storyFileDropDescription()}>
  <Layout pattern="grid" min="card-wide">
    <Variant label={m.storyMultipleSizeLimit()}>
      <FileDrop
        label={m.storySchematics()}
        hint={m.storyLitematicOrSchemFilesUpTo1Mb()}
        accept=".litematic,.schem"
        multiple
        maxBytes={1_000_000}
        labels={{ drop: m.storyDropFilesHereOr(), browse: m.storyChooseFiles() }}
        onFiles={(accepted, skipped) => {
          files = accepted.map((file) => file.name);
          rejected = skipped.map((file) => file.name);
        }}
      />
      {#if files.length > 0}<p class="text-sm">
          {m.storyChosenFiles({ files: files.join(", ") })}
        </p>{/if}
      {#if rejected.length > 0}<p class="text-sm">
          {m.storySkippedFiles({ files: rejected.join(", ") })}
        </p>{/if}
    </Variant>
    <Variant label={m.storyError()}>
      <FileDrop
        label={m.storyCoverImage()}
        accept="image/*"
        error={m.storyTheImageCouldNotBeReadChooseAnother()}
        labels={{ drop: m.storyDropAnImageHereOr(), browse: m.storyChooseImage() }}
        onFiles={() => undefined}
      />
    </Variant>
    <Variant label={m.storyDisabled()}>
      <FileDrop
        label={m.storyVideo()}
        disabled
        hint={m.storyUploadsOpenOnceTheDraftHasATitle()}
        labels={{ drop: m.storyDropAVideoHereOr(), browse: m.storyChooseVideo() }}
        onFiles={() => undefined}
      />
    </Variant>
  </Layout>
</Story>
