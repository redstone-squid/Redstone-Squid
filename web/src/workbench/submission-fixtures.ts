import { getLocale, type Locale } from "@/locales/locale";
import * as m from "@/locales/messages-workbench.gen";
import { buildKindLabel } from "@/locales/vocabulary.gen";
import { storyCredits } from "@/locales/messages-patterns.gen";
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
    quorum: 5,
    staff_review_at: null,
    awaits_staff: false,
    denial_reasons: { measurement: 1, media: 1 },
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
      ballots: 3,
    },
    poll: null,
    own_selection: null,
    voters: null,
    viewer: { eligible: true, weight: 1, refusal: null },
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
          reasons: [
            { code: "missing_evidence", uses: ["reject", "request_changes"], fields: true },
            { code: "details", uses: ["reject", "request_changes"], fields: true },
            { code: "rules", uses: ["reject", "take_down"], fields: false },
            { code: "other", uses: ["reject", "request_changes", "take_down"], fields: false },
          ],
          fields: [
            { id: "links", label: "Links" },
            { id: "description", label: m.submissionFieldDescription() },
          ],
          conversation: {
            awaiting: "staff",
            versions: [
              {
                number: 1,
                created_at: "2026-01-12T00:00:00Z",
                author: { name: "Builder", account_id: "story-builder" },
                since: [{ field: "dimensions", before: [9, 7, 5], after: [9, 7, 4] }],
              },
              {
                number: 2,
                created_at: "2026-01-13T04:00:00Z",
                author: { name: "Moderator", account_id: "story-moderator" },
                since: [],
              },
            ],
            notes: true,
            as_staff: true,
            entries: [
              {
                id: 1,
                kind: "event",
                created_at: "2026-01-13T00:00:00Z",
                author: { name: "Moderator", account_id: "story-moderator" },
                from_staff: true,
                signed_as_staff: false,
                event: "changes_requested",
                body: null,
                reasons: [{ code: "missing_evidence", fields: ["links"] }],
                revision: 1,
              },
              {
                id: 2,
                kind: "message",
                created_at: "2026-01-13T02:00:00Z",
                author: { name: "Builder", account_id: "story-builder" },
                from_staff: false,
                signed_as_staff: false,
                event: null,
                body: m.storyAFastFlush55Door(),
                reasons: [],
                revision: null,
              },
              {
                id: 3,
                kind: "note",
                created_at: "2026-01-13T03:00:00Z",
                author: { name: "Moderator", account_id: "story-moderator" },
                from_staff: true,
                signed_as_staff: false,
                event: null,
                body: m.storyCopperBolt55(),
                reasons: [],
                revision: null,
                field: "capture_width",
                version: 1,
              },
              {
                id: 4,
                kind: "event",
                created_at: "2026-01-13T04:00:00Z",
                author: { name: "Moderator", account_id: "story-moderator" },
                from_staff: true,
                signed_as_staff: false,
                event: "edited",
                body: null,
                reasons: [],
                revision: 2,
                version: 2,
                changes: [{ field: "dimensions", before: [9, 7, 5], after: [9, 7, 4] }],
              },
            ],
          },
          build: {
            ...buildDetailScenarios().door,
            status: "pending",
            approved_at: null,
            records: [],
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
      vote: vote({ kind: "build_edit", own_selection: { option_ids: ["up"] } }),
    },
    voter: {
      detail: submission(
        {},
        {
          vote_session_id: 1,
          as_voter: true,
          conversation: {
            awaiting: null,
            notes: false,
            as_staff: false,
            can_write: false,
            outdated_vote: { version: 1, choice: "approve" },
            versions: [
              {
                number: 1,
                created_at: "2026-01-12T00:00:00Z",
                author: null,
                since: [
                  { field: "dimensions", before: [9, 7, 5], after: [9, 7, 4] },
                  { field: "description", before: null, after: null },
                ],
              },
              { number: 2, created_at: "2026-01-13T04:00:00Z", author: null, since: [] },
            ],
            entries: [
              {
                id: 1,
                kind: "event",
                created_at: "2026-01-13T00:00:00Z",
                author: { name: "Moderator", account_id: "story-moderator" },
                from_staff: true,
                signed_as_staff: false,
                event: "changes_requested",
                body: null,
                reasons: [{ code: "missing_evidence", fields: [] }],
                revision: 1,
              },
              {
                id: 2,
                kind: "event",
                created_at: "2026-01-13T04:00:00Z",
                author: null,
                from_staff: false,
                signed_as_staff: false,
                event: "resubmitted",
                body: null,
                reasons: [],
                revision: 2,
                version: 2,
                changes: [
                  { field: "dimensions", before: [9, 7, 5], after: [9, 7, 4] },
                  { field: "description", before: null, after: null },
                ],
              },
            ],
          },
        },
      ),
      vote: vote(),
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
      detail: submission(
        { status: "rejected" },
        {
          conversation: {
            awaiting: null,
            notes: false,
            as_staff: false,
            entries: [
              {
                id: 1,
                kind: "event",
                created_at: "2026-01-14T00:00:00Z",
                author: { name: "Moderator", account_id: "story-moderator" },
                from_staff: true,
                signed_as_staff: false,
                event: "rejected",
                body: m.storyAFastFlush55Door(),
                reasons: [{ code: "other" }],
                revision: 1,
              },
            ],
          },
        },
      ),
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
 * What a submission would do to the records: every result it could take, facts still unknown, and
 * the results an edit changes.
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
        previewed(m.storyCopperBolt55(), "holds", {
          criterion: "frontier",
          frontier: {
            points: [{ volume: 54, timings: [42], holder_ids: [1], tied_ids: [] }],
            is_new: true,
            timings: ["opening"],
            rivals: [
              {
                role: "displaced",
                point: { volume: 55, timings: [60], holder_ids: [2], tied_ids: [] },
              },
              {
                role: "smaller",
                point: { volume: 42, timings: [null], holder_ids: [3], tied_ids: [] },
                unmeasured: "opening",
              },
              {
                role: "faster",
                point: { volume: 56, timings: [33], holder_ids: [4], tied_ids: [] },
              },
            ],
          },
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
        previewed(m.storySlimExtender(), "loses", { previous_outcome: "holds" }),
        previewed(m.storySmallestIris(), "shares", {
          previous_outcome: "holds",
          release: { version_id: 7, major: 1, minor: 21, patch: 7 },
        }),
      ],
      left: [previewed(m.storySmallestIris(), "holds")],
    },
    missingFacts: {
      revision: null,
      evaluated_at,
      missing_fields: ["opening_time", "volume"],
      records: [],
    },
  };
}

