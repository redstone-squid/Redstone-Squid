import * as m from "@/locales/messages.gen";
import { buildDetailScenarios } from "./fixtures";
import type {
  DraftMediaListResponse,
  DraftSchematicResponse,
  DraftSummaryResponse,
  FormFieldResponse,
  FormManifestResponse,
  PreviewRecord,
  RecordPreview,
  StoredDraftResponse,
  SubmissionView,
  VoteSessionDetail,
} from "@/generated/types.gen";

const facts = () => ({
  title: m.storyCopperBolt55(),
  dimensions: { width: 9, height: 7, depth: 4 },
  creators: ["CircuitSage", "红石猫"],
  opening_time: 8,
});

function submission(
  overrides: Partial<SubmissionView["submission"]> = {},
  detail: Partial<SubmissionView> = {},
): SubmissionView {
  return {
    submission: {
      id: "story-submission",
      build_id: 1,
      title: m.storyCopperBolt55(),
      kind: "new_build",
      status: "pending",
      submitted_at: "2026-01-12T00:00:00Z",
      published: false,
      decided_revision: null,
      ...overrides,
    },
    base_revision: null,
    vote_session_id: null,
    facts: facts(),
    review_revision: null,
    reviewed_facts: {},
    ...detail,
  };
}

function vote(overrides: Partial<VoteSessionDetail> = {}): VoteSessionDetail {
  return {
    id: 1,
    kind: "build",
    status: "open",
    result: "pending",
    pass_threshold: 3,
    fail_threshold: -3,
    build_id: 1,
    options: [
      { id: "up", label: null, choice: "up", multiplier: 1, position: 0 },
      { id: "down", label: null, choice: "down", multiplier: -1, position: 1 },
    ],
    tallies: {
      raw: { up: 2, down: 1 },
      weighted: { up: 2, down: 1 },
      upvotes: 2,
      downvotes: 1,
      net: 1,
    },
    poll: null,
    own_selection: null,
    voters: null,
    viewer: { eligible: true, weight: 1 },
    ...overrides,
  };
}

/**
 * A submission as each kind of visitor sees it, with the review vote it links to, if any. The
 * reviewer's carries the build page of the reviewed revision; the others show their details.
 */
export function submissionScenarios() {
  return {
    reviewer: {
      detail: submission(
        {},
        {
          vote_session_id: 1,
          review_revision: 2,
          can_approve: true,
          can_reject: true,
          build: {
            ...buildDetailScenarios().door,
            status: "pending",
            approved_at: null,
            records_held: [],
            records_former: [],
          },
        },
      ),
      vote: vote(),
    },
    voted: {
      detail: submission(
        { kind: "edit" },
        {
          vote_session_id: 1,
          base_revision: 4,
          review_revision: 4,
          can_approve: true,
          can_reject: true,
          comment: m.storyAFastFlush55Door(),
          changes: [
            { field: "dimensions", before: [9, 7, 4], after: [9, 6, 4] },
            { field: "normal_opening_time", before: 12, after: 8 },
            { field: "description", before: null, after: m.storyAFastFlush55Door() },
          ],
        },
      ),
      vote: vote({ kind: "build_edit", own_selection: { option_id: "up" } }),
    },
    submitter: { detail: submission(), vote: null },
    published: {
      detail: submission(
        { status: "approved", published: true, decided_revision: 2 },
        { review_revision: 2, reviewed_facts: { ...facts(), opening_time: 9 } },
      ),
      vote: null,
    },
    rejected: {
      detail: submission({ status: "rejected" }, { feedback: m.storyAFastFlush55Door() }),
      vote: null,
    },
  };
}

function previewed(
  title: string,
  outcome: PreviewRecord["outcome"],
  overrides: Partial<PreviewRecord> = {},
): PreviewRecord {
  return {
    record_id: null,
    edition: "Java",
    catalogue_name: { formal: { first_line: title, second_line: null }, inline: title },
    criterion: "fastest",
    release: null,
    outcome,
    missing: [],
    current_holders: [
      {
        build_id: 2,
        catalogue_name: {
          formal: { first_line: m.storyObserverlessIris(), second_line: null },
          inline: m.storyObserverlessIris(),
        },
        given_name: null,
        deltas: [],
      },
    ],
    ...overrides,
  };
}

