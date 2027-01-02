import { blankHandle, type HandleRow } from "@/ui/forms/handle-rows";
import { isEqual } from "es-toolkit";
import type {
  ChoiceOptionResponse,
  CommunityTag,
  FormFieldResponse,
  FormManifestResponse,
  FormSectionResponse,
  StoredDraftResponse,
  SubmissionAttentionIssueResponse,
  SubmissionAttentionReason,
} from "@/generated/types.gen";
import { durationText } from "@/locales/durations";
import { formatList, formatPartialDate } from "@/locales/format";
import * as m from "@/locales/messages.gen";
import { creditRoleLabel } from "@/locales/vocabulary.gen";

import { movementText } from "@/locales/movements";
import { editionSummary } from "@/locales/releases";
import { readCompatibility } from "./compatibility";
import { expansionSummary, readExpansion } from "./expansion";

type Answers = StoredDraftResponse["answers"];
export type FieldValue = Answers[string] | undefined;
export type DraftField = FormFieldResponse;
/** Choices for fields with an `option_source`, keyed by source. */
export type OptionSets = Record<string, ChoiceOptionResponse[]>;

export { WEB_CAPABILITIES } from "@/api-client/draft-capabilities";

/** Lists this long or shorter show every option at once; longer ones become a combobox. */
const INLINE_OPTIONS = 7;

/** Answers the community tag picker also fills in. */
const TAG_ANSWERS = ["new_community_tags", "measurements"];

/** The questions about sharing a new build's schematic. */
export const SCHEMATIC_RIGHTS: ReadonlySet<string> = new Set([
  "schematic_visibility",
  "schematic_license",
  "rights_attestation",
]);

/** The texts of a picker's list. */
export const pickerLabels = (create?: (name: string) => string) => ({
  toggle: m.draftShowOptions(),
  noResults: m.draftNoOptions(),
  loading: m.draftLoadingOptions(),
  error: m.draftOptionsFailed(),
  remove: (label: string) => m.draftRemoveOption({ label }),
  create,
});

/** One credit as the draft stores it; identity keys from other clients pass through untouched. */
export type Credit = { name: string; role: string } & Record<string, unknown>;
/** One showcase tag, with a value when its definition takes one. */
export type ShowcaseTag = { key: string; value?: string | number | boolean };

const record = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** Read credits from an answer, dropping anything that is not one. */
export function readCredits(value: FieldValue): Credit[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) =>
    record(item) && typeof item.name === "string"
      ? [{ ...item, name: item.name, role: typeof item.role === "string" ? item.role : "creator" }]
      : [],
  );
}

/** The accounts and links typed for a credited person, as `HandleFields` rows, and how the author knows. */
export function readCreditDetails({ details }: Credit): { handles: HandleRow[]; source: string } {
  if (!record(details) || !Array.isArray(details.handles)) return { handles: [], source: "" };
  return {
    handles: details.handles.flatMap((row) =>
      record(row) && typeof row.text === "string"
        ? [
            {
              ...blankHandle(),
              text: row.text,
              platform: typeof row.platform === "string" ? row.platform : "",
            },
          ]
        : [],
    ),
    source: typeof details.source === "string" ? details.source : "",
  };
}

/** Credits as one line, such as "Sam (Designer: Layout) and Alex (Creator)". */
function creditsText(credits: Credit[]): string {
  return formatList(
    credits.map((credit) =>
      typeof credit.display_role === "string"
        ? m.draftCreditWithPart({
            name: credit.name,
            role: roleLabel(credit.role),
            part: credit.display_role,
          })
        : m.draftCredit({ name: credit.name, role: roleLabel(credit.role) }),
    ),
  );
}

/** The kinds of link a submitter can attach. */
export const LINK_KINDS = ["video", "image", "world-download"] as const;
export type LinkKind = (typeof LINK_KINDS)[number];
/** One link as the draft stores it. */
export type DraftLink = { url: string; kind: LinkKind };

/** Read links from an answer, dropping anything that is not one. */
export function readLinks(value: FieldValue): DraftLink[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) =>
    record(item) &&
    typeof item.url === "string" &&
    (LINK_KINDS as readonly unknown[]).includes(item.kind)
      ? [{ url: item.url, kind: item.kind as LinkKind }]
      : [],
  );
}

