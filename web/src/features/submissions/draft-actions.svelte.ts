import { ApiError } from "@/api-client/api-error";
import { errorMessage, type BrowserApi } from "@/api-client/mutation";
import {
  submissionDraftDelete,
  submissionDraftDuplicate,
  submissionDraftRebase,
  submissionFinalizationStart,
} from "@/generated/sdk.gen";
import type { DraftSubmitRequest, SubmissionAttentionIssueResponse } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { draftRoute, myBuildsRoute } from "@/navigation/builds";
import { WEB_CAPABILITIES } from "./draft-form";
import type { DraftSync } from "./draft-sync";
import type { EditChanges } from "./edit-changes.svelte";
import { finalizedPath, type FinalizationOutcome } from "./finalization";

/** The names of a draft's files, without removed ones. */
export type AttachmentSelection = {
  media: string[];
  schematics: string[];
  /** The server lacks a change shown here: an upload in flight or failed, or a removal that can be undone. */
  unsent: boolean;
  /** Why an unsent change can't be sent. */
  problem?: string;
  /** A change is unsent, or a file is still processing or unreadable. */
  unsettled: boolean;
};

type Options = {
  api: BrowserApi;
  sync: DraftSync;
  /** Sent with the submission of an edit draft; absent for a new build. */
  changes?: EditChanges;
  /** The draft's files, once their list is mounted. */
  attachments: () =>
    { selection(): AttachmentSelection; finishFileChanges(): Promise<boolean> } | undefined;
  /** Whether an answer still stops the draft from being submitted. */
  blocked: () => boolean;
  /** Called when a submission ends without leaving the page. */
  onStopped: () => void;
  /** Takes over from opening the submission or build the finished draft led to. */
  onFinished?: (outcome: FinalizationOutcome) => void;
  /** Takes over from opening the user's builds once the draft is deleted. */
  onDiscarded?: () => void;
};

/** Submitting, updating, copying and deleting a draft, with what the page shows about each. */
export class DraftActions {
  submitting = $state(false);
  /** Submitting was tried, so missing answers now count as problems. */
  attempted = $state(false);
  /** Counts the times problems stopped a submission, to announce their summary again. */
  stops = $state(0);
  failure = $state<string | null>(null);
  /** The published build changed since this edit began; `rebase` updates the draft. */
  stale = $state(false);
  duplicating = $state(false);
  duplicateFailure = $state<string | null>(null);
  discardFailure = $state<string>();
  /** What the server said stopped the last submission. */
  issues = $state<SubmissionAttentionIssueResponse[]>([]);

  readonly #options: Options;

  constructor(options: Options) {
    this.#options = options;
  }

  /** Forget what the last submission said about a field, as when its answer changes. */
  clearIssues(fieldId: string): void {
    this.issues = this.issues.filter((issue) => issue.field_id !== fieldId);
  }

