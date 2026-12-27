<script lang="ts">
  import * as m from "@/locales/messages-submissions.gen";
  import BuildVoteList from "@/features/catalogue/review/BuildVoteList.svelte";
  import CatalogueIssues from "@/features/catalogue/review/CatalogueIssues.svelte";
  import SubmissionRecords from "@/features/catalogue/records/SubmissionRecords.svelte";
  import DraftList from "@/features/submissions/DraftList.svelte";
  import FinalizationProgress from "@/features/submissions/FinalizationProgress.svelte";
  import { draftSummaries, previewScenarios, reviewVotes } from "@/workbench/submission-fixtures";
  import Story from "./Story.svelte";
  import Variant from "./Variant.svelte";

  const previews = previewScenarios();
  const categories = { door: m.storyDoorCategory() };
  const pageFrame = "min-w-0 rounded-md border border-dashed border-line-strong p-4";
</script>

<Story name="DraftList" source="features/submissions/DraftList.svelte">
  <Variant label={m.storyEveryKindOfDraft()}>
    <DraftList drafts={draftSummaries()} {categories} label={m.storyDrafts()} />
  </Variant>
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

<Story name="BuildVoteList" source="features/catalogue/review/BuildVoteList.svelte">
  <BuildVoteList label={m.reviewTabBuilds()} votes={reviewVotes()} />
</Story>

<Story
  name="CatalogueIssues"
  source="features/catalogue/review/CatalogueIssues.svelte"
  description={m.storyIssueEvidence()}
>
  <fieldset disabled class={pageFrame}>
    <CatalogueIssues
      skip="#buildvotelist"
      issue={{
        id: 1,
        revision: 3,
        title: m.storyCopperBolt55(),
        description: m.storyAFastFlush55Door(),
        credits: ["CircuitSage", "红石猫"],
        timings: { opening_time: 12, closing_time: 9, visible_opening_time: 8 },
        position: 1,
        width: 9,
        height: 7,
        depth: 4,
        reported: 256,
        calculated: 252,
        conflict: true,
        notes: [m.storyEvidenceVideoMissing()],
        sources: [{ link: "#catalogueissues", content: m.storyMotionMeasured() }],
        attachments: [{ filename: "copper-bolt.zip", detail: m.storyUploadFailed(), mime: null }],
        images: ["/fixtures/copper-door.svg"],
        videos: [],
      }}
    />
  </fieldset>
</Story>
