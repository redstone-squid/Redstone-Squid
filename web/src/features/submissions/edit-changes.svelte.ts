import { isEqual } from "es-toolkit";
import { SvelteMap } from "svelte/reactivity";
import type {
  EditFileSelection,
  FormFieldResponse,
  Launch,
  SchematicLaunchChange,
  SchematicRightsPolicy,
  SchematicSharing,
  SchematicSharingChange,
  SchematicSharingSummary,
  SubmissionSchematicLicense,
  SubmissionSchematicVisibility,
} from "@/generated/types.gen";
import { formatList } from "@/locales/format";
import { launchSteps } from "@/locales/launches";
import * as m from "@/locales/messages.gen";
import { schematicLicenseLabel } from "@/locales/vocabulary.gen";
import type { AttachmentSelection } from "./draft-actions.svelte";
import { mediaSource, type DraftForm } from "./draft-form";
import type { EditTarget } from "./edit-target";

/** What an edit does to a schematic the build already has. */
export type SharingPlan = {
  action: "keep" | "withdraw" | "view" | "publish" | "remove";
  license: SubmissionSchematicLicense | null;
  attested: boolean;
};

const KEEP: SharingPlan = { action: "keep", license: null, attested: false };

const launchesText = (launches: Launch[]) =>
  launches.length === 0
    ? null
    : launches.map((launch) => launchSteps(launch).join("; ")).join("\n");

const sharingLabel = (sharing: SchematicSharing, license: SubmissionSchematicLicense | null) =>
  sharing === "view"
    ? m.draftSchematicView()
    : sharing === "public" && license !== null
      ? m.draftSchematicPublic({ license: schematicLicenseLabel(license) })
      : m.draftSchematicReviewers();

type KeptChanges = {
  comment: string;
  removedMedia: string[];
  visibility: SubmissionSchematicVisibility;
  license: SubmissionSchematicLicense | null;
  attested: boolean;
  plans: [number, SharingPlan][];
  /** Absent from changes kept by an older page. */
  launches?: [number, Launch[] | null][];
};

const storageKey = (draftId: string) => `squid:draft-changes:${draftId}`;

const PRIVATE_POLICY: SchematicRightsPolicy = {
  visibility: "reviewer_only",
  license: null,
  rights_attested: false,
};

const VIEW_POLICY: SchematicRightsPolicy = {
  visibility: "public_view",
  license: null,
  rights_attested: true,
};

/**
 * What an edit changes besides the form's answers: the published build's files, how its new
 * schematics are shared, and the comment for reviewers. It is sent with the submission, not
 * autosaved.
 *
 * Changing the category and bringing the edit up to date reload the page, so the tab keeps
 * these changes. Storage can throw when the visitor blocks site data; then they are lost.
 */
export class EditChanges {
  comment = $state("");
  /** Upload IDs of the published images and videos to remove. */
  removedMedia = $state<string[]>([]);
  /** How the schematics added by the edit are shared. */
  visibility = $state<SubmissionSchematicVisibility>("reviewer_only");
  license = $state<SubmissionSchematicLicense | null>(null);
  attested = $state(false);

  readonly schematics: SchematicSharingSummary[];
  readonly visibilityField?: FormFieldResponse;
  readonly licenseField?: FormFieldResponse;
  readonly rightsField?: FormFieldResponse;
  readonly #edit: EditTarget;
  readonly #baseUrl: string;
  readonly #plans = new SvelteMap<number, SharingPlan>();
  /** Ways to start published schematics, or null while one isn't valid. */
  readonly #launches = new SvelteMap<number, Launch[] | null>();

  constructor(edit: EditTarget, baseUrl: string) {
    const field = (id: string) => edit.sharing?.find((item) => item.id === id);
    this.#edit = edit;
    this.#baseUrl = baseUrl;
    this.schematics = edit.schematics ?? [];
    this.visibilityField = field("schematic_visibility");
    this.licenseField = field("schematic_license");
    this.rightsField = field("rights_attestation");
  }