/**
 * What a submission would do to the records: every outcome, facts still unknown, and an edit
 * compared with the build before it.
 */
export function previewScenarios(): Record<"outcomes" | "missingFacts" | "edit", RecordPreview> {
  const evaluated_at = "2026-01-12T09:30:00Z";
  return {
    outcomes: {
      revision: 2,
      evaluated_at,
      missing_fields: [],
      records: [
        previewed(m.storyFastestFlushDoor(), "holds", {
          current_holders: [
            {
              build_id: 2,
              catalogue_name: {
                formal: { first_line: m.storyObserverlessIris(), second_line: null },
                inline: m.storyObserverlessIris(),
              },
              given_name: null,
              deltas: [
                {
                  metric: "opening_time",
                  unit: "game_ticks",
                  candidate: 8,
                  holder: 12,
                  difference: -4,
                },
              ],
            },
          ],
        }),
        previewed(m.storySmallestIris(), "shares", {
          release: { version_id: 7, major: 1, minor: 21, patch: 7 },
        }),
        previewed(m.storySlimExtender(), "ties_later"),
        previewed(m.storySmallestIris(), "loses"),
        previewed(m.storySlimExtender(), "loses", {
          release: { version_id: 7, major: 1, minor: 21, patch: 7 },
        }),
        previewed(m.storyCopperBolt55(), "loses", {
          current_holders: [
            {
              build_id: 2,
              catalogue_name: null,
              given_name: null,
              deltas: [
                { metric: "volume", unit: "blocks", candidate: 252, holder: 180, difference: 72 },
              ],
            },
          ],
        }),
      ],
    },
    edit: {
      revision: 4,
      evaluated_at,
      missing_fields: [],
      compared: true,
      records: [
        previewed(m.storyFastestFlushDoor(), "holds", { previous_outcome: "loses" }),
        previewed(m.storySlimExtender(), "loses", { previous_outcome: null }),
        previewed(m.storySmallestIris(), "shares", {
          previous_outcome: "shares",
          release: { version_id: 7, major: 1, minor: 21, patch: 7 },
        }),
        previewed(m.storyCopperBolt55(), "loses", { previous_outcome: "loses" }),
      ],
      left: [previewed(m.storySmallestIris(), "holds")],
    },
    missingFacts: {
      revision: null,
      evaluated_at,
      missing_fields: ["opening_time", "capture_width"],
      records: [
        previewed(m.storyFastestFlushDoor(), "undecided", {
          missing: [
            { fact: "opening", fields: ["opening_time"], build_id: null },
            { fact: "completion_at", fields: ["completion_date"], build_id: 2 },
          ],
        }),
      ],
    },
  };
}

/** A draft's uploads: none yet, and a ready schematic beside media still processing. */
function draftAttachmentScenarios(): Record<
  "empty" | "uploaded",
  { schematics: DraftSchematicResponse[]; media: DraftMediaListResponse }
> {
  const limits = {
    max_upload_bytes: 50_000_000,
    max_images: 8,
    max_videos: 2,
    max_output_bytes: 50_000_000,
  };
  return {
    empty: { schematics: [], media: { media: [], limits } },
    uploaded: {
      schematics: [
        {
          id: "door",
          filename: "copper-bolt.schem",
          sha256: null,
          byte_size: 2048,
          state: "ready",
        },
      ],
      media: {
        limits,
        media: [
          {
            id: "front",
            draft_id: "story-draft",
            kind: "image",
            status: "completed",
            source_content_type: "image/png",
            artifacts: [],
          },
        ],
      },
    },
  };
}

// Form manifests come localized from the server, so this one is fixture data in English.
const constraints = (overrides: Partial<FormFieldResponse["constraints"]> = {}) => ({
  minimum: null,
  maximum: null,
  min_length: null,
  max_length: null,
  min_items: null,
  max_items: null,
  must_equal: null,
  ...overrides,
});

