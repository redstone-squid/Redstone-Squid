<script lang="ts">
  import * as m from "@/locales/messages-review.gen";
  import CatalogueIssues from "@/features/catalogue/review/CatalogueIssues.svelte";
  import ClaimList from "@/features/catalogue/review/ClaimList.svelte";
  import CommunityTagReview from "@/features/catalogue/review/CommunityTagReview.svelte";
  import CorrectionList from "@/features/catalogue/review/CorrectionList.svelte";
  import DoorNeedList from "@/features/catalogue/review/DoorNeedList.svelte";
  import ReportList from "@/features/catalogue/review/ReportList.svelte";
  import ReviewHistory from "@/features/catalogue/review/ReviewHistory.svelte";
  import TagNameList from "@/features/catalogue/review/TagNameList.svelte";
  import VersionResultList from "@/features/catalogue/review/VersionResultList.svelte";
  import ReviewTabs from "@/features/catalogue/review/ReviewTabs.svelte";
  import QueueBar from "@/features/catalogue/review/QueueBar.svelte";
  import SubmissionMeasurements from "@/features/submissions/SubmissionMeasurements.svelte";
  import SubmissionQueue from "@/features/catalogue/review/SubmissionQueue.svelte";
  import { buildDetailScenarios } from "@/workbench/fixtures";
  import { reviewFixtures } from "@/workbench/review-fixtures";
  import Story from "./Story.svelte";

  const pageFrame = "min-w-0 rounded-md border border-dashed border-line-strong p-4";
  const queues = reviewFixtures();
</script>

<Story name="ReviewTabs" source="features/catalogue/review/ReviewTabs.svelte">
  <ReviewTabs
    counts={{ submissions: 28, attention: 0, corrections: 2, reports: 1, issues: 531, tags: 540 }}
    current="submissions"
  />
</Story>

<Story name="QueueBar" source="features/catalogue/review/QueueBar.svelte">
  <QueueBar
    status={m.reviewReasonDecision()}
    position={{ current: 1, total: 28 }}
    previousHref={null}
    nextHref="#queuebar"
    toggle={{ href: "#queuebar", hidden: false }}
  />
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
        category: "door",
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
        attachments: [
          {
            identity: "example",
            filename: "copper-bolt.zip",
            detail: m.storyUploadFailed(),
            mime: null,
          },
        ],
        images: ["/fixtures/copper-door.svg"],
        videos: [],
      }}
    />
  </fieldset>
</Story>

<Story name="SubmissionQueue" source="features/catalogue/review/SubmissionQueue.svelte">
  <SubmissionQueue
    items={queues.submissions}
    label={m.reviewTabSubmissions()}
    current={queues.submissions[0]?.id}
  />
</Story>

<Story
  name="SubmissionMeasurements"
  source="features/submissions/SubmissionMeasurements.svelte"
  inert
>
  <SubmissionMeasurements build={buildDetailScenarios().door} />
</Story>

<Story name="ReportList" source="features/catalogue/review/ReportList.svelte" inert>
  <ReportList groups={queues.reports} />
</Story>

<Story name="CorrectionList" source="features/catalogue/review/CorrectionList.svelte">
  <CorrectionList proposals={queues.corrections} label={m.reviewTabCorrections()} />
</Story>

<Story name="VersionResultList" source="features/catalogue/review/VersionResultList.svelte">
  <VersionResultList items={queues.versions} label={m.reviewTabVersions()} />
</Story>

<Story name="DoorNeedList" source="features/catalogue/review/DoorNeedList.svelte">
  <DoorNeedList items={queues.sizes} label={m.reviewTabSizes()} />
</Story>

<Story name="TagNameList" source="features/catalogue/review/TagNameList.svelte" inert>
  <TagNameList
    names={queues.names}
    choices={queues.choices}
    label={m.reviewTabTags()}
    canApprove
    canReject
  />
</Story>

<Story name="CommunityTagReview" source="features/catalogue/review/CommunityTagReview.svelte" inert>
  <CommunityTagReview management={queues.management} canRevise canReassign />
</Story>

<Story name="ClaimList" source="features/catalogue/review/ClaimList.svelte" inert>
  <ClaimList claims={queues.claims} label={m.reviewTabClaims()} canApprove canReject />
</Story>

<Story name="ReviewHistory" source="features/catalogue/review/ReviewHistory.svelte">
  <ReviewHistory items={queues.history} tab="claims" label={m.reviewHistory()} />
</Story>
