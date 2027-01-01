import { render, screen, waitFor, within } from "@testing-library/svelte";
import userEvent from "@testing-library/user-event";
import { omit } from "es-toolkit";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import DraftAttachments from "@/features/submissions/DraftAttachments.svelte";
import BuildPickerField from "@/features/submissions/BuildPickerField.svelte";
import CreditsField from "@/features/submissions/CreditsField.svelte";
import PartialDateField from "@/features/submissions/PartialDateField.svelte";
import DraftEditor from "@/features/submissions/DraftEditor.svelte";
import DraftField from "@/features/submissions/DraftField.svelte";
import TagsField from "@/features/submissions/TagsField.svelte";
import { DraftForm } from "@/features/submissions/draft-form";
import { finalizedPath } from "@/features/submissions/finalization";
import type {
  DraftChangeRequest,
  FormFieldResponse,
  SchematicFieldSuggestion,
  StoredDraftResponse,
} from "@/generated/types.gen";
import { draftEditorScenarios } from "@/workbench/submission-fixtures";

const baseUrl = "https://test.invalid";

/** A fixture value the test relies on, failing loudly if the fixture lost it. */
function given<T>(value: T | undefined): T {
  if (value === undefined) throw new Error("The fixture is missing a value this test needs.");
  return value;
}
const server = setupServer(
  http.get(`${baseUrl}/v1/auth/csrf`, () => HttpResponse.json({ csrf_token: "token" })),
);
beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
afterEach(() => {
  server.resetHandlers();
  sessionStorage.clear();
  vi.useRealTimers();
});
afterAll(() => server.close());

// Fixtures name things through messages, which read the locale the setup sets per test.
let scenarios: ReturnType<typeof draftEditorScenarios>;
beforeEach(() => {
  scenarios = draftEditorScenarios();
});
const drafts = `${baseUrl}/v1/submissions/drafts/story-draft`;

/** Answer draft changes by applying them, and record what was sent. */
function acceptChanges(draft: StoredDraftResponse) {
  const sent: DraftChangeRequest[] = [];
  let answers = { ...draft.answers };
  server.use(
    http.post(`${drafts}/changes`, async ({ request }) => {
      const body = (await request.json()) as DraftChangeRequest;
      sent.push(body);
      for (const op of body.operations) {
        if (op.kind === "set") answers = { ...answers, [op.field_id]: op.value ?? null };
        else
          answers = Object.fromEntries(
            Object.entries(answers).filter(([id]) => id !== op.field_id),
          );
      }
      return HttpResponse.json({
        draft: { ...draft, revision: body.base_revision + 1, answers },
        replayed: false,
      });
    }),
  );
  return sent;
}

describe("DraftForm", () => {
  const form = () => {
    const { manifest, options, draft } = scenarios.submission;
    return new DraftForm(manifest, draft, options);
  };

  it("shows a conditional field only while its rule holds", () => {
    const license = given(form().field("schematic_license"));
    expect(form().visible(license, {})).toBe(false);
    expect(form().visible(license, { schematic_visibility: "public_download" })).toBe(true);
  });

  it("shows an edit only the fields its source answers hold, answered or not", () => {
    const { manifest, draft, options } = scenarios.edit;
    expect(new DraftForm(manifest, draft, options).field("capture_width")).toBeDefined();

    // A field the viewer may not see, such as the server location, is missing from the source.
    const source = omit(draft.source_answers ?? {}, ["capture_width"]);
    expect(
      new DraftForm(manifest, { ...draft, source_answers: source }, options).field("capture_width"),
    ).toBeUndefined();
  });

  it("holds back a completion date until it is a real year, month or day", () => {
    const date = given(form().field("completion_date"));
    expect(form().check(date, "2019-0")).toBe("Enter a year, a year and month, or a full date.");
    expect(form().check(date, "2019-02-30")).not.toBeNull();
    expect(form().check(date, "2019-03")).toBeNull();
    expect(form().display(date, "2019-03")).toBe("March 2019");
  });

  it("reports out-of-bounds values with the field's limits", () => {
    expect(form().check(given(form().field("opening_width")), 600)).toBe("Must be at most 512.");
    expect(form().check(given(form().field("display_name")), "x".repeat(121))).toBe(
      "Must be at most 120 characters.",
    );
    expect(form().check(given(form().field("opening_width")), 4)).toBeNull();
    expect(form().issue("below_minimum", form().field("opening_width"))).toBe(
      "Must be at least 1.",
    );
  });

  it("lists an edit's changes in words", () => {
    expect(
      form().changes(
        { opening_time: 8, door_orientation: "door", credits: [] },
        {
          opening_time: 30,
          door_orientation: "skydoor",
          credits: [{ name: "Sam", role: "designer", display_role: "Layout" }],
        },
      ),
    ).toEqual([
      { label: "Door type", before: "Door", after: "Skydoor", kind: "changed" },
      { label: "Opening time", before: "8 gt", after: "30 gt", kind: "changed" },
      { label: "Credits", before: null, after: "Sam (Designer: Layout)", kind: "added" },
    ]);
  });
});

it("keeps a credit's identity while its part changes, and drops the part once cleared", async () => {
  const onedit = vi.fn();
  const linked = { name: "Sam", role: "creator", subject: "42", credit_id: "c1" };
  render(CreditsField, { label: "Credits", value: [linked], onedit });
  screen.getByRole("button", { name: "Person 1" }).focus();
  await userEvent.keyboard("{Enter}");
  await userEvent.click(await screen.findByText("Their part"));
  const part = screen.getByRole("textbox", { name: /Their part/ });

  await userEvent.type(part, "ROM");
  expect(onedit).toHaveBeenLastCalledWith([{ ...linked, display_role: "ROM" }]);
  await userEvent.clear(part);
  expect(onedit).toHaveBeenLastCalledWith([linked]);
});