function field(
  id: string,
  label: string,
  control: FormFieldResponse["control"],
  overrides: Partial<FormFieldResponse> = {},
): FormFieldResponse {
  const kinds = {
    text: "string",
    number: "integer",
    choice: "string",
    multi_choice: "string_list",
    duration: "game_ticks",
    boolean: "boolean",
    credits: "credit_list",
    compatibility: "compatibility",
    showcase_tags: "showcase_tag_list",
    links: "link_list",
    door_expansion: "door_expansion",
    build: "integer",
  } as const satisfies Record<FormFieldResponse["control"], FormFieldResponse["value_kind"]>;
  return {
    id,
    label,
    control,
    value_kind: kinds[control],
    required: false,
    help_text: null,
    constraints: constraints(),
    options: [],
    option_source: null,
    visible_when: null,
    default: null,
    repeatable: false,
    required_capability: null,
    unit: null,
    origins: ["discord", "web", "cli", "paper", "fabric"],
    detail: false,
    approximate_field: null,
    proposals_field: null,
    ...overrides,
  };
}

const blocks = (id: string, label: string, required: boolean) =>
  field(id, label, "number", {
    required,
    unit: "blocks",
    constraints: constraints({ minimum: 1, maximum: 512 }),
  });

const timing = (id: string, label: string, detail: boolean) =>
  field(id, label, "duration", {
    unit: "game_ticks",
    constraints: constraints({ minimum: 0 }),
    detail,
    approximate_field: `${id}_approximate`,
  });

const approximately = (id: string, label: string) => field(id, label, "boolean", { detail: true });

/** A door form like the server's, trimmed to one field of each kind. */
export function doorManifest(): FormManifestResponse {
  return {
    schema_id: "squid.build-submission",
    revision: 13,
    minimum_protocol: 1,
    maximum_protocol: 1,
    common_sections: [
      {
        id: "identity",
        title: "Name and credits",
        fields: [
          field("display_name", "Build name", "text", {
            help_text: "Shown next to the title generated from the build's details.",
            constraints: constraints({ max_length: 120 }),
          }),
          field("description", "Description", "text", {
            constraints: constraints({ max_length: 4000 }),
          }),
          field("credits", "Credits", "credits", {
            required: true,
            constraints: constraints({ min_items: 1, max_items: 20 }),
          }),
          field("completion_date", "When it was finished", "text", {
            value_kind: "partial_date",
            help_text: "A year, month or day, such as 2019, 2019-03 or 2019-03-14.",
          }),
          field("completion_evidence", "How you know", "text", {
            help_text: "Such as the video or message it was first shown in.",
            constraints: constraints({ max_length: 200 }),
          }),
        ],
      },
      {
        id: "build_size",
        title: "Overall size",
        fields: [
          blocks("capture_width", "Build width", false),
          blocks("capture_height", "Build height", false),
          blocks("capture_depth", "Build depth", false),
        ],
      },
      {
        id: "versions",
        title: "Minecraft version",
        fields: [
          field("version_compatibility", "Works in", "choice", {
            required: true,
            help_text: "A release you tested it in, or a server it runs on.",
            option_source: "build_compatibility_versions",
          }),
        ],
      },
      {
        id: "tags",
        title: "Restrictions and tags",
        fields: [
          field("restrictions", "Restrictions", "multi_choice", {
            option_source: "approved_restrictions",
            proposals_field: "restriction_proposals",
          }),
          field("restriction_proposals", "Other restrictions", "text", {
            value_kind: "string_list",
            repeatable: true,
          }),
        ],
      },
      {
        id: "links_location",
        title: "External links",
        fields: [
          field("links", "Links", "links", {
            help_text: "Videos, pictures and world downloads hosted elsewhere.",
            constraints: constraints({ max_items: 100 }),
          }),
        ],
      },
      {
        id: "publishing",
        title: "Before you submit",
        fields: [
          field("schematic_visibility", "Who can download the schematic", "choice", {
            required: true,
            help_text: "Nothing is published unless you choose Anyone.",
            options: [
              { value: "reviewer_only", label: "Staff reviewers only", value_type: null },
              { value: "public_download", label: "Anyone", value_type: null },
            ],
          }),
          field("schematic_license", "Schematic license", "choice", {
            required: true,
            options: [
              { value: "cc0_1_0", label: "CC0 1.0", value_type: null },
              { value: "cc_by_4_0", label: "CC BY 4.0", value_type: null },
            ],
            visible_when: {
              field_id: "schematic_visibility",
              operator: "equals",
              value: "public_download",
            },
          }),
          field(
            "rights_attestation",
            "I have permission to distribute this schematic under the selected license.",
            "boolean",
            {
              required: true,
              visible_when: {
                field_id: "schematic_visibility",
                operator: "equals",
                value: "public_download",
              },
            },
          ),
        ],
      },
    ],
    categories: [
      {
        code: "door",
        label: "Door",
        section_order: [
          "door_geometry",
          "build_size",
          "door_timing",
          "versions",
          "tags",
          "identity",
          "links_location",
          "publishing",
        ],
        sections: [
          {
            id: "door_geometry",
            title: "Door type and opening",
            fields: [
              field("door_orientation", "Door type", "choice", {
                required: true,
                options: [
                  { value: "door", label: "Door", value_type: null },
                  { value: "skydoor", label: "Skydoor", value_type: null },
                  { value: "trapdoor", label: "Trapdoor", value_type: null },
                ],
              }),
              blocks("opening_width", "Clear opening width", true),
              blocks("opening_height", "Clear opening height", true),
              field("door_expansion", "Other sizes", "door_expansion", {
                help_text:
                  "For a design that can be built wider, taller or deeper than your schematic.",
              }),
            ],
          },
          {
            id: "door_timing",
            title: "Timings",
            fields: [
              timing("opening_time", "Opening time", false),
              approximately("opening_time_approximate", "Opening time is approximate"),
              timing("closing_time", "Closing time", false),
              approximately("closing_time_approximate", "Closing time is approximate"),
              timing("visible_opening_time", "Visible opening time", true),
              approximately(
                "visible_opening_time_approximate",
                "Visible opening time is approximate",
              ),
            ],
          },
        ],
      },
    ],
  };
}

