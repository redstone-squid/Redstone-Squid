<script lang="ts">
  import Box from "@lucide/svelte/icons/box";
  import DoorOpen from "@lucide/svelte/icons/door-open";
  import Search from "@lucide/svelte/icons/search";
  import Zap from "@lucide/svelte/icons/zap";
  import * as m from "@/locales/messages-forms.gen";
  import Button from "@/ui/actions/Button.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import ErrorSummary from "@/ui/forms/ErrorSummary.svelte";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import FormActions from "@/ui/forms/FormActions.svelte";
  import RangeField from "@/ui/forms/RangeField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import Switch from "@/ui/forms/Switch.svelte";
  import TextareaField from "@/ui/forms/TextareaField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import UnitField from "@/ui/forms/UnitField.svelte";
  import ApproximateToggle from "@/ui/forms/ApproximateToggle.svelte";
  import FieldTable from "@/ui/forms/FieldTable.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Story from "./Story.svelte";
  import Variant from "./Variant.svelte";

  const delayUnits = [
    { id: "gt", label: m.storyGameTicks(), factor: 1 },
    { id: "rt", label: m.storyRedstoneTicks(), factor: 2 },
    { id: "s", label: "s", factor: 20 },
  ];

  let note = $state(m.storyOpensIn06SWithNoVisible());
  let notifications = $state(true);
  let syncing = $state(false);
  let edition = $state<string | string[]>("java");
  let features = $state<string | string[]>(["flush"]);
  let category = $state<string | string[]>("door");
  let delay = $state<number | null>(25);
  let width = $state({ name: "width-min", value: "3", label: m.storyMinimumWidth() });
  let widthMax = $state({ name: "width-max", value: "", label: m.storyMaximumWidth() });
  let badMin = $state({ name: "bad-min", value: "9", label: m.storyMinimumHeight() });
  let badMax = $state({
    name: "bad-max",
    value: "4",
    label: m.storyMaximumHeight(),
    error: m.storyUseAMaximumOfAtLeast9(),
  });
  const problems = () => [
    { fieldId: "story-summary-title", message: m.workbenchEnterATitleForYourBuild() },
    { fieldId: "story-summary-width", message: m.storyEnterTheOpeningWidth() },
  ];
  let summaryErrors = $state(problems());
  let submitted = $state(false);

  function startSync(): void {
    syncing = true;
    window.setTimeout(() => (syncing = false), 1200);
  }
  let estimate = $state(true);
</script>

<Story name="TextField" source="forms/TextField" description={m.storyTextFieldDescription()}>
  <Layout pattern="grid" min="card">
    <Variant label={m.storyHintAndPlaceholder()}>
      <TextField
        label={m.storyCreator()}
        hint={m.storyPublicNameShownOnTheBuild()}
        placeholder="CircuitSage"
      />
    </Variant>
    <Variant label={m.storyHelp()}>
      <TextField
        label={m.storyCreator()}
        help={{ text: m.storyCreatorHelp(), label: m.storyAboutCreator() }}
      />
    </Variant>
    <Variant label={m.storyOptional()}>
      <TextField label={m.storyVideoLink()} detail={m.storyOptional()} type="url" />
    </Variant>
    <Variant label={m.storyError()}>
      <TextField
        label={m.workbenchBuildTitle()}
        error={m.workbenchEnterATitleForYourBuild()}
        required
      />
    </Variant>
    <Variant label={m.storyNumberWithUnitNarrow()}>
      <TextField
        label={m.trialWidth()}
        inputmode="numeric"
        value="5"
        suffix={m.storyBlocks()}
        width="sm"
      />
    </Variant>
    <Variant label={m.storyPrefix()}>
      <TextField label={m.storyChannel()} prefix="#" value="door-records" width="md" />
    </Variant>
    <Variant label={m.storyIconAndClearButton()}>
      <TextField
        label={m.storySearchBuilds()}
        type="search"
        icon={Search}
        value={m.storyPistonDoor()}
        clearLabel={m.storyClearSearch()}
      />
    </Variant>
    <Variant label={m.storySmallBesideLabel()}>
      <TextField
        label={m.storyChannel()}
        labelVisibility="beside"
        size="sm"
        width="sm"
        value="door-records"
      />
    </Variant>
    <Variant label={m.storyCounter()}>
      <TextField
        label={m.storyShortTitle()}
        maxlength={24}
        counter
        value={m.storySeamless33FlushDoor()}
      />
    </Variant>
    <Variant label={m.storyDisabled()}>
      <TextField label={m.storyBuildId()} value="b_01HZ8Q" disabled />
    </Variant>
    <Variant label={m.storyReadOnly()}>
      <TextField label={m.storySubmittedBy()} value="CircuitSage" readonly />
    </Variant>
    <Variant label={m.storyHiddenLabelToolbar()}>
      <TextField
        label={m.storyFilterTags()}
        labelVisibility="hidden"
        placeholder={m.storyFilterTags()}
      />
    </Variant>
  </Layout>
