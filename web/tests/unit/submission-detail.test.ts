import { render, screen, within } from "@testing-library/svelte";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";
import ReviewHistory from "@/features/catalogue/review/ReviewHistory.svelte";
import SubmissionConversation from "@/features/submissions/SubmissionConversation.svelte";
import SubmissionVote from "@/features/submissions/SubmissionVote.svelte";
import { statusLabel } from "@/locales/review";
import { submissionScenarios } from "@/workbench/submission-fixtures";
import { changeRows, factRows } from "@/features/submissions/status";

it("labels every submission outcome", () => {
  expect(
    ["pending", "changes_requested", "approved", "rejected", "cancelled", "stale"].map(statusLabel),
  ).toEqual([
    "Awaiting review",
    "Changes requested",
    "Approved",
    "Rejected",
    "Cancelled",
    "Needs fresh review",
  ]);
});

it("labels submitted facts, keeping zero and false and reading sizes and credits", () => {
  expect(
    factRows({
      dimensions: { width: 9, height: null, depth: 4 },
      opening_time: 0,
      capture: { seamless: false, notes: null },
      tags: ["fast", "small"],
      missing: null,
      empty: [],
      credits: [{ name: "Sam" }, { name: "Alex" }],
    }),
  ).toEqual([
    { key: "dimensions", term: "Build dimensions", value: "9 × ? × 4" },
    { key: "opening_time", term: "Opening time", value: "0 gt" },
    { key: "Capture.seamless", term: "Capture · Seamless", value: "No" },
    { key: "tags", term: "Tags", value: "fast and small" },
    { key: "credits", term: "Credits", value: "Sam and Alex" },
  ]);
});

it("reads an edit's changes as diff rows, keeping values it cannot format", () => {
  expect(
    changeRows([
      { field: "dimensions", before: [9, null, 4], after: [9, 6, 4] },
      { field: "display_name", before: null, after: "Bolt" },
      { field: "links", before: [{ url: "https://a" }], after: [] },
    ]),
  ).toEqual([
    { label: "Build dimensions", before: "9 × ? × 4", after: "9 × 6 × 4", kind: "changed" },
    { label: "Title", before: null, after: "Bolt", kind: "added" },
    { label: "Links", before: '[{"url":"https://a"}]', after: null, kind: "removed" },
  ]);
});

it("puts a refused message back as it was written, still addressed to the submitter", () => {
  const { detail } = submissionScenarios().reviewer;
  render(SubmissionConversation, {
    detail,
    failure: { message: "Too long", kind: "message", signed: true, text: "Please add a video" },
  });
  expect(screen.getByRole("alert")).toHaveTextContent("Too long");
  expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue("Please add a video");
  expect(screen.getByRole("radio", { name: /Reply to the submitter/ })).toBeChecked();
  expect(screen.getByRole("checkbox", { name: /Sign as Staff/ })).toBeChecked();
});

it("says who did what in a review, with the fields a reason points at", () => {
  const { detail } = submissionScenarios().reviewer;
  render(SubmissionConversation, { detail, readOnly: true });
  const said = screen.getByRole("list", { name: "Conversation" });
  expect(within(said).getByText("Moderator asked for changes")).toBeVisible();
  expect(within(said).getByText(/Missing evidence.*Fields: Links/)).toBeVisible();
  // A note must stand out from a message, which the submitter can read.
  expect(within(said).getByText("Moderator left a note")).toBeVisible();
  expect(within(said).getAllByText("Staff only")).toHaveLength(1);
  expect(screen.queryByRole("textbox")).toBeNull();
});

it("reopens a refused decision with its reasons, and leaves the other one alone", async () => {
  const { detail, vote } = submissionScenarios().reviewer;
  render(SubmissionVote, {
    detail,
    vote,
    failure: {
      message: "The build changed",
      decision: "request_changes",
      reasons: ["missing_evidence"],
      fields: { missing_evidence: ["links"] },
      text: "Add a video",
    },
  });
  expect(screen.getByRole("alert")).toHaveTextContent("The build changed");
  const form = (name: string) => {
    const element = screen.getByRole("button", { name }).closest("form");
    if (!element) throw new Error(`${name} is outside a form.`);
    return within(element);
  };
  const changes = form("Send back for changes");
  expect(changes.getByRole("textbox")).toHaveValue("Add a video");
  expect(changes.getByRole("checkbox", { name: /^Missing evidence/ })).toBeChecked();
  expect(changes.queryByRole("checkbox", { name: /Outside the build rules/ })).toBeNull();

  await userEvent.click(screen.getByText("Reject submission", { selector: "summary *, summary" }));
  const reject = form("Reject submission");
  expect(reject.getByRole("textbox")).toHaveValue("");
  expect(reject.getByRole("checkbox", { name: /^Missing evidence/ })).not.toBeChecked();
});

it("links each past decision to its submission or its own page, and lists what it covered", () => {
  const decided = { id: 1, outcome: "approved", occurred_at: "2026-01-01T00:00:00Z" };
  const { unmount } = render(ReviewHistory, {
    tab: "claims",
    label: "Claims",
    items: [
      { ...decided, subject: "Sam", participant: "Alex", accepted: [4, 5], declined: [6] },
      { ...decided, id: 2, outcome: "rejected", build_id: 9, submission_id: "s1" },
    ],
  });
  expect(screen.getByRole("link", { name: /Sam · Alex/ })).toHaveAttribute(
    "href",
    expect.stringMatching(/tab=claims.*item=1/),
  );
  expect(screen.getByText("2 of 3 credits approved")).toBeVisible();
  expect(screen.getByRole("link", { name: "Build #6" })).toHaveAttribute("href", "/builds/6");
  expect(screen.getByRole("link", { name: "Build #9" })).toHaveAttribute("href", "/submissions/s1");
  unmount();

  render(ReviewHistory, {
    tab: "tags",
    label: "Tags",
    items: [{ ...decided, outcome: "mapped", subject: "smol", target: "Small", declined: [3] }],
  });
  expect(screen.getByText("Mapped to Small.")).toBeVisible();
  expect(screen.getByText("Unchanged")).toBeVisible();
});