function storedDraft(overrides: Partial<StoredDraftResponse> = {}): StoredDraftResponse {
  return {
    viewer: { role: "owner", can_edit: true, can_discard: true },
    id: "story-draft",
    schema_id: "squid.build-submission",
    schema_revision: 13,
    category: "door",
    revision: 3,
    status: "editing",
    answers: {
      credits: [{ name: "CircuitSage", role: "creator" }],
      opening_width: 2,
      opening_height: 2,
      door_expansion: {
        parameters: [
          {
            name: "w",
            minimum: 2,
            maximum_kind: "unbounded",
            initial_steps: [],
            repeating_steps: [1],
          },
        ],
        branches: [{ opening_width: "w", opening_height: "2" }],
      },
      door_orientation: "door",
      opening_time: 8,
      opening_time_approximate: true,
      restrictions: ["observerless"],
      restriction_proposals: ["Seamless"],
      links: [{ url: "https://youtu.be/example", kind: "video" }],
    },
    origin: "web",
    created_at: "2026-11-30T12:00:00Z",
    updated_at: "2026-12-01T09:30:00Z",
    expires_at: "2099-12-30T12:00:00Z",
    preparation_issues: [],
    progress: {
      sections: [
        { section_id: "door_geometry", required: 3, filled: 3 },
        { section_id: "versions", required: 1, filled: 0 },
        { section_id: "identity", required: 1, filled: 1 },
        { section_id: "publishing", required: 2, filled: 1 },
      ],
      missing: ["version_compatibility", "schematic_visibility"],
    },
    ...overrides,
  };
}