it("follows a finalization to the submission or the published build", () => {
  expect(finalizedPath({ build_id: 4, revision: 2, review_vote_id: null })).toBe("/builds/4");
  expect(finalizedPath({ build_id: 4, revision: 2, review_vote_id: 9, submission_id: "s1" })).toBe(
    "/submissions/s1",
  );
  expect(
    finalizedPath({
      draft_id: "d",
      draft_revision: 1,
      status: "waiting_for_artifacts",
      issues: [],
    }),
  ).toBeNull();
});

describe("DraftEditor", () => {
  it("saves an edition before its release, then the releases it works from and breaks in", async () => {
    const scenario = scenarios.edit;
    const sent = acceptChanges(scenario.draft);
    render(DraftEditor, { baseUrl, categoryLabel: "Door", ...scenario });
    await userEvent.click(screen.getByRole("checkbox", { name: "Bedrock" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "Java" }));
    await vi.waitFor(() =>
      expect(sent.flatMap((change) => change.operations)).toContainEqual(
        expect.objectContaining({
          field_id: "version_spec",
          value: { bedrock: {} },
        }),
      ),
    );
    const release = screen.getByRole("combobox", { name: "From" });
    await userEvent.click(release);
    expect(screen.queryByRole("option", { name: "1.21.4" })).toBeNull();
    await userEvent.type(release, "1.21.50");
    await userEvent.click(await screen.findByText("1.21.50", { selector: "span" }));
    await vi.waitFor(() =>
      expect(sent.flatMap((change) => change.operations)).toContainEqual(
        expect.objectContaining({
          field_id: "version_spec",
          value: {
            bedrock: { include: [{ from: "1.21.50", to: "1.21.50" }] },
          },
        }),
      ),
    );
  });

  it("saves separate version ranges", async () => {
    const sent = acceptChanges(scenarios.edit.draft);
    render(DraftEditor, { baseUrl, categoryLabel: "Door", ...scenarios.edit });
    expect(screen.getByRole("combobox", { name: "To" })).toHaveValue("1.20.6");
    await userEvent.type(given(screen.getAllByRole("combobox", { name: "From" })[1]), "1.21.4");
    await userEvent.click(await screen.findByText("1.21.4", { selector: "span" }));
    await vi.waitFor(() =>
      expect(sent.flatMap((change) => change.operations)).toContainEqual(
        expect.objectContaining({
          value: {
            java: {
              include: [
                { from: "1.20.6", to: "1.20.6" },
                { from: "1.21.4", to: "1.21.4" },
              ],
            },
          },
        }),
      ),
    );
  });

  it("removes only incompatible tags when correcting an edition", async () => {
    const scenario = scenarios.edit;
    const tagSection = given(
      scenarios.submission.manifest.common_sections.find((section) => section.id === "tags"),
    );
    const draft = {
      ...scenario.draft,
      answers: { ...scenario.draft.answers, restrictions: ["observerless", "slimeless"] },
      source_answers: {
        ...scenario.draft.source_answers,
        ...Object.fromEntries(tagSection.fields.map((field) => [field.id, null])),
      },
    };
    const sent = acceptChanges(draft);
    render(DraftEditor, {
      baseUrl,
      categoryLabel: "Door",
      ...scenario,
      draft,
      manifest: {
        ...scenario.manifest,
        common_sections: [
          ...scenario.manifest.common_sections.filter((section) => section.id !== "tags"),
          tagSection,
        ],
      },
      options: {
        ...scenario.options,
        approved_restrictions: scenario.options.approved_restrictions.map((option) => ({
          ...option,
          edition: option.value === "observerless" ? ("Java" as const) : null,
        })),
      },
      edit: {
        ...scenario.edit,
        href: "/builds/1",
        testedReleases: [{ edition: "Java", label: "Java 1.21.4" }],
      },
    });
    await userEvent.click(screen.getByRole("checkbox", { name: "Bedrock" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "Java" }));
    await userEvent.click(screen.getByRole("button", { name: "Remove incompatible tags" }));
    await vi.waitFor(() =>
      expect(sent.flatMap((change) => change.operations)).toContainEqual(
        expect.objectContaining({ field_id: "restrictions", value: ["slimeless"] }),
      ),
    );
  });

  it("lists missing answers on submit instead of submitting", async () => {
    let started = false;
    server.use(http.post(`${drafts}/attempts`, () => ((started = true), HttpResponse.json({}))));
    render(DraftEditor, { baseUrl, categoryLabel: "Door", ...scenarios.submission });
    await userEvent.click(screen.getByRole("button", { name: "Submit" }));
    const summary = await screen.findByRole("alert");
    expect(
      within(summary).getByRole("link", {
        name: "What people can do with the schematic: Required.",
      }),
    ).toHaveAttribute("href", "#field-schematic_visibility");
    expect(started).toBe(false);
  });

  it("keeps an out-of-bounds value out of the draft until it is fixed", async () => {
    const sent = acceptChanges(scenarios.submission.draft);
    render(DraftEditor, { baseUrl, categoryLabel: "Door", ...scenarios.submission });
    const user = userEvent.setup();
    const width = screen.getByRole("textbox", { name: /Door width/ });
    await user.clear(width);
    await user.type(width, "600");
    await user.tab();
    expect(screen.getByText("Must be at most 512.")).toBeVisible();
    expect(sent.flatMap((change) => change.operations)).not.toContainEqual(
      expect.objectContaining({ field_id: "opening_width", value: 600 }),
    );
    await user.clear(width);
    await user.type(width, "5");
    await user.tab();
    await vi.waitFor(() =>
      expect(sent.at(-1)?.operations).toEqual([
        expect.objectContaining({ field_id: "opening_width", kind: "set", value: 5 }),
      ]),
    );
    expect(screen.queryByText("Must be at most 512.")).toBeNull();
  });

  it("shows the issues that stopped a submission on their fields, and lets it be tried again", async () => {
    const draft = { ...scenarios.submission.draft, progress: { sections: [], missing: [] } };
    let attempts = 0;
    server.use(
      http.post(`${drafts}/attempts`, () => {
        attempts += 1;
        return HttpResponse.json(
          {
            draft_id: draft.id,
            draft_revision: 3,
            status: "needs_attention",
            issues: [
              { field_id: "opening_width", reason: "above_maximum" },
              { field_id: "schematic", reason: "schematic_required" },
            ],
          },
          { status: 202 },
        );
      }),
    );
    render(DraftEditor, { baseUrl, categoryLabel: "Door", ...scenarios.submission, draft });
    await userEvent.click(screen.getByRole("button", { name: "Submit" }));
    const summary = await screen.findByRole("alert");
    expect(
      within(summary).getByRole("link", { name: "Door width: Must be at most 512." }),
    ).toBeVisible();
    expect(within(summary).getByRole("link", { name: "Upload a schematic." })).toHaveAttribute(
      "href",
      "#draft-files",
    );
    await userEvent.click(screen.getByRole("button", { name: "Submit" }));
    await vi.waitFor(() => expect(attempts).toBe(2));
  });

  it("shows an edit's changes against the published build", () => {
    render(DraftEditor, { baseUrl, categoryLabel: "Door", ...scenarios.edit });
    const changes = screen.getByRole("table", { name: /Changes to/ });
    expect(within(changes).getByRole("row", { name: /Opening time/ })).toHaveTextContent(
      /8 gt.*7 gt/,
    );
  });

  it("submits selected removals and an explicit license for added schematics", async () => {
    const { edit, draft, manifest, options } = scenarios.edit;
    let sent: unknown;
    server.use(
      http.post(`${drafts}/attempts`, async ({ request }) => {
        sent = await request.json();
        return HttpResponse.json({ status: "needs_attention", issues: [] }, { status: 202 });
      }),
    );
    render(DraftEditor, {
      baseUrl,
      categoryLabel: "Door",
      draft,
      manifest,
      options,
      files: scenarios.submission.files,
      edit: {
        ...edit,
        media: [{ kind: "video", url: "/old-video", upload_id: "old-video", alt: "Demonstration" }],
        sharing: scenarios.submission.manifest.common_sections.flatMap((s) => s.fields),
      },
    });
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Remove Demonstration" }));
    const changes = screen.getByRole("table", { name: /Changes to/ });
    expect(within(changes).getByText("Demonstration")).toBeVisible();
    expect(within(changes).getByText("copper-bolt.schem")).toBeVisible();
    await user.selectOptions(
      screen.getByRole("combobox", { name: "What people can do with the schematic" }),
      "public_download",
    );
    await user.click(screen.getByRole("button", { name: "Submit changes for review" }));
    expect(sent).toBeUndefined();
    await user.selectOptions(
      screen.getByRole("combobox", { name: "Schematic license" }),
      "cc_by_4_0",
    );
    await user.click(screen.getByRole("checkbox", { name: /permission to publish/ }));
    await user.click(screen.getByRole("button", { name: "Submit changes for review" }));
    await vi.waitFor(() =>
      expect(sent).toMatchObject({
        files: {
          remove_media: ["old-video"],
          remove_schematics: [],
          schematic_policy: {
            visibility: "public_download",
            license: "cc_by_4_0",
            rights_attested: true,
          },
        },
      }),
    );
  });

  it("withdraws, relicenses and offers publishing only to a file's licensor", async () => {
    const { edit, draft, manifest, options } = scenarios.edit;
    let sent: unknown;
    server.use(
      http.post(`${drafts}/attempts`, async ({ request }) => {
        sent = await request.json();
        return HttpResponse.json({ status: "needs_attention", issues: [] }, { status: 202 });
      }),
    );
    const schematic = (id: number, sharing: "public" | "reviewers", canLicense: boolean) => ({
      id,
      primary: id === 4,
      attached_at: "2026-01-01T00:00:00Z",
      format: "litematic",
      sharing,
      license: sharing === "public" ? ("cc0_1_0" as const) : null,
      can_license: canLicense,
      launches: [],
      download_url: sharing === "public" ? `/schematics/${id}` : null,
    });
    render(DraftEditor, {
      baseUrl,
      categoryLabel: "Door",
      draft,
      manifest,
      options,
      files: scenarios.submission.files,
      edit: {
        ...edit,
        schematics: [
          schematic(4, "public", true),
          schematic(5, "reviewers", false),
          schematic(6, "public", false),
          schematic(7, "public", true),
        ],
        sharing: scenarios.submission.manifest.common_sections.flatMap((s) => s.fields),
      },
    });
    const user = userEvent.setup();
    const action = (id: number) =>
      screen.getByRole("combobox", { name: `What happens to Schematic #${id}` });
    expect(screen.queryByRole("combobox", { name: "What happens to Schematic #5" })).toBeNull();
    expect(screen.getByText(/Only the person who uploaded or published this file/)).toBeVisible();

    await user.selectOptions(action(6), "withdraw");
    expect(screen.getByText(/may still use it under CC0/)).toBeVisible();
    await user.selectOptions(action(7), "view");
    await user.selectOptions(action(4), "publish");
    await user.selectOptions(
      screen.getByRole("combobox", { name: "License for Schematic #4" }),
      "cc_by_4_0",
    );
    await user.click(screen.getByRole("button", { name: "Submit changes for review" }));
    expect(sent).toBeUndefined();
    for (const rights of screen.getAllByRole("checkbox", { name: /permission to publish/ }))
      await user.click(rights);
    const changes = screen.getByRole("table", { name: /Changes to/ });
    expect(within(changes).getByText("Sharing of Schematic #6")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Submit changes for review" }));
    await vi.waitFor(() =>
      expect(sent).toMatchObject({
        files: {
          remove_schematics: [],
          sharing: [
            {
              schematic_id: 4,
              policy: {
                visibility: "public_download",
                license: "cc_by_4_0",
                rights_attested: true,
              },
            },
            {
              schematic_id: 6,
              policy: { visibility: "reviewer_only", license: null, rights_attested: false },
            },
            {
              schematic_id: 7,
              policy: { visibility: "public_view", license: null, rights_attested: true },
            },
          ],
        },
      }),
    );
  });

  it("lets only the owner submit a shared draft", () => {
    const draft = {
      ...scenarios.submission.draft,
      viewer: { role: "editor" as const, can_edit: true, can_discard: false },
    };
    render(DraftEditor, { baseUrl, categoryLabel: "Door", ...scenarios.submission, draft });
    expect(screen.queryByRole("button", { name: "Submit" })).toBeNull();
    expect(screen.getByText("Only the person who started this draft can submit it.")).toBeVisible();
  });
});

describe("DraftAttachments", () => {
  const files = () => scenarios.submission.files;
  const props = () => ({
    baseUrl,
    draftId: "story-draft",
    ...files(),
    describe: () => null,
    onapply: () => undefined,
  });
  const lists = () => [
    http.get(`${drafts}/schematics`, () => HttpResponse.json(files().schematics)),
    http.get(`${drafts}/media`, () => HttpResponse.json(files().media)),
  ];

  it("uploads each file with its type and retries with the same key", async () => {
    const requests: { type: string | null; key: string | null }[] = [];
    let failNext = true;
    server.use(
      ...lists(),
      http.put(`${drafts}/schematics/:upload`, ({ request }) => {
        requests.push({
          type: request.headers.get("Content-Type"),
          key: request.headers.get("Idempotency-Key"),
        });
        return HttpResponse.json({});
      }),
      http.post(`${drafts}/media/:kind`, ({ request }) => {
        requests.push({
          type: request.headers.get("Content-Type"),
          key: request.headers.get("Idempotency-Key"),
        });
        if (failNext) {
          failNext = false;
          return HttpResponse.error();
        }
        return HttpResponse.json({});
      }),
    );
    render(DraftAttachments, props());
    const user = userEvent.setup();
    await user.upload(
      screen.getByLabelText("Schematic, images and videos"),
      new File(["s"], "door.schem"),
    );
    await user.upload(
      screen.getByLabelText("Schematic, images and videos"),
      new File(["v"], "door.mp4", { type: "video/mp4" }),
    );
    await user.click(await screen.findByRole("button", { name: /Try again/ }));
    await vi.waitFor(() => expect(requests).toHaveLength(3));
    expect(requests.map((request) => request.type)).toEqual([
      "application/octet-stream",
      "video/mp4",
      "video/mp4",
    ]);
    expect(requests[2]?.key).toBe(requests[1]?.key);
  });

  it("discards a removed file only after its undo window", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const discarded: string[] = [];
    server.use(
      ...lists(),
      http.delete(`${drafts}/media/:upload`, ({ params }) => {
        discarded.push(String(params.upload));
        return new HttpResponse(null, { status: 204 });
      }),
    );
    render(DraftAttachments, props());
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    await user.click(screen.getByRole("button", { name: "Remove Image 1" }));
    await user.click(screen.getByRole("button", { name: /Undo/ }));
    await vi.advanceTimersByTimeAsync(10_000);
    expect(discarded).toEqual([]);
    await user.click(screen.getByRole("button", { name: "Remove Image 1" }));
    await vi.advanceTimersByTimeAsync(10_000);
    await vi.waitFor(() => expect(discarded).toEqual(["front"]));
  });

  it("offers the main schematic's measurements for the form", async () => {
    const schematics = [{ ...given(files().schematics[0]), primary: true }];
    server.use(
      http.get(`${drafts}/schematics/door/suggestions`, () =>
        HttpResponse.json({
          upload_id: "door",
          state: "ready",
          draft_revision: 3,
          suggestions: [{ field_id: "capture_width", value: 9, evidence: "bounds" }],
        }),
      ),
    );
    const onapply = vi.fn();
    render(DraftAttachments, {
      ...props(),
      schematics,
      describe: (suggestion: SchematicFieldSuggestion) => ({
        label: "Build width",
        value: JSON.stringify(suggestion.value),
      }),
      onapply,
    });
    expect(await screen.findByText("Build width")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Use these values" }));
    expect(onapply).toHaveBeenCalledWith([
      { field_id: "capture_width", value: 9, evidence: "bounds" },
    ]);
  });
});

describe("draft fields", () => {
  const field = (overrides: Partial<FormFieldResponse>): FormFieldResponse => ({
    ...given(given(scenarios.submission.manifest.common_sections[0]).fields[0]),
    ...overrides,
  });
  const renderField = (overrides: Partial<FormFieldResponse>, value: unknown = null) => {
    const onedit = vi.fn();
    const target = field(overrides);
    const { manifest, draft } = scenarios.submission;
    const form = new DraftForm(
      {
        ...manifest,
        common_sections: [{ id: "only", title: "Only", fields: [target] }],
        categories: [],
      },
      draft,
      { tags: TAGS },
    );
    render(DraftField, {
      form,
      field: target,
      value: value as never,
      choices: form.options(target),
      onedit,
      onerror: () => undefined,
    });
    return onedit;
  };
  const TAGS = [
    { value: "seamless", label: "Seamless", value_type: null },
    { value: "ticks", label: "Tick count", value_type: "numeric" as const },
  ];

  it("saves a timing typed in seconds as game ticks, and refuses part of a tick", async () => {
    const onedit = renderField({
      id: "opening_time",
      label: "Opening time",
      control: "duration",
      value_kind: "game_ticks",
    });
    const user = userEvent.setup();
    await user.selectOptions(screen.getByRole("combobox", { name: "Unit" }), "s");
    await user.type(screen.getByRole("textbox", { name: /Opening time/ }), "1.5");
    expect(onedit).toHaveBeenLastCalledWith(30, "idle");
    await user.type(screen.getByRole("textbox", { name: /Opening time/ }), "3");
    expect(screen.getByText("Enter a whole number of game ticks.")).toBeVisible();
  });

  it("saves one name per line as a list", async () => {
    const onedit = renderField({
      id: "restriction_proposals",
      label: "Other restrictions",
      value_kind: "string_list",
    });
    await userEvent.type(
      screen.getByRole("textbox", { name: /Other restrictions/ }),
      "a{Enter}{Enter}b",
    );
    expect(onedit).toHaveBeenLastCalledWith(["a", "b"], "idle");
  });

  it("saves a link with the kind its address suggests", async () => {
    const onedit = renderField({
      id: "links",
      label: "Links",
      control: "links",
      value_kind: "link_list",
    });
    await userEvent.type(screen.getByRole("textbox", { name: "Address" }), "https://youtu.be/abc");
    expect(onedit).toHaveBeenLastCalledWith(
      [{ url: "https://youtu.be/abc", kind: "video" }],
      "idle",
    );
  });

  it("saves a name missing from the picker as a proposal, not a choice", async () => {
    const onedit = vi.fn();
    const proposed = vi.fn();
    const target = field({
      id: "restrictions",
      label: "Restrictions",
      control: "multi_choice",
      value_kind: "string_list",
      option_source: "tags",
    });
    const { manifest, draft } = scenarios.submission;
    const form = new DraftForm(
      {
        ...manifest,
        common_sections: [{ id: "only", title: "Only", fields: [target] }],
        categories: [],
      },
      draft,
      { tags: TAGS },
    );
    render(DraftField, {
      form,
      field: target,
      value: ["seamless"],
      choices: form.options(target),
      onedit,
      onerror: () => undefined,
      proposals: { names: [], onchange: proposed },
    });
    await userEvent.type(screen.getByRole("combobox", { name: /Restrictions/ }), "Hand-wired");
    await userEvent.click(await screen.findByText("Propose “Hand-wired”"));
    expect(onedit).toHaveBeenLastCalledWith(["seamless"], "now");
    expect(proposed).toHaveBeenLastCalledWith(["Hand-wired"]);
  });

  it("saves a checkbox at once", async () => {
    const onedit = renderField({
      id: "details_verified",
      label: "I’ve verified all the build details",
      control: "boolean",
      value_kind: "boolean",
    });
    await userEvent.click(
      screen.getByRole("checkbox", { name: "I’ve verified all the build details" }),
    );
    expect(onedit).toHaveBeenLastCalledWith(true, "now");
  });

  it("keeps a credit's linked identity until its name changes", async () => {
    const linked = { name: "Sam", role: "creator", kind: "discord", subject: "42" };
    const onedit = renderField(
      { id: "credits", label: "Credits", control: "credits", value_kind: "credit_list" },
      [linked],
    );
    const user = userEvent.setup();
    await user.selectOptions(screen.getByRole("combobox", { name: "Role" }), "designer");
    expect(onedit).toHaveBeenLastCalledWith([{ ...linked, role: "designer" }], "idle");
    await user.type(given(screen.getAllByRole("combobox", { name: "Name" })[0]), "my");
    expect(onedit).toHaveBeenLastCalledWith([{ name: "Sammy", role: "designer" }], "idle");
    await user.type(given(screen.getAllByRole("combobox", { name: "Name" })[1]), "Alex");
    expect(onedit).toHaveBeenLastCalledWith(
      [
        { name: "Sammy", role: "designer" },
        { name: "Alex", role: "creator" },
      ],
      "idle",
    );
  });
});

describe("DraftEditor states", () => {
  it("fills empty answers from an added schematic, and undoes it for good", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const sent = acceptChanges(scenarios.submission.draft);
    const files = scenarios.submission.files;
    server.use(
      http.put(`${drafts}/schematics/:upload`, () => HttpResponse.json({})),
      http.get(`${drafts}/schematics`, () =>
        HttpResponse.json([{ ...given(files.schematics[0]), primary: true }]),
      ),
      http.get(`${drafts}/media`, () =>
        // Still processing, so the page keeps reloading the files.
        HttpResponse.json({
          ...files.media,
          media: [{ ...given(files.media.media[0]), status: "processing" }],
        }),
      ),
      http.get(`${drafts}/schematics/door/suggestions`, () =>
        HttpResponse.json({
          upload_id: "door",
          state: "ready",
          draft_revision: 3,
          suggestions: [
            { field_id: "capture_width", value: 9, evidence: "bounds" },
            // The draft already says 2, so its answer stays.
            { field_id: "opening_width", value: 5, evidence: "opening" },
          ],
        }),
      ),
      http.get(`${drafts}/schematics/door/lookalikes`, () =>
        HttpResponse.json([{ build_id: 12, title: "Thunderbolt", tier: "near" }]),
      ),
    );
    render(DraftEditor, {
      baseUrl,
      categoryLabel: "Door",
      ...scenarios.submission,
      files: { ...files, schematics: [] },
    });
    await user.upload(
      screen.getByLabelText("Schematic, images and videos"),
      new File(["s"], "door.schem"),
    );
    const width = within(
      given(document.getElementById("field-capture_width") ?? undefined),
    ).getByRole("textbox");
    await vi.waitFor(() => expect(width).toHaveValue("9"));
    expect(screen.getByText("Filled in from your schematic")).toBeVisible();
    expect(await screen.findByRole("link", { name: "Submit as a new version" })).toHaveAttribute(
      "href",
      "/builds/12/iterate",
    );
    await user.click(screen.getByRole("button", { name: "Undo" }));
    await vi.advanceTimersByTimeAsync(10_000);
    expect(width).toHaveValue("");
    await vi.waitFor(() =>
      expect(sent.flatMap((change) => change.operations).at(-1)).toMatchObject({
        field_id: "capture_width",
        kind: "unset",
      }),
    );
    expect(sent.flatMap((c) => c.operations).some((op) => op.field_id === "opening_width")).toBe(
      false,
    );
  });

  it("submits the revision that choosing another main schematic made", async () => {
    const { files } = scenarios.submission;
    const draft = { ...scenarios.submission.draft, progress: { sections: [], missing: [] } };
    const pair = (main: string) =>
      ["a", "b"].map((id) => ({
        ...given(files.schematics[0]),
        id,
        filename: `${id}.schem`,
        state: "ready" as const,
        primary: id === main,
      }));
    let main = "a";
    let submitted: unknown;
    server.use(
      http.post(`${drafts}/schematics/b/primary`, () => ((main = "b"), HttpResponse.json({}))),
      http.get(`${drafts}/schematics`, () => HttpResponse.json(pair(main))),
      http.get(`${drafts}/media`, () => HttpResponse.json(files.media)),
      http.get(drafts, () => HttpResponse.json({ ...draft, revision: draft.revision + 1 })),
      http.post(`${drafts}/attempts`, async ({ request }) => {
        submitted = await request.json();
        return HttpResponse.json({ status: "needs_attention", issues: [] }, { status: 202 });
      }),
    );
    render(DraftEditor, {
      baseUrl,
      categoryLabel: "Door",
      ...scenarios.submission,
      draft,
      files: { ...files, schematics: pair("a") },
    });
    await userEvent.click(screen.getByRole("button", { name: "Make b.schem the main schematic" }));
    await screen.findByRole("button", { name: "Make a.schem the main schematic" });
    await vi.waitFor(async () => {
      await userEvent.click(screen.getByRole("button", { name: "Submit" }));
      expect(submitted).toEqual({ base_revision: draft.revision + 1 });
    });
  });

  it("explains a draft the bot filled in from Discord", () => {
    const draft = {
      ...scenarios.submission.draft,
      origin: "discord" as const,
      inferred: true,
      source_messages: [
        { content: "2x2 door, 8gt", created_at: null, url: "https://discord.test/m/1" },
      ],
      unresolved_fields: ["schematic_visibility"],
      expires_at: new Date(Date.now() + 60 * 60 * 1000).toISOString(),
    };
    render(DraftEditor, { baseUrl, categoryLabel: "Door", ...scenarios.submission, draft });
    expect(screen.getByText("2x2 door, 8gt")).toBeVisible();
    expect(screen.getByRole("link", { name: "Open the post" })).toHaveAttribute(
      "href",
      "https://discord.test/m/1",
    );
    expect(screen.getByText("The bot couldn't read this from your post.")).toBeVisible();
    expect(screen.getByText(/^Expires /)).toBeVisible();
  });

  it("restores edits a previous visit left unsent", () => {
    const { draft } = scenarios.submission;
    sessionStorage.setItem(
      `squid:draft:${draft.id}`,
      JSON.stringify({
        revision: draft.revision,
        answers: draft.answers,
        inFlight: null,
        pending: [
          {
            operation_id: "o",
            field_id: "completion_evidence",
            kind: "set",
            value: "Shown in a video",
          },
        ],
      }),
    );
    acceptChanges(draft);
    render(DraftEditor, { baseUrl, categoryLabel: "Door", ...scenarios.submission });
    expect(
      screen.getByText("Restored changes that hadn't been saved when you left."),
    ).toBeVisible();
    expect(screen.getByRole("textbox", { name: /How you know/ })).toHaveValue("Shown in a video");
  });

  it("offers to bring a stale edit up to date, with its last answer and comment", async () => {
    let rebasedFrom: unknown;
    acceptChanges(scenarios.edit.draft);
    server.use(
      http.post(`${drafts}/attempts`, () =>
        HttpResponse.json(
          { title: "Changed", status: 412, code: "REVISION_CONFLICT" },
          { status: 412, headers: { "Content-Type": "application/problem+json" } },
        ),
      ),
      http.post(`${drafts}/rebase`, async ({ request }) => {
        rebasedFrom = await request.json();
        return HttpResponse.json(scenarios.edit.draft);
      }),
    );
    const draft = { ...scenarios.edit.draft, progress: { sections: [], missing: [] } };
    const props = { baseUrl, categoryLabel: "Door", ...scenarios.edit, draft };
    const { unmount } = render(DraftEditor, props);
    const comment = () => screen.getByRole("textbox", { name: "Public edit comment" });
    await userEvent.type(comment(), "Fixed the timing");
    await userEvent.click(screen.getByRole("button", { name: "Submit changes for review" }));
    await screen.findByRole("button", { name: "Update to the latest version" });
    const width = screen.getByRole("textbox", { name: "Door width" });
    await userEvent.clear(width);
    await userEvent.type(width, "9");
    await userEvent.click(screen.getByRole("button", { name: "Update to the latest version" }));
    await vi.waitFor(() => expect(rebasedFrom).toEqual({ base_revision: 4 }));
    unmount();
    render(DraftEditor, props);
    expect(comment()).toHaveValue("Fixed the timing");
  });

  it("shares a draft by account, keeping focus in the dialog and the list after a refusal", async () => {
    let editors = ["111"];
    server.use(
      http.get(`${drafts}/editors`, () => HttpResponse.json({ editors })),
      http.post(`${drafts}/editors`, async ({ request }) => {
        const { account_id } = (await request.json()) as { account_id: string };
        if (account_id === "0")
          return HttpResponse.json(
            { title: "Not found", status: 404, code: "NOT_FOUND" },
            { status: 404, headers: { "Content-Type": "application/problem+json" } },
          );
        editors = [...editors, account_id];
        return HttpResponse.json({ editors });
      }),
      http.delete(`${drafts}/editors/:id`, ({ params }) => {
        editors = editors.filter((id) => id !== params.id);
        return HttpResponse.json({ editors });
      }),
    );
    render(DraftEditor, { baseUrl, categoryLabel: "Door", ...scenarios.submission });
    await userEvent.click(screen.getByRole("button", { name: "Share draft" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Share draft" }));
    const account = dialog.getByRole("textbox");
    await dialog.findByText("111");

    await userEvent.type(account, "0{Enter}");
    expect(await dialog.findByRole("alert")).toBeVisible();
    expect(account).toHaveValue("0");
    expect(dialog.getByText("111")).toBeVisible();

    await userEvent.clear(account);
    await userEvent.type(account, "222{Enter}");
    await dialog.findByText("222");
    expect(account).toHaveValue("");

    await userEvent.click(dialog.getByRole("button", { name: "Remove 111" }));
    await waitFor(() => expect(dialog.queryByText("111")).toBeNull());
    expect(account).toHaveFocus();
  });

  it("discards the draft after confirming", async () => {
    let deleted = false;
    server.use(
      http.delete(drafts, () => {
        deleted = true;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    render(DraftEditor, { baseUrl, categoryLabel: "Door", ...scenarios.submission });
    await userEvent.click(screen.getByRole("button", { name: "Delete draft" }));
    const dialog = await screen.findByRole("dialog", { name: /^Delete “.+”\?$/ });
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete draft" }));
    await vi.waitFor(() => expect(deleted).toBe(true));
  });
});

describe("DraftForm edge cases", () => {
  const bounded = {
    minimum: 1,
    maximum: 9,
    min_length: 2,
    max_length: 5,
    min_items: 1,
    max_items: 2,
    must_equal: null,
  };
  const make = (fields: Partial<FormFieldResponse>[], options = {}) => {
    const { manifest, draft } = scenarios.submission;
    const base = given(given(manifest.common_sections[0]).fields[0]);
    return new DraftForm(
      {
        ...manifest,
        common_sections: [
          { id: "s", title: "S", fields: fields.map((field) => ({ ...base, ...field })) },
        ],
        categories: [],
      },
      draft,
      options,
    );
  };

  it("reads `in` and `not_equals` rules against defaults", () => {
    const form = make([
      { id: "kind", default: "a" },
      { id: "one", visible_when: { field_id: "kind", operator: "in", value: ["a", "b"] } },
      { id: "two", visible_when: { field_id: "kind", operator: "not_equals", value: "a" } },
      { id: "three", visible_when: { field_id: "gone", operator: "equals", value: null } },
    ]);
    const visible = (id: string, values = {}) => form.visible(given(form.field(id)), values);
    expect([visible("one"), visible("two"), visible("three")]).toEqual([true, false, true]);
    expect([visible("one", { kind: "c" }), visible("two", { kind: "c" })]).toEqual([false, true]);
  });

  it("states each bound an issue refers to", () => {
    const form = make([{ id: "x", constraints: bounded }]);
    const x = given(form.field("x"));
    expect(
      (["below_minimum", "too_short", "too_long", "too_few_items", "too_many_items"] as const).map(
        (reason) => [form.issue(reason, x), form.issue(reason)],
      ),
    ).toEqual([
      ["Must be at least 1.", "This value isn't valid here."],
      ["Must be at least 2 characters.", "This value isn't valid here."],
      ["Must be at most 5 characters.", "This value isn't valid here."],
      ["Add at least 1.", "Required."],
      ["Choose at most 2.", "This value isn't valid here."],
    ]);
    expect(form.check(x, 0)).toBe("Must be at least 1.");
    expect(form.check(x, ["a", "b", "c"])).toBe("Choose at most 2.");
  });

  it("shows choices, lists and tags by their labels", () => {
    const tags = [
      { value: "seamless", label: "Seamless", value_type: null },
      { value: "ticks", label: "Tick count", value_type: "numeric" as const },
    ];
    const form = make(
      [
        { id: "tags", control: "showcase_tags", option_source: "tags" },
        { id: "many", control: "multi_choice", option_source: "tags" },
        { id: "size", control: "number" },
      ],
      { tags },
    );
    const show = (id: string, value: unknown) =>
      form.display(given(form.field(id)), value as never);
    expect(show("tags", [{ key: "seamless" }, { key: "ticks", value: "4" }, "junk"])).toBe(
      "Seamless and Tick count: 4",
    );
    expect(show("many", ["seamless", "unknown"])).toBe("Seamless and unknown");
    expect(show("size", 9)).toBe("9");
    expect(show("many", [])).toBeNull();
    expect(form.inline(given(form.field("many")))).toBe(false);
  });
});

describe("DraftAttachments states", () => {
  const limits = {
    max_image_bytes: 10,
    max_video_bytes: 10,
    max_source_bytes: 10,
    max_schematic_bytes: 10,
    max_images: 2,
    max_videos: 1,
    max_output_bytes: 10,
  };
  const schematic = (id: string, state: "ready" | "failed" | "pending", primary = false) => ({
    id,
    filename: `${id}.schem`,
    sha256: null,
    byte_size: 1,
    state,
    primary,
    discarded: false,
    launches: [],
  });

  it("shows each file's state and lets the main schematic be chosen", async () => {
    let primary: string | undefined;
    server.use(
      http.post(`${drafts}/schematics/:upload/primary`, ({ params }) => {
        primary = String(params.upload);
        return HttpResponse.json({});
      }),
      http.get(`${drafts}/schematics`, () => HttpResponse.json([])),
      http.get(`${drafts}/media`, () => HttpResponse.json({ media: [], limits })),
      http.get(`${drafts}/schematics/a/suggestions`, () =>
        HttpResponse.json({ upload_id: "a", state: "ready", draft_revision: 1 }),
      ),
    );
    render(DraftAttachments, {
      baseUrl,
      draftId: "story-draft",
      schematics: [
        schematic("a", "ready", true),
        schematic("b", "ready"),
        schematic("c", "failed"),
      ],
      media: {
        limits,
        media: [
          {
            id: "v",
            draft_id: "story-draft",
            kind: "video",
            status: "dead",
            source_content_type: "video/mp4",
            artifacts: [
              {
                role: "video_thumbnail",
                content_type: "image/webp",
                width: 4,
                height: 3,
                url: "/t.webp",
              },
            ],
          },
        ],
      },
      describe: () => null,
      onapply: () => undefined,
    });
    expect(screen.getByText("This schematic couldn't be read.")).toBeVisible();
    expect(screen.getByText("Video 1")).toBeVisible();
    expect(screen.getByText("This file couldn't be processed.")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Make b.schem the main schematic" }));
    await vi.waitFor(() => expect(primary).toBe("b"));
    const user = userEvent.setup({ applyAccept: false });
    await user.upload(
      screen.getByLabelText("Schematic, images and videos"),
      new File(["more than ten bytes"], "big.png", { type: "image/png" }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("within the size limit");
  });
});

it("asks how to start a machine that didn't fly, and saves the steps once they are left", async () => {
  const limits = {
    max_image_bytes: 10,
    max_video_bytes: 10,
    max_source_bytes: 10,
    max_schematic_bytes: 10,
    max_images: 2,
    max_videos: 1,
    max_output_bytes: 10,
  };
  const machine = {
    id: "a",
    filename: "a.schem",
    sha256: null,
    byte_size: 1,
    state: "ready" as const,
    primary: true,
    discarded: false,
    launches: [],
  };
  let sent: unknown;
  server.use(
    http.put(`${drafts}/schematics/a/launches`, async ({ request }) => {
      sent = await request.json();
      return HttpResponse.json([]);
    }),
    http.get(`${drafts}/schematics`, () => HttpResponse.json([machine])),
    http.get(`${drafts}/media`, () => HttpResponse.json({ media: [], limits })),
    http.get(`${drafts}/schematics/a/suggestions`, () =>
      HttpResponse.json({
        upload_id: "a",
        state: "ready",
        draft_revision: 1,
        detections: [{ field_id: "movement_modes", status: "not_detected" }],
      }),
    ),
  );
  render(DraftAttachments, {
    baseUrl,
    draftId: "story-draft",
    flies: true,
    schematics: [machine],
    media: { limits, media: [] },
    describe: () => null,
    onapply: () => undefined,
  });
  expect(await screen.findByText("We couldn't make this machine fly")).toBeVisible();
  const user = userEvent.setup();
  await user.type(screen.getByRole("textbox", { name: "Y" }), "2");
  await user.selectOptions(screen.getByRole("combobox"), "Power it");
  await user.tab({ shift: true });
  await user.click(document.body);
  expect(screen.getByText(/A powered block needs a duration/)).toBeVisible();
  expect(sent).toBeUndefined();
  await user.type(screen.getByRole("textbox", { name: /Stays powered for/ }), "4");
  await user.click(document.body);
  await vi.waitFor(() =>
    expect(sent).toEqual({
      launches: [{ steps: [{ action: "power", tick: 0, position: [0, 2, 0], duration: 4 }] }],
    }),
  );
});

it("saves each kind of tag from the one picker to its own answer", async () => {
  const community = vi.fn();
  const measurements = vi.fn();
  const created = vi.fn();
  const onerror = vi.fn();
  render(TagsField, {
    community: {
      options: [{ value: "seamless", label: "Seamless", value_type: null }],
      value: ["seamless"],
      onedit: community,
    },
    measurements: {
      options: [
        { value: "lit", label: "Lit", value_type: "boolean" },
        { value: "ticks", label: "Tick count", value_type: "numeric" },
      ],
      value: [{ key: "lit" }, { key: "ticks" }],
      onedit: measurements,
    },
    created: { value: null, onedit: created, onerror },
  });
  const user = userEvent.setup();
  await user.click(screen.getByRole("checkbox", { name: "Lit" }));
  expect(measurements).toHaveBeenLastCalledWith(
    [{ key: "lit", value: "true" }, { key: "ticks" }],
    "now",
  );
  const ticks = screen.getByRole("textbox", { name: "Value for Tick count" });
  await user.type(ticks, "x");
  expect(screen.getByText("Enter a number.")).toBeVisible();
  await user.clear(ticks);
  await user.type(ticks, "4");
  expect(measurements).toHaveBeenLastCalledWith(
    [
      { key: "lit", value: "true" },
      { key: "ticks", value: "4" },
    ],
    "idle",
  );

  await user.type(screen.getByRole("combobox", { name: "Other tags" }), "Tiny");
  await user.click(await screen.findByText("Create tag “Tiny”"));
  expect(created).not.toHaveBeenCalled();
  expect(onerror).toHaveBeenLastCalledWith(expect.stringContaining("Tiny"));
  await user.type(screen.getByRole("textbox", { name: "When should “Tiny” be used?" }), "Small");
  expect(created).toHaveBeenLastCalledWith([{ name: "Tiny", description: "Small" }], "idle");
  expect(community).not.toHaveBeenCalled();

  await user.click(screen.getByRole("button", { name: "Remove Seamless" }));
  expect(community).toHaveBeenLastCalledWith([], "now");
});

it("keeps the part of a date that a coarser precision still states", async () => {
  const onedit = vi.fn();
  render(PartialDateField, { label: "Built on", value: "2024-03-09", onedit });
  const precision = given(screen.getAllByRole("combobox")[0]);
  await userEvent.selectOptions(precision, "month");
  expect(onedit).toHaveBeenLastCalledWith("2024-03", "now");
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Month" }), "");
  expect(onedit).toHaveBeenLastCalledWith("2024", "now");
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Month" }), "12");
  const year = screen.getByRole("textbox", { name: "Year" });
  await userEvent.clear(year);
  await userEvent.type(year, "2023");
  expect(onedit).toHaveBeenLastCalledWith("2023-12", "idle");
  await userEvent.selectOptions(precision, "year");
  expect(onedit).toHaveBeenLastCalledWith("2023", "now");
});

it("names the linked earlier version, links another found by search, and unlinks it", async () => {
  const onedit = vi.fn();
  const search = vi.fn(() => Promise.resolve([{ value: "12", label: "Copper Bolt (#12)" }]));
  const describe = vi.fn((id: number) =>
    Promise.resolve({ value: String(id), label: `Iris (#${id})` }),
  );
  const { rerender } = render(BuildPickerField, {
    label: "Earlier version",
    value: 7,
    search,
    describe,
    onedit,
  });
  const input = screen.getByRole("combobox", { name: /Earlier version/ });
  await waitFor(() => expect(input).toHaveValue("Iris (#7)"));

  await userEvent.clear(input);
  await userEvent.type(input, "Copper");
  await userEvent.click(await screen.findByText("Copper Bolt (#12)"));
  expect(onedit).toHaveBeenLastCalledWith(12);
  await rerender({ value: 12 });

  await userEvent.click(screen.getByRole("button", { name: "No earlier version" }));
  expect(onedit).toHaveBeenLastCalledWith(null);
  await rerender({ value: null });
  expect(input).toHaveValue("");
  // The pressed button is gone, so focus goes back to the search.
  expect(input).toHaveFocus();
});
