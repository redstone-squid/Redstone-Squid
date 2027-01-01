import { render, screen, within } from "@testing-library/svelte";
import { expect, it } from "vitest";
import ReviewHistory from "@/features/catalogue/review/ReviewHistory.svelte";
import SubmissionConversation from "@/features/submissions/SubmissionConversation.svelte";
import DecisionBar from "@/features/submissions/DecisionBar.svelte";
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

it("reads an edit's changes as diff rows, formatting links and version ranges", () => {
  expect(
    changeRows([
      { field: "dimensions", before: [9, null, 4], after: [9, 6, 4] },
      { field: "display_name", before: null, after: "Bolt" },
      {
        field: "version_spec",
        before: { java: { include: [{ from: "26.3.0" }] } },
        after: { java: { include: [{ from: "1.11.0", to: "1.11.0" }] } },
      },
      { field: "links", before: [{ url: "https://a" }], after: [] },
      {
        field: "draft_files",
        before: null,
        after: {
          draft_id: "d",
          media: ["m"],
          schematics: [],
          primary: null,
          selection: {
            sharing: [{ schematic_id: 4, policy: { visibility: "public_view", license: null } }],
            launches: [
              {
                schematic_id: 4,
                launches: [{ steps: [{ action: "update", tick: 0, position: [1, 0, 2] }] }],
              },
            ],
          },
        },
      },
    ]),
  ).toEqual([
    { label: "Build dimensions", before: "9 × ? × 4", after: "9 × 6 × 4", kind: "changed" },
    { label: "Title", before: null, after: "Bolt", kind: "added" },
    { label: "Minecraft versions", before: "Java 26.3.0+", after: "Java 1.11.0", kind: "changed" },
    { label: "Links", before: "https://a", after: null, kind: "removed" },
    {
      label: "Files",
      before: null,
      after: [
        "Adds 1 image or video",
        "Schematic #4: View in 3D only",
        "How to start Schematic #4: Give the block at X 1, Y 0, Z 2 a block update",
      ].join("\n"),
      kind: "added",
    },
  ]);
});

it("puts a refused message back as it was written, still about the same fact", () => {
  const { detail } = submissionScenarios().reviewer;
  render(SubmissionConversation, {
    detail,
    failure: {
      message: "Too long",
      kind: "message",
      signed: true,
      text: "Please add a video",
      field: "links",
    },
  });
  expect(screen.getByRole("alert")).toHaveTextContent("Too long");
  expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue("Please add a video");
  expect(screen.getByRole("combobox", { name: "About" })).toHaveValue("links");
  expect(screen.getByRole("checkbox", { name: /Sign as Staff/ })).toBeChecked();
});

it("says who did what in a review, with the fields a reason points at", () => {
  const { detail } = submissionScenarios().reviewer;
  render(SubmissionConversation, { detail, readOnly: true });
  const said = screen.getByRole("list", { name: "Timeline" });
  expect(said).toHaveTextContent("Moderator (staff) asked for changes");
  expect(within(said).getByText(/Missing evidence.*Fields: Links/)).toBeVisible();
  // The edit says what it changed, and a comment made before it shows both values.
  expect(said).toHaveTextContent("Moderator (staff) edited it: version 2");
  expect(said).toHaveTextContent(/About Build dimensions.*changed since:\s*9 × 7 × 5\s*9 × 7 × 4/);
  // A note must stand out from a message, which the submitter can read.
  expect(said).toHaveTextContent("Moderator (staff) left a note");
  expect(within(said).getAllByText("Staff only")).toHaveLength(1);
  expect(screen.queryByRole("textbox")).toBeNull();
});

it("keeps a refused decision's reasons and message, and leaves the other one alone", () => {
  const { detail, vote } = submissionScenarios().reviewer;
  render(DecisionBar, {
    detail,
    vote,
    failure: {
      decision: {
        message: "The build changed",
        decision: "request_changes",
        reasons: ["missing_evidence"],
        text: "Add a video",
      },
    },
  });
  expect(screen.getByRole("alert")).toHaveTextContent("The build changed");
  const form = (value: string) => {
    const element = document.querySelector<HTMLElement>(`form:has([value=${value}])`);
    if (!element) throw new Error(`No form to ${value}.`);
    return within(element);
  };
  const hidden = { hidden: true };
  const changes = form("request_changes");
  expect(changes.getByRole("textbox", hidden)).toHaveValue("Add a video");
  expect(changes.getByRole("checkbox", { name: "Missing evidence", ...hidden })).toBeChecked();
  expect(changes.queryByRole("checkbox", { name: "Not allowed", ...hidden })).toBeNull();
  const reject = form("reject");
  expect(reject.getByRole("textbox", hidden)).toHaveValue("");
  expect(reject.getByRole("checkbox", { name: "Missing evidence", ...hidden })).not.toBeChecked();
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