/** The draft editor as a new submission, an edit of a published build, and a shared read-only draft. */
export function draftEditorScenarios() {
  const manifest = doorManifest();
  const options = {
    build_compatibility_versions: [
      { value: "java-1.21.4", label: "Java 1.21.4", value_type: null },
      { value: "java-1.20.6", label: "Java 1.20.6", value_type: null },
    ],
    approved_source_versions: ["Java 1.21.4", "Java 1.20.6", "Bedrock 1.21.50"].map((value) => ({
      value,
      label: value,
      value_type: null,
    })),
    approved_restrictions: [
      { value: "slimeless", label: "Slimeless", value_type: null },
      { value: "observerless", label: "Observerless", value_type: null },
    ],
  };
  const files = draftAttachmentScenarios().uploaded;
  const published = {
    compatibility: { editions: [{ edition: "Java", claims: [] }] },
    display_name: null,
    description: "A seamless 2×2 piston door.",
    opening_width: 2,
    opening_height: 2,
    door_orientation: "door",
    opening_time: 8,
    closing_time: 10,
  };
  const publicEdit = (sections: FormManifestResponse["common_sections"]) =>
    sections.map((section) => ({
      ...section,
      fields: section.fields.filter(
        (field) => field.id in published || field.id === "capture_width",
      ),
    }));
  return {
    submission: { manifest, options, files, draft: storedDraft() },
    edit: {
      manifest: {
        ...manifest,
        revision: 19,
        common_sections: publicEdit(manifest.common_sections).map((section) =>
          section.id === "versions"
            ? {
                ...section,
                fields: [
                  field("compatibility", "Minecraft compatibility", "compatibility", {
                    required: true,
                    option_source: "approved_source_versions",
                  }),
                ],
              }
            : section,
        ),
        categories: manifest.categories.map((category) => ({
          ...category,
          sections: publicEdit(category.sections),
        })),
      },
      files: draftAttachmentScenarios().empty,
      options,
      draft: storedDraft({
        schema_revision: 19,
        source_build_id: 1,
        source_revision: 4,
        // The server lists every field the editor may change, unanswered ones as null.
        source_answers: { capture_width: null, ...published },
        answers: { ...published, opening_time: 7 },
        progress: null,
      }),
      edit: {
        name: m.storyCopperBolt55(),
        href: "#draft-editor",
        mode: "propose" as const,
        // One file the viewer licensed and may relicense, and one only reviewers can open.
        schematics: [
          {
            id: 4,
            primary: true,
            attached_at: "2026-01-01T00:00:00Z",
            format: "litematic",
            sharing: "public" as const,
            license: "cc0_1_0" as const,
            can_license: true,
            download_url: "#draft-editor",
          },
          {
            id: 5,
            primary: false,
            attached_at: "2026-01-02T00:00:00Z",
            format: "schem",
            sharing: "reviewers" as const,
            license: null,
            can_license: false,
            download_url: null,
          },
        ],
        sharing: manifest.common_sections.flatMap((section) => section.fields),
      },
    },
    shared: {
      manifest,
      options,
      files,
      draft: storedDraft({ viewer: { role: "editor", can_edit: false, can_discard: false } }),
    },
  };
}

/** Draft rows: one needing attention, one in progress, and an edit shared with the viewer. */
export function draftSummaries(): DraftSummaryResponse[] {
  const summary = (overrides: Partial<DraftSummaryResponse>): DraftSummaryResponse => ({
    id: "story-draft",
    role: "owner",
    inferred: false,
    schema_id: "squid.build-submission",
    schema_revision: 13,
    category: "door",
    revision: 3,
    status: "editing",
    origin: "web",
    display_name: null,
    source_build_id: null,
    issue_count: 0,
    progress: storedDraft().progress ?? null,
    created_at: "2026-11-30T12:00:00Z",
    updated_at: "2026-12-01T09:30:00Z",
    expires_at: "2099-12-30T12:00:00Z",
    ...overrides,
  });
  return [
    summary({
      id: "attention",
      status: "needs_attention",
      origin: "discord",
      inferred: true,
      issue_count: 2,
    }),
    summary({ id: "open" }),
    summary({
      id: "edit",
      role: "editor",
      display_name: m.storyCopperBolt55(),
      source_build_id: 1,
      progress: null,
    }),
  ];
}