  /** The published schematics the edit changes. */
  readonly planned = $derived.by(() =>
    this.schematics.flatMap((item) => {
      const plan = this.plan(item.id);
      return plan.action === "keep" ? [] : [{ item, plan }];
    }),
  );

  /** The kept schematics whose ways to start the edit changes, with null for ways that aren't valid. */
  readonly relaunched = $derived.by(() =>
    this.schematics.flatMap((item) => {
      const launches = this.#launches.get(item.id);
      return launches === undefined ||
        isEqual(launches, item.launches) ||
        this.plan(item.id).action === "remove"
        ? []
        : [{ item, launches }];
    }),
  );

  /** The build's published images and videos, with the ones to remove marked. */
  readonly media = $derived.by(() =>
    (this.#edit.media ?? []).flatMap((item, index) => {
      if (item.upload_id == null) return [];
      const video = item.kind === "video";
      const thumbnail = item.thumbnail_url ?? (item.kind === "image" ? item.url : null);
      return [
        {
          id: item.upload_id,
          preview: {
            kind: video ? ("video" as const) : ("image" as const),
            src: mediaSource(item.url, this.#baseUrl),
          },
          thumb: thumbnail === null ? undefined : { src: mediaSource(thumbnail, this.#baseUrl) },
          status: this.removedMedia.includes(item.upload_id)
            ? ("removed" as const)
            : ("ready" as const),
          name:
            item.alt ??
            (video ? m.draftVideoName({ n: index + 1 }) : m.draftImageName({ n: index + 1 })),
        },
      ];
    }),
  );

  /** Bring back what the tab kept for the draft before a reload. */
  restore(draftId: string): void {
    let kept: KeptChanges | null;
    try {
      kept = JSON.parse(
        sessionStorage.getItem(storageKey(draftId)) ?? "null",
      ) as KeptChanges | null;
    } catch {
      return;
    }
    if (kept === null) return;
    this.comment = kept.comment;
    this.removedMedia = kept.removedMedia.filter((id) => this.media.some((item) => item.id === id));
    this.visibility = kept.visibility;
    this.license = kept.license;
    this.attested = kept.attested;
    for (const [schematic, plan] of kept.plans) this.setPlan(schematic, plan);
    for (const [schematic, launches] of kept.launches ?? []) this.setLaunches(schematic, launches);
  }

  /** Keep the changes for the draft in this tab. */
  keep(draftId: string): void {
    const { comment, removedMedia, visibility, license, attested } = this;
    const kept: KeptChanges = {
      comment,
      removedMedia,
      visibility,
      license,
      attested,
      plans: [...this.#plans],
      launches: [...this.#launches],
    };
    const text = JSON.stringify(kept);
    try {
      sessionStorage.setItem(storageKey(draftId), text);
    } catch {
      // Storage is blocked or full.
    }
  }

  /** Drop what the tab kept, once the draft is submitted or deleted. */
  forget(draftId: string): void {
    try {
      sessionStorage.removeItem(storageKey(draftId));
    } catch {
      // Storage is blocked.
    }
  }

  plan(schematic: number): SharingPlan {
    return this.#plans.get(schematic) ?? KEEP;
  }

  setPlan(schematic: number, plan: SharingPlan): void {
    this.#plans.set(schematic, plan);
  }

  launches(schematic: SchematicSharingSummary): Launch[] {
    return this.#launches.get(schematic.id) ?? schematic.launches;
  }

  setLaunches(schematic: number, launches: Launch[] | null): void {
    this.#launches.set(schematic, launches);
  }

  /** Mark a published image or video for removal, or keep it after all. */
  toggleMedia(id: string): void {
    this.removedMedia = this.removedMedia.includes(id)
      ? this.removedMedia.filter((item) => item !== id)
      : [...this.removedMedia, id];
  }

  /** Everything the edit changes, as `Diff` rows: its category, `answers`, files and their sharing. */
  diff(answers: ReturnType<DraftForm["changes"]>, additions?: AttachmentSelection) {
    const removed = this.media.filter((item) => item.status === "removed");
    const rows = [...answers];
    if (this.#edit.category)
      rows.unshift({ label: m.draftCategory(), ...this.#edit.category, kind: "changed" });
    for (const [label, deleted, added] of [
      [m.draftMedia(), removed, additions?.media ?? []],
      [
        m.draftSchematic(),
        this.planned.flatMap(({ item, plan }) =>
          plan.action === "remove" ? [{ name: m.draftSchematicNumber({ id: item.id }) }] : [],
        ),
        additions?.schematics ?? [],
      ],
    ] as const) {
      if (deleted.length > 0 || added.length > 0)
        rows.push({
          label,
          before: deleted.length > 0 ? formatList(deleted.map((item) => item.name)) : null,
          after: added.length > 0 ? formatList([...added]) : null,
          kind: deleted.length === 0 ? "added" : added.length === 0 ? "removed" : "changed",
        });
    }
    for (const { item, plan } of this.planned) {
      if (plan.action === "remove") continue;
      rows.push({
        label: m.draftSchematicDownloads({ name: m.draftSchematicNumber({ id: item.id }) }),
        before: sharingLabel(item.sharing, item.license),
        after: sharingLabel(
          plan.action === "publish" ? "public" : plan.action === "view" ? "view" : "reviewers",
          plan.license,
        ),
        kind: "changed",
      });
    }
    for (const { item, launches } of this.relaunched) {
      const before = launchesText(item.launches);
      const after = launchesText(launches ?? item.launches);
      if (before === after) continue;
      rows.push({
        label: m.draftLaunchOf({ name: m.draftSchematicNumber({ id: item.id }) }),
        before,
        after,
        kind: before === null ? "added" : after === null ? "removed" : "changed",
      });
    }
    return rows;
  }

  /**
   * The file changes to submit, or a message saying what is missing from them.
   * `adding` says whether the edit adds schematics, which the visibility choice applies to.
   */
  fileSelection(adding: boolean): EditFileSelection | string {
    const remove: number[] = [];
    const sharing: SchematicSharingChange[] = [];
    for (const { item, plan } of this.planned) {
      switch (plan.action) {
        case "remove": {
          remove.push(item.id);
          break;
        }
        case "withdraw": {
          sharing.push({ schematic_id: item.id, policy: PRIVATE_POLICY });
          break;
        }
        case "view": {
          if (!plan.attested)
            return m.draftIssueSummary({
              field: m.draftSchematicNumber({ id: item.id }),
              message: m.draftIssueRequired(),
            });
          sharing.push({ schematic_id: item.id, policy: VIEW_POLICY });
          break;
        }
        case "publish": {
          if (plan.license == null || !plan.attested)
            return m.draftIssueSummary({
              field: m.draftSchematicNumber({ id: item.id }),
              message:
                plan.license == null ? m.draftSchematicLicenseMissing() : m.draftIssueRequired(),
            });
          sharing.push({
            schematic_id: item.id,
            policy: { visibility: "public_download", license: plan.license, rights_attested: true },
          });
          break;
        }
        case "keep": {
          break;
        }
      }
    }
    const launches: SchematicLaunchChange[] = [];
    for (const { item, launches: ways } of this.relaunched) {
      if (ways === null)
        return m.draftIssueSummary({
          field: m.draftLaunchOf({ name: m.draftSchematicNumber({ id: item.id }) }),
          message: m.draftLaunchInvalid(),
        });
      launches.push({ schematic_id: item.id, launches: ways });
    }
    const visibility = adding ? this.visibility : "reviewer_only";
    const unlicensed = visibility === "public_download" && this.license == null;
    if (visibility !== "reviewer_only" && (unlicensed || !this.attested))
      return m.draftIssueSummary({
        field: (unlicensed ? this.licenseField : this.rightsField)?.label ?? m.draftSchematic(),
        message: m.draftIssueRequired(),
      });
    return {
      remove_media: this.removedMedia,
      remove_schematics: remove,
      sharing,
      launches,
      schematic_policy: {
        public_download: { visibility, license: this.license, rights_attested: true },
        public_view: VIEW_POLICY,
        reviewer_only: PRIVATE_POLICY,
      }[visibility],
    };
  }
}