</Story>

<Story name="TextareaField" source="forms/TextareaField">
  <Layout pattern="grid" min="card-wide">
    <Variant label={m.storyCounterAndAutosize()}>
      <TextareaField
        label={m.storyBuilderNotes()}
        hint={m.storyDescribeTheOpeningSequenceOrTiming()}
        maxlength={200}
        counter
        autosize
        bind:value={note}
      />
    </Variant>
    <Variant label={m.storyError()}>
      <TextareaField label={m.storyChangeSummary()} error={m.storySayWhatChangedForReviewers()} />
    </Variant>
    <Variant label={m.storyDisabled()}>
      <TextareaField label={m.storyModeratorNotes()} value={m.storyLockedWhileVoting()} disabled />
    </Variant>
  </Layout>
</Story>

<Story name="SelectField" source="forms/SelectField" description={m.storySelectFieldDescription()}>
  <Layout pattern="grid" min="card">
    <Variant label={m.storyOptionsAndPlaceholder()}>
      <SelectField
        label={m.trialCategory()}
        hint={m.storyChooseTheClosestCategory()}
        placeholder={m.storyChooseACategory()}
        options={[
          { value: "door", label: m.trialDoor() },
          { value: "utility", label: m.trialUtility() },
          { value: "farm", label: m.storyFarm(), disabled: true },
        ]}
      />
    </Variant>
    <Variant label={m.storyOptionChildrenNarrow()}>
      <SelectField label={m.storySort()} width="sm" value="new">
        <option value="new">{m.storyNewest()}</option>
        <option value="fast">{m.storyFastest()}</option>
      </SelectField>
    </Variant>
    <Variant label={m.storyError()}>
      <SelectField
        label={m.storyEdition()}
        placeholder={m.storyChooseAnEdition()}
        error={m.storyChooseTheEditionYouTestedOn()}
        options={[{ value: "java", label: m.storyJava() }]}
      />
    </Variant>
    <Variant label={m.storyDisabled()}>
      <SelectField
        label={m.storyServer()}
        disabled
        options={[{ value: "main", label: m.storyMain() }]}
      />
    </Variant>
  </Layout>
</Story>

<Story name="CheckField" source="forms/CheckField" description={m.storyCheckFieldDescription()}>
  <Layout pattern="grid" min="card">
    <Variant label={m.storyChecked()}>
      <CheckField label={m.storyIncludeBuildDimensions()} checked />
    </Variant>
    <Variant label={m.storyHint()}>
      <CheckField label={m.storyHideMyProfile()} hint={m.storyOnlyYourBuildsStayPublic()} />
    </Variant>
    <Variant label={m.storyError()}>
      <CheckField
        label={m.storyIAgreeToTheSubmissionRules()}
        error={m.storyAgreeToTheRulesToSubmit()}
      />
    </Variant>
    <Variant label={m.storyDisabled()}>
      <CheckField label={m.storyVerifiedByStaff()} checked disabled />
    </Variant>
  </Layout>
</Story>

<Story name="Switch" source="forms/Switch" description={m.storySwitchDescription()}>
  <Layout pattern="grid" min="card-wide">
    <Variant label={m.storyOff()}>
      <Switch label={m.storyShowMyIdentity()} hint={m.storyYourDiscordNameAppearsOnCredits()} />
    </Variant>
    <Variant label={m.storyOnSavingAfterAClick()}>
      <Switch
        label={m.storyRecordNotifications()}
        bind:checked={notifications}
        pending={syncing}
        onchange={startSync}
      />
    </Variant>
    <Variant label={m.storyPending()}>
      <Switch label={m.storyHideMyProfile()} checked pending />
    </Variant>
    <Variant label={m.storyError()}>
      <Switch label={m.storyEmailDigests()} error={m.storyAddAnEmailAddressFirst()} />
    </Variant>
    <Variant label={m.storyDisabled()}>
      <Switch label={m.storyStaffMode()} checked disabled />
    </Variant>
  </Layout>
</Story>