  /** Send removals that can still be undone and unsent launches, which submitting or reloading would lose. */
  async finishFileChanges(): Promise<void> {
    // Without a removed file the draft may need other answers.
    if ((await this.#options.attachments()?.finishFileChanges()) === true)
      await this.#options.sync.refresh();
  }

  /**
   * Save pending edits, check the server's count of missing answers, then start finalization
   * and follow it to the submission or build, or reload to show its progress.
   */
  async submit(): Promise<void> {
    if (this.submitting) return;
    this.submitting = true;
    let leaving = false;
    try {
      leaving = await this.#submit();
    } catch (caught) {
      const error = ApiError.from(caught);
      if (this.#options.changes && error.conflict && error.problem?.resource !== "submission_draft")
        this.stale = true;
      else this.failure = errorMessage(error);
    } finally {
      if (!leaving) {
        this.submitting = false;
        this.#options.onStopped();
      }
    }
  }

  /** Returns whether the page is being left. */
  async #submit(): Promise<boolean> {
    const { api, sync, changes, blocked } = this.#options;
    this.attempted = true;
    this.failure = null;
    await sync.flush();
    // A change to files alone is sent with the submission, so the draft may not exist yet.
    await sync.save();
    if (sync.snapshot.status !== "saved") {
      this.failure = m.draftSubmitUnsaved();
      return false;
    }
    await this.finishFileChanges();
    if (blocked()) {
      this.stops += 1;
      return false;
    }
    const files = this.#options.attachments()?.selection();
    if (files?.problem !== undefined) {
      this.failure = files.problem;
      return false;
    }
    // The server waits for a new build's files to process, but only knows the ones it has.
    if ((changes ? files?.unsettled : files?.unsent) === true) {
      this.failure = m.draftFilesPending();
      return false;
    }

    const body: DraftSubmitRequest = { base_revision: sync.revision };
    if (changes) {
      const selection = changes.fileSelection((files?.schematics.length ?? 0) > 0);
      if (typeof selection === "string") {
        this.failure = selection;
        return false;
      }
      const comment = changes.comment.trim();
      body.files = selection;
      body.comment = comment === "" ? null : comment;
    }
    const { data } = await api.mutate(
      (headers) =>
        submissionFinalizationStart({
          body,
          client: api.client,
          headers,
          path: { draft_id: sync.id },
        }),
      { idempotencyKey: crypto.randomUUID() },
    );
    const path = finalizedPath(data);
    if (path !== null) {
      changes?.forget(sync.key);
      if (this.#options.onFinished) this.#options.onFinished(data);
      else location.assign(path);
      return true;
    }
    if ("status" in data && (data.status === "needs_attention" || data.status === "dead")) {
      this.issues = data.issues;
      this.stops += 1;
      return false;
    }
    // Still running: the reloaded page shows the progress.
    location.reload();
    return true;
  }

  /** Bring a stale edit up to date with the published build, saving its latest answers first. */
  async rebase(): Promise<void> {
    const { api, sync } = this.#options;
    try {
      await sync.flush();
      if (sync.snapshot.status !== "saved") {
        this.failure = m.draftCategoryUnsaved();
        return;
      }
      await this.finishFileChanges();
      await api.mutate(
        (headers) =>
          submissionDraftRebase({
            client: api.client,
            headers,
            path: { draft_id: sync.id },
            body: { base_revision: sync.revision },
          }),
        { idempotencyKey: crypto.randomUUID() },
      );
      location.reload();
    } catch (caught) {
      this.failure = errorMessage(ApiError.from(caught));
    }
  }

  /** Copy the draft with its latest answers and open the copy. */
  async duplicate(): Promise<void> {
    const { api, sync } = this.#options;
    this.duplicating = true;
    this.duplicateFailure = null;
    try {
      await sync.flush();
      if (sync.snapshot.status !== "saved") {
        this.duplicateFailure = m.draftCategoryUnsaved();
        this.duplicating = false;
        return;
      }
      const { data } = await api.mutate(
        (headers) =>
          submissionDraftDuplicate({
            client: api.client,
            headers,
            path: { draft_id: sync.id },
            body: { client_capabilities: WEB_CAPABILITIES },
          }),
        { idempotencyKey: crypto.randomUUID() },
      );
      location.assign(draftRoute({ id: data.id }).href());
    } catch (caught) {
      this.duplicateFailure = errorMessage(ApiError.from(caught));
      this.duplicating = false;
    }
  }

  /** Delete the draft, then go to the user's builds. Rethrows a failure for `ConfirmDialog`. */
  async discard(): Promise<void> {
    const { api, sync, changes } = this.#options;
    try {
      await api.mutate(
        (headers) =>
          submissionDraftDelete({ client: api.client, headers, path: { draft_id: sync.id } }),
        { idempotencyKey: crypto.randomUUID() },
      );
    } catch (caught) {
      this.discardFailure = errorMessage(ApiError.from(caught));
      throw caught;
    }
    sync.clear();
    changes?.forget(sync.key);
    if (this.#options.onDiscarded) this.#options.onDiscarded();
    else location.assign(myBuildsRoute.href({ query: { done: "deleted" } }));
  }
}