/** One way a flying machine moves, as the draft stores it. */
export type DraftMovement = {
  displacement: [number, number, number];
  /** Text when JavaScript cannot hold the number exactly. */
  cycle_time: number | string;
  push_limit: number | null;
  pinhole_size: number | null;
};

/** Read a flying machine's movements from an answer, dropping anything that is not one. */
export function readMovements(value: FieldValue): DraftMovement[] {
  if (!Array.isArray(value)) return [];
  const fact = (item: unknown) => (typeof item === "number" ? item : null);
  return value.flatMap((item) => {
    if (!record(item) || !Array.isArray(item.displacement)) return [];
    const [x, y, z] = item.displacement as unknown[];
    const cycle = item.cycle_time;
    return typeof x === "number" &&
      typeof y === "number" &&
      typeof z === "number" &&
      (typeof cycle === "number" || typeof cycle === "string")
      ? [
          {
            displacement: [x, y, z],
            cycle_time: cycle,
            push_limit: fact(item.push_limit),
            pinhole_size: fact(item.pinhole_size),
          },
        ]
      : [];
  });
}

/** Whether `url` is an absolute HTTP(S) address, as the server requires of links. */
export function isWebUrl(url: string): boolean {
  if (/\s/.test(url) || !URL.canParse(url)) return false;
  const { protocol, hostname } = new URL(url);
  return (protocol === "http:" || protocol === "https:") && hostname !== "";
}

// Mirrors `MediaLink.guess` on the server, which Discord submissions rely on.
const VIDEO_HOSTS = new Set([
  "youtube.com",
  "youtu.be",
  "vimeo.com",
  "bilibili.com",
  "b23.tv",
  "streamable.com",
]);
const IMAGE_HOSTS = new Set(["imgur.com", "i.imgur.com", "gyazo.com", "i.gyazo.com"]);
/** The kind a link's host or file extension suggests; a world download when neither does. */
export function guessLinkKind(url: string): LinkKind {
  if (!isWebUrl(url)) return "world-download";
  const { hostname, pathname } = new URL(url);
  const host = hostname.replace(/^(?:www|m)\./, "");
  const path = pathname.toLowerCase();
  if (VIDEO_HOSTS.has(host) || /\.(?:mp4|webm|mov|mkv)$/.test(path)) return "video";
  if (IMAGE_HOSTS.has(host) || /\.(?:png|jpe?g|gif|webp|avif)$/.test(path)) return "image";
  return "world-download";
}

export function readDefinitions(value: FieldValue): CommunityTag[] {
  return Array.isArray(value)
    ? value.flatMap((item) =>
        record(item) && typeof item.name === "string" && typeof item.description === "string"
          ? [{ name: item.name, description: item.description }]
          : [],
      )
    : [];
}

/** Read showcase tags from an answer, dropping anything that is not one. */
export function readTags(value: FieldValue): ShowcaseTag[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => {
    if (!record(item) || typeof item.key !== "string") return [];
    const tagValue = item.value;
    return typeof tagValue === "string" ||
      typeof tagValue === "number" ||
      typeof tagValue === "boolean"
      ? [{ key: item.key, value: tagValue }]
      : [{ key: item.key }];
  });
}

/** An answer as a list of strings, as multi-choice and one-per-line fields store it. */
export function readStrings(value: FieldValue): string[] {
  return Array.isArray(value) ? value.filter((item) => typeof item === "string") : [];
}

/**
 * A draft's form: the manifest revision it is pinned to, narrowed to its category and origin.
 * An edit draft also leaves out fields its source answers lack, which its editor may not see.
 */
export class DraftForm {
  readonly category: string;
  readonly sections: readonly FormSectionResponse[];
  readonly #fields: ReadonlyMap<string, DraftField>;
  /** Companion fields by ID, each with the field whose control shows it. */
  readonly #owners: ReadonlyMap<string, DraftField>;
  readonly #options: OptionSets;