{#snippet editionQuestion()}
  <ChoiceGroup
    variant="inline"
    label={m.storyMinecraftEdition()}
    name="story-follow-up-edition"
    options={[
      { value: "java", label: m.storyJava() },
      { value: "bedrock", label: m.storyBedrock() },
    ]}
  />
{/snippet}

<Story name="ChoiceGroup" source="forms/ChoiceGroup" description={m.storyChoiceGroupDescription()}>
  <Layout pattern="grid" min="card-wide">
    <Variant label={m.storyRadioListWithDescriptions()}>
      <ChoiceGroup
        label={m.storyMinecraftEdition()}
        name="story-edition"
        bind:value={edition}
        options={[
          {
            value: "java",
            label: m.storyJava(),
            description: m.storyTestedOnAJavaServerOrClient(),
          },
          {
            value: "bedrock",
            label: m.storyBedrock(),
            description: m.storyTestedOnBedrockEdition(),
          },
          { value: "both", label: m.storyBoth(), disabled: true },
        ]}
      />
    </Variant>
    <Variant label={m.storyCheckboxesInline()}>
      <ChoiceGroup
        type="checkbox"
        variant="inline"
        label={m.storyFeatures()}
        detail={m.storyOptional()}
        name="story-features"
        bind:value={features}
        options={[
          { value: "flush", label: m.storyFlushLabel() },
          { value: "seamless", label: m.storySeamless() },
          { value: "silent", label: m.storySilent() },
        ]}
      />
    </Variant>
    <Variant label={m.storyCheckboxesAdd()}>
      <ChoiceGroup
        type="checkbox"
        label={m.storyFeatures()}
        name="story-features-add"
        bind:value={features}
        options={[
          { value: "flush", label: m.storyFlushLabel(), count: "128" },
          { value: "seamless", label: m.storySeamless(), count: "9" },
        ]}
        add={{ label: m.storyNewFeature(), name: "story-new-feature", submit: m.storyAdd() }}
      />
    </Variant>
    <Variant label={m.storyFollowUp()}>
      <ChoiceGroup
        type="checkbox"
        label={m.storyFeatures()}
        name="story-follow-up"
        value={["flush"]}
        options={[
          { value: "flush", label: m.storyFlushLabel() },
          { value: "seamless", label: m.storySeamless() },
        ]}
        followUp={{ for: ["flush"], content: editionQuestion }}
      />
    </Variant>
    <Variant label={m.storyError()}>
      <ChoiceGroup
        label={m.storyDirection()}
        name="story-direction"
        error={m.storyChooseWhichWayTheDoorOpens()}
        options={[
          { value: "in", label: m.storyInward() },
          { value: "out", label: m.storyOutward() },
        ]}
      />
    </Variant>
  </Layout>
  <Variant label={m.storyCardsInThreeColumns()}>
    <ChoiceGroup
      variant="cards"
      columns={3}
      label={m.storyWhatAreYouSubmitting()}
      name="story-category"
      bind:value={category}
      options={[
        {
          value: "door",
          label: m.storyDoor(),
          description: m.storyPistonDoorsOfAnySize(),
          icon: DoorOpen,
        },
        {
          value: "utility",
          label: m.trialUtility(),
          description: m.storyMachinesAndFarms(),
          icon: Zap,
        },
        { value: "other", label: m.storyOther(), description: m.storyAnythingElse(), icon: Box },
      ]}
    />
  </Variant>
</Story>

<Story name="FieldGroup" source="forms/FieldGroup" description={m.storyFieldGroupDescription()}>
  <Layout pattern="stack" gap="lg">
    <Variant label={m.storyRow()}>
      <FieldGroup
        label={m.storyDoorSize()}
        hint={m.storyInBlocksMeasuredFromTheOpening()}
        layout="row"
      >
        <TextField label={m.storyWidth()} inputmode="numeric" value="3" width="xs" />
        <TextField label={m.storyHeight()} inputmode="numeric" value="3" width="xs" />
        <TextField
          label={m.storyDepth()}
          detail={m.storyOptional()}
          inputmode="numeric"
          width="xs"
        />
      </FieldGroup>
    </Variant>
    <Variant label={m.storyHelp()}>
      <FieldGroup
        label={m.storyDoorSize()}
        help={{ text: m.storyDoorSizeHelp(), label: m.storyAboutDoorSize() }}
        layout="row"
      >
        <TextField label={m.storyWidth()} inputmode="numeric" value="3" width="xs" />
        <TextField label={m.storyHeight()} inputmode="numeric" value="3" width="xs" />
      </FieldGroup>
    </Variant>
    <Variant label={m.storyError()}>
      <FieldGroup label={m.storyContact()} error={m.storyGiveAtLeastOneWayToReachYou()}>
        <TextField label="Discord" />
        <TextField label={m.storyEmail()} type="email" />
      </FieldGroup>
    </Variant>
  </Layout>
</Story>

<Story name="RangeField" source="forms/RangeField" description={m.storyRangeFieldDescription()}>
  <Layout pattern="stack" gap="lg">
    <Variant label={m.storyWithUnit()}>
      <RangeField
        label={m.storyWidth()}
        hint={m.storyLeaveEitherEndEmptyForNoLimit()}
        separator={m.storyTo()}
        unit={m.storyBlocks()}
        bind:min={width}
        bind:max={widthMax}
      />
    </Variant>
    <Variant label={m.storyErrorOnOneBound()}>
      <RangeField
        label={m.storyHeight()}
        separator={m.storyTo()}
        bind:min={badMin}
        bind:max={badMax}
      />
    </Variant>
  </Layout>
</Story>

<Story name="UnitField" source="forms/UnitField" description={m.storyUnitFieldDescription()}>
  <Layout pattern="grid" min="card-wide">
    <Variant label={m.storyConverted()}>
      <UnitField
        label={m.storyOpeningTime()}
        hint={m.storyHowLongTheDoorTakesToOpen()}
        name="story-delay"
        unitName="story-delay-unit"
        units={delayUnits}
        labels={{ unit: m.storyUnit() }}
        bind:value={delay}
      />
    </Variant>
    <Variant label={m.storyError()}>
      <UnitField
        label={m.storyClosingTime()}
        name="story-close"
        unitName="story-close-unit"
        units={delayUnits}
        labels={{ unit: m.storyUnit() }}
        value={null}
        error={m.storyEnterATime()}
      />
    </Variant>
    <Variant label={m.storyApproximateToggle()}>
      <UnitField
        label={m.storyClosingTime()}
        name="story-estimate"
        unitName="story-estimate-unit"
        units={delayUnits}
        labels={{ unit: m.storyUnit() }}
        value={12}
      >
        {#snippet leading()}
          <ApproximateToggle
            label={m.storyApproximate()}
            pressed={estimate}
            onchange={(next) => (estimate = next)}
          />
        {/snippet}
      </UnitField>
    </Variant>
  </Layout>
</Story>

<Story name="FieldTable" source="forms/FieldTable" description={m.storyFieldTableDescription()}>
  <Variant label={m.storyTimings()}>
    <FieldTable
      label={m.storyTimings()}
      columns={[
        { id: "opening", label: m.storyOpening() },
        { id: "closing", label: m.storyClosing() },
      ]}
      rows={[
        { id: "time", label: m.storyTime(), cells: ["opening", "closing"] },
        { id: "reset", label: m.storyReset(), cells: ["opening"] },
      ]}
    >
      {#snippet cell(row, column)}
        <UnitField
          label={`${column} ${row}`}
          labelVisibility="hidden"
          width="full"
          name={`story-${row}-${column}`}
          unitName={`story-${row}-${column}-unit`}
          units={delayUnits}
          labels={{ unit: m.storyUnit() }}
          value={null}
        />
      {/snippet}
    </FieldTable>
  </Variant>
</Story>

<Story
  name="ErrorSummary"
  source="forms/ErrorSummary"
  description={m.storyErrorSummaryDescription()}
>
  <form
    class="grid max-w-form gap-4"
    novalidate
    onsubmit={(event) => {
      event.preventDefault();
      submitted = true;
      summaryErrors = problems();
    }}
  >
    <!-- Focus moves only after a submit, so loading the workbench doesn't jump here. -->
    <ErrorSummary
      title={m.storyFix2ProblemsToSubmit()}
      errors={summaryErrors}
      focusOnMount={submitted}
    />
    <TextField
      id="story-summary-title"
      label={m.workbenchBuildTitle()}
      error={m.workbenchEnterATitleForYourBuild()}
    />
    <TextField
      id="story-summary-width"
      label={m.trialWidth()}
      inputmode="numeric"
      width="xs"
      error={m.storyEnterTheOpeningWidth()}
    />
    <div><Button type="submit" variant="primary">{m.storySubmitForReview()}</Button></div>
  </form>
</Story>

<Story name="FormActions" source="forms/FormActions" description={m.storyFormActionsDescription()}>
  <Variant label={m.storyPrimarySecondaryAndNote()}>
    <FormActions note={m.storyPublishingIsFinalYouCanStillEditThe()}>
      {#snippet secondary()}<Button>{m.workbenchSaveDraft()}</Button>{/snippet}
      {#snippet primary()}<Button variant="primary">{m.storyPublish()}</Button>{/snippet}
    </FormActions>
  </Variant>
</Story>
