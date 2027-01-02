<script lang="ts">
  import * as m from "@/locales/messages-review.gen";
  import PeopleList from "@/features/catalogue/review/PeopleList.svelte";
  import { suggestionFixtures } from "@/workbench/account-fixtures";
  import CommunityTagReview from "@/features/catalogue/review/CommunityTagReview.svelte";
  import CorrectionReview from "@/features/catalogue/review/CorrectionReview.svelte";
  import ReportList from "@/features/catalogue/review/ReportList.svelte";
  import ReviewHistory from "@/features/catalogue/review/ReviewHistory.svelte";
  import TagNameList from "@/features/catalogue/review/TagNameList.svelte";
  import VersionResultList from "@/features/catalogue/review/VersionResultList.svelte";
  import ReviewTabs from "@/features/catalogue/review/ReviewTabs.svelte";
  import BuildQuestion from "@/features/catalogue/review/BuildQuestion.svelte";
  import CleanupList from "@/features/catalogue/review/CleanupList.svelte";
  import DuplicateReview from "@/features/catalogue/review/DuplicateReview.svelte";
  import FileSorter from "@/features/catalogue/review/FileSorter.svelte";
  import OneOffNames from "@/features/catalogue/review/OneOffNames.svelte";
  import QueueBar from "@/features/catalogue/review/QueueBar.svelte";
  import SubmissionQueue from "@/features/catalogue/review/SubmissionQueue.svelte";
  import { buildDetailScenarios } from "@/workbench/fixtures";
  import { reviewFixtures } from "@/workbench/review-fixtures";
  import Story from "./Story.svelte";

  const queues = reviewFixtures();
</script>

<Story name="FileSorter" source="features/catalogue/review/FileSorter.svelte" inert>
  <FileSorter
    draft="00000000-0000-4000-8000-000000000001"
    sources={[{ link: "https://discord.com/channels/1/2/3", content: m.storyAFastFlush55Door() }]}
    files={["one", "two"].map((identity) => ({
      identity,
      filename: `${identity}.webp`,
      mime: "image/webp",
      state: identity === "one" ? ("ready" as const) : ("processing" as const),
      src: "/fixtures/copper-door.svg",
      candidates: [1, 2],
      build: 1,
      revision: 1,
    }))}
    builds={[buildDetailScenarios().door, { ...buildDetailScenarios().extender, id: 2 }]}
  />
</Story>

<Story name="CleanupList" source="features/catalogue/review/CleanupList.svelte">
  <CleanupList
    label={m.reviewTabFiles()}
    rows={[1, 2].map((id) => ({
      id: String(id),
      title: "CircuitSage",
      detail: m.filesListed({ files: 4, builds: 3 }),
      date: "2024-07-27",
      href: "#cleanuplist",
      current: id === 1,
    }))}
  />
</Story>

<Story name="BuildQuestion" source="features/catalogue/review/BuildQuestion.svelte" inert>
  <BuildQuestion build={buildDetailScenarios().door} issue={null} needs={["volume"]} canMerge />
</Story>

<Story name="OneOffNames" source="features/catalogue/review/OneOffNames.svelte" inert>
  <OneOffNames
    names={[
      {
        kind: "restriction",
        name: "Full-seamles",
        build: buildDetailScenarios().door,
        suggestions: ["full_seamless"],
        excerpt: { before: "3x3 door, ", name: "full-seamles", after: ", 81 blocks" },
      },
    ]}
    choices={{
      restriction: [{ key: "full_seamless", name: "Full Seamless", aliases: [] }],
      pattern: [],
      showcase: [],
    }}
    canApprove
    canReject
  />
</Story>

<Story name="DuplicateReview" source="features/catalogue/review/DuplicateReview.svelte" inert>
  <DuplicateReview
    first={buildDetailScenarios().door}
    second={{ ...buildDetailScenarios().door, id: 2 }}
  />
</Story>

<Story name="ReviewTabs" source="features/catalogue/review/ReviewTabs.svelte">
  <ReviewTabs
    counts={{
      submissions: 28,
      reports: 1,
      files: 162,
      questions: 0,
      tags: 540,
    }}
    current="submissions"
  />
</Story>

<Story name="QueueBar" source="features/catalogue/review/QueueBar.svelte">
  <QueueBar
    views={[
      { label: m.reviewViewOpen(), href: "#queuebar", current: true },
      { label: m.reviewViewAuthor(), href: "#queuebar-author", current: false },
      { label: m.reviewViewDecided(), href: "#queuebar-decided", current: false },
    ]}
    status={m.reviewReasonDecision()}
    position={{ current: 1, total: 28 }}
    previousHref={null}
    nextHref="#queuebar"
    toggle={{ href: "#queuebar", hidden: false }}
  />
</Story>

<Story name="SubmissionQueue" source="features/catalogue/review/SubmissionQueue.svelte">
  <SubmissionQueue
    items={queues.submissions}
    label={m.reviewTabSubmissions()}
    current={queues.submissions[0]?.id}
  />
</Story>

<Story name="ReportList" source="features/catalogue/review/ReportList.svelte" inert>
  <ReportList groups={queues.reports} />
</Story>

<Story name="CorrectionReview" source="features/catalogue/review/CorrectionReview.svelte" inert>
  <CorrectionReview {...queues.correction} />
</Story>

<Story name="VersionResultList" source="features/catalogue/review/VersionResultList.svelte">
  <VersionResultList items={queues.versions} label={m.reviewTabVersions()} />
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

<Story name="PeopleList" source="features/catalogue/review/PeopleList.svelte" inert>
  <PeopleList
    suggestions={[suggestionFixtures().pending, suggestionFixtures().merge]}
    label={m.personTab()}
    canApprove
    canReject
  />
</Story>

<Story name="ReviewHistory" source="features/catalogue/review/ReviewHistory.svelte">
  <ReviewHistory items={queues.history} tab="people" label={m.reviewHistory()} />
</Story>