/** A draft's uploads: none yet, and a ready schematic beside media still processing. */
function draftAttachmentScenarios(): Record<
  "empty" | "uploaded",
  { schematics: DraftSchematicResponse[]; media: DraftMediaListResponse }
> {
  const limits = {
    max_image_bytes: 20 * 1024 * 1024,
    max_video_bytes: 100 * 1024 * 1024,
    max_schematic_bytes: 16 * 1024 * 1024,
    max_source_bytes: 200 * 1024 * 1024,
    max_images: 8,
    max_videos: 2,
    max_output_bytes: 220 * 1024 * 1024,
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
          primary: false,
          discarded: false,
          launches: [],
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
    new_community_tags: "community_tag_list",
    links: "link_list",
    movement_modes: "movement_mode_list",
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
export function doorManifest(locale: Locale): FormManifestResponse {
  return {
    schema_id: "squid.build-submission",
    revision: 29,
    minimum_protocol: 1,
    maximum_protocol: 1,
    common_sections: [
      {
        id: "identity",
        title: m.storyDraftIdentity(locale),
        fields: [
          field("display_name", m.storyDraftDisplayName(locale), "text", {
            help_text: m.storyDraftDisplayNameHelp(locale),
            constraints: constraints({ max_length: 120 }),
          }),
          field("description", m.collectionDescription(locale), "text", {
            constraints: constraints({ max_length: 4000 }),
          }),
          field("credits", storyCredits(locale), "credits", {
            required: true,
            constraints: constraints({ min_items: 1, max_items: 20 }),
          }),
          field("completion_date", m.storyDraftCompletionDate(locale), "text", {
            value_kind: "partial_date",
            help_text: m.storyDraftCompletionDateHelp(locale),
          }),
          field("completion_evidence", m.storyDraftCompletionEvidence(locale), "text", {
            help_text: m.storyDraftCompletionEvidenceHelp(locale),
            constraints: constraints({ max_length: 200 }),
          }),
        ],
      },
      {
        id: "build_size",
        title: m.storyDraftBuildSize(locale),
        fields: [
          blocks("capture_width", m.storyDraftBuildWidth(locale), false),
          blocks("capture_height", m.storyDraftBuildHeight(locale), false),
          blocks("capture_depth", m.storyDraftBuildDepth(locale), false),
          approximately("dimensions_approximate", m.draftApproximate(locale)),
          { ...blocks("reported_volume", m.buildReportedVolume(locale), false), detail: true },
        ],
      },
      {
        id: "versions",
        title: m.workbenchMinecraftVersion(locale),
        fields: [
          field("version_spec", m.workbenchMinecraftVersion(locale), "compatibility", {
            required: true,
            default: { java: {} },
            option_source: "approved_source_versions",
          }),
          field("tested_server", m.draftServers(locale), "choice", {
            detail: true,
            option_source: "compatibility_servers",
          }),
        ],
      },
      {
        id: "tags",
        title: m.storyDraftTags(locale),
        fields: [
          field("restrictions", m.tagsRestrictions(locale), "multi_choice", {
            option_source: "approved_restrictions",
            proposals_field: "restriction_proposals",
          }),
          field("community_tags", m.tagsCommunity(locale), "multi_choice", {
            option_source: "community_tags",
          }),
          field("new_community_tags", m.draftTagCreate(locale), "new_community_tags", {
            constraints: constraints({ max_items: 5 }),
          }),
          field("measurements", m.tagsMeasurements(locale), "showcase_tags", {
            option_source: "measurements",
          }),
          field("restriction_proposals", m.storyDraftOtherRestrictions(locale), "text", {
            value_kind: "string_list",
            repeatable: true,
          }),
        ],
      },
      {
        id: "links_location",
        title: m.storyDraftExternalLinks(locale),
        fields: [
          field("links", m.settingsProfileLinks(locale), "links", {
            help_text: m.storyDraftLinksHelp(locale),
            constraints: constraints({ max_items: 100 }),
          }),
        ],
      },
      {
        id: "publishing",
        title: m.storyDraftPublishing(locale),
        fields: [
          field("schematic_visibility", m.storyDraftVisibility(locale), "choice", {
            required: true,
            help_text: m.storyDraftVisibilityHelp(locale),
            options: [
              { value: "reviewer_only", label: m.storyDraftReviewers(locale), value_type: null },
              { value: "public_view", label: m.storyDraftViewOnly(locale), value_type: null },
              { value: "public_download", label: m.storyDraftAnyone(locale), value_type: null },
            ],
          }),
          field("schematic_license", m.storyDraftLicense(locale), "choice", {
            required: true,
            help_text: m.storyDraftLicenseHelp(locale),
            options: [
              {
                value: "cc_by_4_0",
                label: m.storyDraftLicenseCredit(locale),
                value_type: null,
              },
              {
                value: "cc_by_nc_4_0",
                label: m.storyDraftLicenseNonCommercial(locale),
                value_type: null,
              },
              {
                value: "cc0_1_0",
                label: m.storyDraftLicenseNoCredit(locale),
                value_type: null,
              },
              {
                value: "all_rights_reserved",
                label: m.storyDraftLicenseReserved(locale),
                value_type: null,
              },
            ],
            visible_when: {
              field_id: "schematic_visibility",
              operator: "equals",
              value: "public_download",
            },
          }),
          field("rights_attestation", m.storyDraftRights(locale), "boolean", {
            required: true,
            visible_when: {
              field_id: "schematic_visibility",
              operator: "in",
              value: ["public_view", "public_download"],
            },
          }),
        ],
      },
    ],
    categories: [
      {
        code: "other",
        label: buildKindLabel("other", locale),
        section_order: [
          "build_size",
          "versions",
          "tags",
          "identity",
          "links_location",
          "publishing",
        ],
        sections: [],
      },
      {
        code: "door",
        label: m.storyDoorCategory(locale),
        section_order: [
          "door_geometry",
          "door_tile",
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
            title: m.storyDraftGeometry(locale),
            fields: [
              field("door_orientation", m.recordsFilterDoorType(locale), "choice", {
                required: true,
                options: [
                  { value: "door", label: m.storyDoorCategory(locale), value_type: null },
                  { value: "skydoor", label: m.storyDraftSkydoor(locale), value_type: null },
                  { value: "trapdoor", label: m.storyDraftTrapdoor(locale), value_type: null },
                ],
              }),
              blocks("opening_width", m.storyDraftOpeningWidth(locale), true),
              blocks("opening_height", m.storyDraftOpeningHeight(locale), true),
              field("patterns", m.tagsPatterns(locale), "multi_choice", {
                option_source: "approved_patterns",
              }),
              field("door_form", m.storyDraftDoorForm(locale), "choice", {
                options: [
                  { value: "fixed", label: m.storyDraftOneSize(locale), value_type: null },
                  { value: "expandable", label: m.storyDraftExpandable(locale), value_type: null },
                  { value: "tileable", label: m.storyDraftTileable(locale), value_type: null },
                ],
              }),
              field("door_expansion", m.storyDraftExpansion(locale), "door_expansion", {
                visible_when: { field_id: "door_form", operator: "equals", value: "expandable" },
                help_text: m.storyDraftExpansionHelp(locale),
              }),
            ],
          },
          {
            id: "door_tile",
            title: m.buildTile(locale),
            fields: [
              blocks("tile_opening_width", m.storyDraftOpeningWidth(locale), false),
              blocks("tile_opening_height", m.storyDraftOpeningHeight(locale), false),
              blocks("tile_width", m.storyDraftBuildWidth(locale), false),
              blocks("tile_height", m.storyDraftBuildHeight(locale), false),
              blocks("tile_depth", m.storyDraftBuildDepth(locale), false),
              blocks("tile_volume", m.catalogueVolume(locale), false),
              timing("tile_opening_time", m.storyOpeningTime(locale), false),
            ].map((item) => ({
              ...item,
              visible_when: {
                field_id: "door_form",
                operator: "equals" as const,
                value: "tileable",
              },
            })),
          },
          {
            id: "door_timing",
            title: m.draftExpansionTimings(locale),
            fields: [
              timing("opening_time", m.storyOpeningTime(locale), false),
              approximately("opening_time_approximate", m.storyDraftOpeningApproximate(locale)),
              timing("closing_time", m.buildClosing(locale), false),
              approximately("closing_time_approximate", m.storyDraftClosingApproximate(locale)),
              timing("visible_opening_time", m.buildVisibleOpening(locale), true),
              approximately(
                "visible_opening_time_approximate",
                m.storyDraftVisibleOpeningApproximate(locale),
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
    schema_revision: 30,
    category: "door",
    revision: 3,
    status: "editing",
    answers: {
      credits: [{ name: "CircuitSage", role: "creator" }],
      opening_width: 2,
      opening_height: 2,
      door_form: "expandable",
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
        { section_id: "versions", required: 1, filled: 1 },
        { section_id: "identity", required: 1, filled: 1 },
        { section_id: "publishing", required: 2, filled: 1 },
      ],
      missing: ["schematic_visibility"],
    },
    ...overrides,
  };
}

export function doorOptions(locale: Locale) {
  return {
    compatibility_servers: [
      {
        value: "SMP Java 1.21.4",
        label: "SMP · 1.21.4",
        edition: "Java" as const,
        value_type: null,
      },
    ],
    approved_patterns: [
      { value: "flush", label: m.storyOrientationFlush(locale), value_type: null },
    ],
    approved_source_versions: (
      [
        ["Java", "1.21.4"],
        ["Java", "1.20.6"],
        ["Bedrock", "1.21.50"],
      ] as const
    ).map(([edition, number], rank) => ({
      release: { edition, number, rank, kind: "release" },
      value: `${edition} ${number}`,
      label: `${edition} ${number}`,
      value_type: null,
    })),
    community_tags: [
      { value: "compact", label: m.storyCompactTag(locale), value_type: null, build_count: 12 },
    ],
    measurements: [
      { value: "piston_count", label: m.storyDraftPistons(locale), value_type: "numeric" as const },
    ],
    approved_restrictions: [
      {
        value: "slimeless",
        label: m.storyDraftSlimeless(locale),
        restriction_type: "component",
        value_type: null,
      },
      {
        value: "observerless",
        label: m.storyDraftObserverless(locale),
        restriction_type: "component",
        value_type: null,
      },
      ...[
        ["expandable", m.storyDraftExpandable(locale)],
        ["infinitely_expandable", m.storyDraftInfinite(locale)],
        ["finitely_expandable", m.storyDraftFinite(locale)],
        ["tileable", m.storyDraftTileable(locale)],
        ["full_tileable", m.storyDraftFullTileable(locale)],
        ["semi_tileable", m.storyDraftSemiTileable(locale)],
      ].map(([value = "", label = ""]) => ({
        value,
        label,
        door_form: value.endsWith("expandable") ? ("expandable" as const) : ("tileable" as const),
        restriction_type: "wiring-placement",
        applies_to: ["door"],
        value_type: null,
      })),
    ],
  };
}
/** The draft editor as a new submission, an edit of a published build, and a shared read-only draft. */
export function draftEditorScenarios() {
  const manifest = doorManifest(getLocale());
  const options = doorOptions(getLocale());
  const files = draftAttachmentScenarios().uploaded;
  const published = {
    version_spec: { java: { include: [{ from: "1.20.6", to: "1.20.6" }] } },
    display_name: null,
    description: m.storyDraftExampleDescription(),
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
        common_sections: publicEdit(manifest.common_sections),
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
            launches: [],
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
            launches: [],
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