  constructor(
    manifest: FormManifestResponse,
    draft: Pick<StoredDraftResponse, "category" | "origin"> &
      Partial<Pick<StoredDraftResponse, "source_answers">>,
    options: OptionSets,
  ) {
    this.category = draft.category;
    const category = manifest.categories.find((item) => item.code === draft.category);
    const byId = new Map(
      [...manifest.common_sections, ...(category?.sections ?? [])].map((s) => [s.id, s] as const),
    );
    const order = category?.section_order ?? manifest.common_sections.map((s) => s.id);
    this.sections = order
      .flatMap((id) => byId.get(id) ?? [])
      .map((section) => ({
        ...section,
        fields: section.fields.filter(
          (field) =>
            field.id !== "ai_generated" && // Older pinned manifests still have the retired question.
            field.origins.includes(draft.origin) &&
            (draft.source_answers == null || field.id in draft.source_answers),
        ),
      }))
      .filter((section) => section.fields.length > 0);
    this.#fields = new Map(this.sections.flatMap((s) => s.fields.map((f) => [f.id, f] as const)));
    const owners = new Map(
      this.#fields
        .values()
        .flatMap((owner) =>
          [owner.approximate_field, owner.proposals_field].flatMap((id) =>
            id !== null && this.#fields.has(id) ? [[id, owner] as const] : [],
          ),
        ),
    );
    const compatibility = this.#fields.get("version_spec");
    if (compatibility && this.#fields.has("tested_server"))
      owners.set("tested_server", compatibility);
    const tags = this.#fields.get("community_tags");
    if (tags) for (const id of TAG_ANSWERS) if (this.#fields.has(id)) owners.set(id, tags);
    this.#owners = owners;
    this.#options = options;
  }

  /** Whether `field` is shown inside another field's control rather than on its own. */
  companion(field: DraftField): boolean {
    return this.#owners.has(field.id);
  }

  /** The fields shown inside `field`'s control. */
  companions(field: DraftField): DraftField[] {
    return this.#fields
      .values()
      .filter((item) => this.#owners.get(item.id) === field)
      .toArray();
  }

  /** The companion field `id` names, when the form has it. */
  companionOf(id: string | null): DraftField | undefined {
    return id === null ? undefined : this.#fields.get(id);
  }

  /** The anchor of the control that shows `fieldId`: its own, or its owner's. */
  anchor(fieldId: string): string {
    return fieldAnchor(this.#owners.get(fieldId)?.id ?? fieldId);
  }

  field(id: string): DraftField | undefined {
    return this.#fields.get(id);
  }

  /** The answer a field shows: the stored one, or the default the server fills in. */
  value(field: DraftField, values: Answers): FieldValue {
    return field.id in values ? values[field.id] : (field.default ?? undefined);
  }

  /** Whether a field applies, given the other answers. The server drops answers to hidden fields. */
  visible(field: DraftField, values: Answers): boolean {
    const rule = field.visible_when;
    if (!rule) return true;
    const other = this.#fields.get(rule.field_id);
    // An unanswered field compares as null, as the server reads it.
    const actual = (other ? this.value(other, values) : values[rule.field_id]) ?? null;
    if (rule.operator === "in")
      return Array.isArray(rule.value) && rule.value.some((item) => isEqual(item, actual));
    return isEqual(actual, rule.value) === (rule.operator === "equals");
  }

  options(field: DraftField): ChoiceOptionResponse[] {
    return field.option_source !== null
      ? (this.#options[field.option_source] ?? [])
      : field.options;
  }

  /** The choices for the category and the editions the build works in, and any already picked. */
  available(
    field: DraftField,
    value: FieldValue,
    editions: ("Java" | "Bedrock")[],
  ): ChoiceOptionResponse[] {
    const picked =
      field.control === "showcase_tags"
        ? readTags(value).map((tag) => tag.key)
        : readStrings(value);
    return this.options(field).filter(
      (option) =>
        picked.includes(option.value) ||
        ((option.edition == null || editions.length === 0 || editions.includes(option.edition)) &&
          ((option.applies_to?.length ?? 0) === 0 || option.applies_to?.includes(this.category))),
    );
  }

  /** Whether a choice field lists its options inline rather than in a combobox. */
  inline(field: DraftField): boolean {
    return field.option_source === null && field.options.length <= INLINE_OPTIONS;
  }

  /**
   * Why a value breaks the field's bounds, or null. Missing required answers are left to the
   * server's progress, so they surface on submit rather than while the user fills the form.
   */
  check(field: DraftField, value: FieldValue): string | null {
    const c = field.constraints;
    if (value == null) return null;
    if (typeof value === "number") {
      if (c.minimum != null && value < c.minimum)
        return m.draftIssueBelowMinimum({ minimum: c.minimum });
      if (c.maximum != null && value > c.maximum)
        return m.draftIssueAboveMaximum({ maximum: c.maximum });
    }
    if (
      field.value_kind === "partial_date" &&
      typeof value === "string" &&
      formatPartialDate(value) === null
    )
      return m.draftIssuePartialDate();
    const texts = typeof value === "string" ? [value] : readStrings(value);
    const maxLength = c.max_length;
    if (maxLength != null && texts.some((text) => text.length > maxLength))
      return m.draftIssueTooLong({ length: maxLength });
    if (Array.isArray(value) && c.max_items != null && value.length > c.max_items)
      return m.draftIssueTooManyItems({ count: c.max_items });
    return null;
  }

  /** The sentence for a server issue on `field`, using its bounds where the reason needs them. */
  issue(reason: SubmissionAttentionReason, field?: DraftField): string {
    return ISSUES[reason](field?.constraints ?? EMPTY);
  }

  /** Where an issue sends the user: its field, the files section, or the submit panel. */
  target(issue: SubmissionAttentionIssueResponse): string {
    if (this.#fields.has(issue.field_id)) return this.anchor(issue.field_id);
    return issue.reason.startsWith("schematic_") || issue.reason.startsWith("media_")
      ? FILES_ANCHOR
      : SUBMIT_ANCHOR;
  }

  /** A value as one line of text, for the changes an edit makes. Empty values are null. */
  display(field: DraftField, value: FieldValue): string | null {
    if (value == null || (Array.isArray(value) && value.length === 0) || value === "") return null;
    if (typeof value === "boolean") return value ? m.commonYes() : m.commonNo();
    if (typeof value === "number")
      return field.control === "duration"
        ? durationText(value)
        : field.control === "build"
          ? m.draftBuildNumber({ id: value })
          : String(value);
    const label = (key: string) => this.options(field).find((o) => o.value === key)?.label ?? key;
    if (typeof value === "string")
      return field.control === "choice"
        ? label(value)
        : field.value_kind === "partial_date"
          ? (formatPartialDate(value) ?? value)
          : value;
    if (field.control === "compatibility") {
      const entries = readCompatibility(value);
      return entries.length > 0 ? entries.map(editionSummary).join("\n") : null;
    }
    if (field.control === "door_expansion") {
      const expansion = readExpansion(value);
      return expansion && expansionSummary(expansion);
    }
    if (field.control === "credits") return creditsText(readCredits(value));
    if (field.control === "links") {
      const urls = readLinks(value).map((link) => link.url);
      return urls.length > 0 ? urls.join("\n") : null;
    }
    if (field.control === "movement_modes") {
      const movements = readMovements(value).map(movementText);
      return movements.length > 0 ? movements.join("\n") : null;
    }
    if (field.control === "new_community_tags")
      return formatList(
        readDefinitions(value).map(({ name, description }) =>
          m.draftTagValue({ tag: name, value: description }),
        ),
      );
    if (field.control === "showcase_tags")
      return formatList(
        readTags(value).map((tag) =>
          tag.value === undefined
            ? label(tag.key)
            : m.draftTagValue({ tag: label(tag.key), value: String(tag.value) }),
        ),
      );
    return formatList(readStrings(value).map(label));
  }

  /** The fields an edit changes, as `Diff` rows in form order. */
  changes(before: Answers, after: Answers) {
    return this.sections.flatMap((section) =>
      section.fields.flatMap((field) => {
        const old = this.display(field, before[field.id]);
        const now = this.display(field, after[field.id]);
        if (old === now) return [];
        const kind = old === null ? "added" : now === null ? "removed" : "changed";
        return [{ label: field.label, before: old, after: now, kind } as const];
      }),
    );
  }
}

const CREDIT_ROLES = ["creator", "designer", "layout", "contributor"] as const;
export const creditRoles = () =>
  CREDIT_ROLES.map((role) => ({ value: role, label: creditRoleLabel(role) }));
const roleLabel = (role: string) =>
  (CREDIT_ROLES as readonly string[]).includes(role)
    ? creditRoleLabel(role as (typeof CREDIT_ROLES)[number])
    : role;

/** A row of the timings table: one kind of timing, such as reset, for each movement. */
export type TimingRow = {
  kind: (typeof TIMING_KINDS)[number];
  cells: { movement: (typeof MOVEMENTS)[number]; field: DraftField }[];
};
const TIMING_KINDS = ["total", "visible", "reset"] as const;
export const MOVEMENTS = ["opening", "closing", "extension", "retraction"] as const;
// Timing field IDs name the kind and the movement: visible_opening_time, opening_reset_time.
const TIMING_ID = /^(visible_)?(opening|closing|extension|retraction)(_reset)?_time$/;

/**
 * Lay a section's durations out as a table, a row per kind of timing with the movements, such
 * as opening and closing, side by side. Returns the fields that don't fit it too.
 */
export function timingTable(fields: DraftField[]): { rows: TimingRow[]; rest: DraftField[] } {
  const rows = new Map<TimingRow["kind"], TimingRow>();
  const rest: DraftField[] = [];
  for (const field of fields) {
    const match = field.control === "duration" ? TIMING_ID.exec(field.id) : null;
    const movement = MOVEMENTS.find((item) => item === match?.[2]);
    if (match === null || movement === undefined) {
      rest.push(field);
      continue;
    }
    const kind = match[1] !== undefined ? "visible" : match[3] !== undefined ? "reset" : "total";
    const row = rows.get(kind) ?? { kind, cells: [] };
    row.cells.push({ movement, field });
    rows.set(kind, row);
  }
  for (const row of rows.values())
    row.cells.sort((a, b) => MOVEMENTS.indexOf(a.movement) - MOVEMENTS.indexOf(b.movement));
  return {
    rows: rows
      .values()
      .toArray()
      .toSorted((a, b) => TIMING_KINDS.indexOf(a.kind) - TIMING_KINDS.indexOf(b.kind)),
    rest,
  };
}

/** The element id of a field's control, which error summaries link to. */
export const fieldAnchor = (fieldId: string) => `field-${fieldId}`;
export const cardAnchor = (cardId: string) => `card-${cardId}`;
export const FILES_ANCHOR = "draft-files";
export const SUBMIT_ANCHOR = "draft-submit";

type Constraints = DraftField["constraints"];
const EMPTY: Constraints = {
  minimum: null,
  maximum: null,
  min_length: null,
  max_length: null,
  min_items: null,
  max_items: null,
  must_equal: null,
};

// A reason whose bound the field does not state falls back to the plain sentence.
const ISSUES = {
  unknown_field: () => m.draftIssueUnknownField(),
  required: () => m.draftIssueRequired(),
  wrong_type: () => m.draftIssueWrongType(),
  required_value: () => m.draftIssueRequiredValue(),
  below_minimum: (c) =>
    c.minimum == null ? m.draftIssueWrongType() : m.draftIssueBelowMinimum({ minimum: c.minimum }),
  above_maximum: (c) =>
    c.maximum == null ? m.draftIssueWrongType() : m.draftIssueAboveMaximum({ maximum: c.maximum }),
  too_short: (c) =>
    c.min_length == null ? m.draftIssueWrongType() : m.draftIssueTooShort({ length: c.min_length }),
  too_long: (c) =>
    c.max_length == null ? m.draftIssueWrongType() : m.draftIssueTooLong({ length: c.max_length }),
  too_few_items: (c) =>
    c.min_items == null ? m.draftIssueRequired() : m.draftIssueTooFewItems({ count: c.min_items }),
  too_many_items: (c) =>
    c.max_items == null
      ? m.draftIssueWrongType()
      : m.draftIssueTooManyItems({ count: c.max_items }),
  unknown_option: () => m.draftIssueUnknownOption(),
  incompatible_edition: () => m.draftIssueIncompatibleEdition(),
  schematic_required: () => m.draftIssueSchematicRequired(),
  schematic_processing: () => m.draftIssueSchematicProcessing(),
  schematic_rejected: () => m.draftIssueSchematicRejected(),
  schematic_primary_required: () => m.draftIssueSchematicPrimary(),
  media_processing: () => m.draftIssueMediaProcessing(),
  media_rejected: () => m.draftIssueMediaRejected(),
  sponsor_unavailable: () => m.draftIssueSponsorUnavailable(),
  target_rejected: () => m.draftIssueTargetRejected(),
  retry_exhausted: () => m.draftIssueRetryExhausted(),
  permission_revoked: () => m.draftIssuePermissionRevoked(),
} satisfies Record<SubmissionAttentionReason, (constraints: Constraints) => string>;

/** The address of a draft's or build's file, which the API may give relative to `baseUrl`. */
export const mediaSource = (url: string, baseUrl: string): string =>
  baseUrl === "" ? url : new URL(url, baseUrl).href;
