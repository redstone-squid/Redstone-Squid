<script lang="ts">
  import * as m from "@/locales/messages-submissions.gen";
  import SubmissionRecords from "@/features/catalogue/records/SubmissionRecords.svelte";
  import DraftList from "@/features/submissions/DraftList.svelte";
  import LaunchesField from "@/features/submissions/LaunchesField.svelte";
  import MovementsField from "@/features/submissions/MovementsField.svelte";
  import FinalizationProgress from "@/features/submissions/FinalizationProgress.svelte";
  import { draftSummaries, previewScenarios } from "@/workbench/submission-fixtures";
  import PortfolioList from "@/features/account/PortfolioList.svelte";
  import SubmissionNominations from "@/features/catalogue/creators/SubmissionNominations.svelte";
  import SubmissionList from "@/features/submissions/SubmissionList.svelte";
  import { nominationFixtures, submissionSummaries } from "@/workbench/account-fixtures";
  import type { Launch } from "@/generated/types.gen";
  import type { FieldValue } from "@/features/submissions/draft-form";
  import { buildKindLabel } from "@/locales/vocabulary.gen";
  import Story from "./Story.svelte";
  import Variant from "./Variant.svelte";

  const previews = previewScenarios();
  const categories = { door: m.storyDoorCategory() };
  const pageFrame = "min-w-0 rounded-md border border-dashed border-line-strong p-4";
  let movements = $state<FieldValue>([
    { displacement: [0, 0, 1], cycle_time: 10, push_limit: 12, pinhole_size: 18 },
  ]);
  let movementError = $state<string>();
  let launches = $state<Launch[]>([
    { steps: [{ action: "power", tick: 0, position: [0, 2, 1], duration: 2 }] },
  ]);
</script>

<Story name="DraftList" source="features/submissions/DraftList.svelte">
  <Variant label={m.storyEveryKindOfDraft()}>
    <DraftList drafts={draftSummaries()} {categories} label={m.storyDrafts()} />
  </Variant>
</Story>

<Story
  name="MovementsField"
  source="features/submissions/MovementsField.svelte"
  description={m.storyMovementsfieldDescription()}
>
  <MovementsField
    label={buildKindLabel("flying_machine")}
    error={movementError}
    value={movements}
    onedit={(next) => {
      movements = next;
      movementError = undefined;
    }}
    onerror={(message) => (movementError = message)}
  />
</Story>

<Story name="LaunchesField" source="features/submissions/LaunchesField.svelte">
  <LaunchesField value={launches} onedit={(next) => (launches = next ?? launches)} />
</Story>

<Story name="FinalizationProgress" source="features/submissions/FinalizationProgress.svelte">
  <Variant label={m.storyWaitingForFiles()}>
    <div class={pageFrame}>
      <FinalizationProgress
        title={m.storyCopperBolt55()}
        outcome={{
          draft_id: "story-draft",
          draft_revision: 3,
          status: "waiting_for_artifacts",
          issues: [],
        }}
      />
    </div>
  </Variant>
</Story>

<Story
  name="SubmissionRecords"
  source="features/catalogue/records/SubmissionRecords.svelte"
  description={m.storySubmissionrecordsDescription()}
>
  <Variant label={m.storyEveryOutcome()}>
    <div class={pageFrame}><SubmissionRecords preview={previews.outcomes} /></div>
  </Variant>
  <Variant label={m.storyFactsStillMissing()}>
    <div class={pageFrame}><SubmissionRecords preview={previews.missingFacts} /></div>
  </Variant>
</Story>

<Story name="SubmissionList" source="features/submissions/SubmissionList.svelte">
  <SubmissionList submissions={submissionSummaries()} label={m.storySubmissions()} showStatus />
</Story>

<Story name="PortfolioList" source="features/account/PortfolioList.svelte">
  <PortfolioList
    label={m.accountBuildsPublished()}
    builds={[
      { id: 1, name: m.storyCopperBolt55(), href: "#portfoliolist", roles: ["creator", "layout"] },
      { id: 2, name: m.storyObserverlessIris(), href: "#portfoliolist", roles: [] },
    ]}
  />
</Story>

<Story
  name="SubmissionNominations"
  source="features/catalogue/creators/SubmissionNominations.svelte"
>
  <SubmissionNominations nominations={nominationFixtures()} />
</Story>
