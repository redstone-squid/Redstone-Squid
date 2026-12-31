import { isEqual } from "es-toolkit";
import { ApiError, unwrap } from "@/api-client/api-error";
import type { BrowserApi } from "@/api-client/mutation";
import {
  submissionDraftChange,
  submissionDraftCreate,
  submissionDraftGet,
} from "@/generated/sdk.gen";
import type {
  DraftChangeRequest,
  DraftCreateRequest,
  DraftProgressResponse,
  FieldOperationRequest,
  StoredDraftResponse,
  SubmissionAttentionIssueResponse,
} from "@/generated/types.gen";

type Answers = StoredDraftResponse["answers"];
type FieldValue = Answers[string];

/** One field edit. `unset` clears a field, empties an optional one, or hides a conditional one. */
export type DraftEdit = { field_id: string } & (
  { kind: "set"; value: FieldValue } | { kind: "unset" }
);

/** What `SaveStatus` shows. */
export type SyncStatus = "saved" | "pending" | "saving" | "offline" | "error" | "conflict";

export type DraftSnapshot = {
  status: SyncStatus;
  /** The stored answers with this tab's unsent edits on top: what the form should show. */
  values: Answers;
  /** This tab's edits of fields another client also changed. `values` has theirs until resolved. */
  conflicts: ReadonlyMap<string, FieldOperationRequest>;
  issues: readonly SubmissionAttentionIssueResponse[];
  /** Required answers counted on the last saved revision; null if the server cannot count them. */
  progress: DraftProgressResponse | null;
  /** The queue was rebuilt from edits a previous page load left unsent. */
  restored: boolean;
  error: ApiError | null;
};

/** The calls the queue makes. All throw `ApiError`. */
export type DraftTransport = {
  /** Save an unsaved draft under its ID; the server may answer with the owner's existing one. */
  create(draftId: string): Promise<StoredDraftResponse>;
  change(draftId: string, body: DraftChangeRequest): Promise<StoredDraftResponse>;
  load(draftId: string): Promise<StoredDraftResponse>;
};

export type DraftSyncOptions = {
  transport: DraftTransport;
  /** The draft exists only in this page until the first edit or `save()` creates it. */
  unsaved?: boolean;
  /**
   * Keep edits in this tab, stored under this name, instead of sending them as they are made.
   * They go out with `flush()`, which an upload also calls.
   */
  hold?: string;
  onChange: (snapshot: DraftSnapshot) => void;
  /** Called once an unsaved draft is saved, with the draft it became. */
  onSaved?: (draft: StoredDraftResponse) => void;
  /** Mirrors unsent edits and the tab's client id; null where storage is blocked. */
  storage: Storage | null;
};

type Saved = {
  revision: number;
  answers: Answers;
  inFlight: DraftChangeRequest | null;
  pending: FieldOperationRequest[];
  conflicts?: FieldOperationRequest[];
};

const TEXT_IDLE_MS = 800;
const MAX_BACKOFF_MS = 30_000;
const CLIENT_KEY = "squid:draft-client";

/**
 * The autosave queue for one draft, as components.md §5 "Draft autosave" specifies.
 *
 * Edits become operations; a field's newer unsent operation replaces its older one. One
 * `DraftChangeRequest` is in flight at a time, against the last acknowledged revision. A batch
 * keeps its idempotency key until the server answers it, so a retry after a lost response
 * replays rather than applying twice. On a revision conflict the queue reloads the draft and
 * rebases unsent operations onto it; a field the other side also changed becomes a conflict.
 * Unsent edits and unresolved conflicts survive a reload through `storage`. An unsaved draft is created before its first
 * batch is sent.
 */
export class DraftSync {
  #id: string;
  #saving: Promise<void> | null;
  readonly #options: DraftSyncOptions;
  readonly #clientId: string;
  #revision: number;
  #answers: Answers;
  #issues: readonly SubmissionAttentionIssueResponse[];
  #progress: DraftProgressResponse | null;
  #inFlight: DraftChangeRequest | null = null;
  #pending = new Map<string, FieldOperationRequest>();
  readonly #conflicts = new Map<string, FieldOperationRequest>();
  #sending = false;
  #draining: Promise<void> | null = null;
  #error: ApiError | null = null;
  #failures = 0;
  #timer: ReturnType<typeof setTimeout> | undefined;
  readonly #restored: boolean;

  constructor(draft: StoredDraftResponse, options: DraftSyncOptions) {
    this.#id = draft.id;
    this.#saving = options.unsaved === true ? null : Promise.resolve();
    this.#options = options;
    this.#revision = draft.revision;
    this.#answers = draft.answers;
    this.#issues = draft.preparation_issues ?? [];
    this.#progress = draft.progress ?? null;
    this.#clientId = this.#read(CLIENT_KEY) ?? crypto.randomUUID();
    this.#write(CLIENT_KEY, this.#clientId);
    const saved = this.#read(this.#storageKey);
    const restored = saved === undefined ? undefined : (JSON.parse(saved) as Saved);
    if (restored) {
      const held = options.hold !== undefined;
      // Held edits can come back to another draft of the same build, which never saw the batch.
      this.#inFlight = held ? null : restored.inFlight;
      this.#pending = new Map(
        [...(held ? (restored.inFlight?.operations ?? []) : []), ...restored.pending].map((op) => [
          op.field_id,
          op,
        ]),
      );
      for (const op of restored.conflicts ?? []) this.#conflicts.set(op.field_id, op);
    }
    if (restored && this.unsent && options.hold === undefined) {
      // The saved base may be older than the page's draft; sending against it then conflicts
      // and rebases, which needs the answers that base had.
      this.#revision = restored.revision;
      this.#answers = restored.answers;
    }
    this.#restored = restored !== undefined;
  }

  get snapshot(): DraftSnapshot {
    const values = new Map(Object.entries(this.#answers));
    for (const op of [...(this.#inFlight?.operations ?? []), ...this.#pending.values()]) {
      if (op.kind === "set") values.set(op.field_id, op.value ?? null);
      else values.delete(op.field_id);
    }
    return {
      status: this.#status(),
      values: Object.fromEntries(values),
      conflicts: new Map(this.#conflicts),
      issues: this.#issues,
      progress: this.#progress,
      restored: this.#restored,
      error: this.#error,
    };
  }

  /** The draft's ID, which saving can change to that of the owner's existing draft. */
  get id(): string {
    return this.#id;
  }

  /** What this tab keeps the draft's edits under. */
  get key(): string {
    return this.#options.hold ?? this.#id;
  }

  /**
   * Make sure the draft exists on the server, creating it if it is unsaved. Uploads and
   * submitting call this, since both need a saved draft even when no answer changed.
   */
  save(): Promise<void> {
    this.#saving ??= this.#options.transport.create(this.#id).then(
      (draft) => {
        if (draft.id !== this.#id) {
          // Another tab saved this build's edit first: carry unsent edits over to that draft.
          this.#write(this.#storageKey, undefined);
          this.#id = draft.id;
        }
        this.#rebase(draft);
        this.#options.onSaved?.(draft);
        this.#changed();
      },
      (caught: unknown) => {
        this.#saving = null;
        throw caught;
      },
    );
    return this.#saving;
  }

  /**
   * Reload the draft after something other than an answer changed it, such as a new schematic,
   * which decides what is required.
   */
  async refresh(): Promise<void> {
    if (this.#saving === null) return;
    await this.flush();
    const remote = await this.#options.transport.load(this.#id);
    // Edits made while loading bring newer progress with their own response.
    if (this.unsent || remote.revision < this.#revision) return;
    this.#accept(remote);
    this.#changed();
  }

  /** The last revision the server acknowledged. */
  get revision(): number {
    return this.#revision;
  }

  /** True while an edit has not reached the server; the page guards `beforeunload` with it. */
  get unsent(): boolean {
    return this.#inFlight !== null || this.#pending.size > 0;
  }

  /**
   * Queue an edit. Text sends after `TEXT_IDLE_MS` without typing (or on `flush()` at blur);
   * choices, toggles and uploads pass `"now"`. Editing a conflicted field settles it as mine.
   */
  edit(edit: DraftEdit, when: "idle" | "now"): void {
    this.#conflicts.delete(edit.field_id);
    this.#pending.set(edit.field_id, { ...edit, operation_id: crypto.randomUUID() });
    this.#changed();
    this.#schedule(when === "now" ? 0 : TEXT_IDLE_MS);
  }

  /**
   * Drop a field's unsent edit, as when the user's latest value is invalid: the draft keeps
   * its saved answer instead of an earlier keystroke. An edit already in flight still lands.
   */
  revert(fieldId: string): void {
    if (this.#pending.delete(fieldId)) this.#changed();
  }

  /** Settle a conflict: resend my value, or keep the one the draft already has. */
  resolve(fieldId: string, choice: "mine" | "theirs"): void {
    const conflict = this.#conflicts.get(fieldId);
    if (!conflict) return;
    this.#conflicts.delete(fieldId);
    if (choice === "mine") {
      this.#pending.set(fieldId, { ...conflict, operation_id: crypto.randomUUID() });
      this.#schedule(0);
    }
    this.#changed();
  }

  /** Forget every edit that is not on the server, once the draft itself is deleted. */
  clear(): void {
    clearTimeout(this.#timer);
    this.#inFlight = null;
    this.#pending.clear();
    this.#conflicts.clear();
    this.#changed();
  }

  /**
   * Send now: the batch waiting on a failure, else the pending edits, and keep sending until
   * nothing is pending or a request fails. While a request is in flight this returns the same
   * drain, so awaiting it means every edit made so far has been answered.
   */
  flush(): Promise<void> {
    clearTimeout(this.#timer);
    this.#draining ??= this.#drain().finally(() => (this.#draining = null));
    return this.#draining;
  }

  async #drain(): Promise<void> {
    if (this.unsent) {
      try {
        await this.save();
      } catch (caught) {
        this.#fail(ApiError.from(caught));
        this.#changed();
        return;
      }
    }
    do {
      if (this.#inFlight === null) {
        if (this.#pending.size === 0) return;
        this.#inFlight = {
          base_revision: this.#revision,
          client_instance_id: this.#clientId,
          idempotency_key: crypto.randomUUID(),
          operations: this.#pending.values().toArray(),
        };
        this.#pending.clear();
      }
      this.#sending = true;
      this.#changed();
      try {
        this.#accept(await this.#options.transport.change(this.#id, this.#inFlight));
      } catch (caught) {
        await this.#recover(ApiError.from(caught));
      } finally {
        this.#sending = false;
        this.#changed();
      }
    } while (this.#error === null && this.#pending.size > 0);
  }

  /**
   * Start syncing: send edits a previous load left unsent, retry when the browser comes back
   * online, and ask before leaving while edits are unsent or in conflict. Returns the cleanup.
   */
  connect(target: Window): () => void {
    const held = this.#options.hold !== undefined;
    const online = (): void => {
      if (!held) void this.flush();
    };
    const leaving = (event: BeforeUnloadEvent): void => {
      // The site asks with an event of its own before it swaps the page, which the tab outlives.
      if (held && !event.isTrusted) return;
      if (this.unsent || this.#conflicts.size > 0) event.preventDefault();
    };
    target.addEventListener("online", online);
    target.addEventListener("beforeunload", leaving);
    if (this.unsent && !held) void this.flush();
    return () => {
      clearTimeout(this.#timer);
      target.removeEventListener("online", online);
      target.removeEventListener("beforeunload", leaving);
    };
  }

  #accept(draft: StoredDraftResponse): void {
    this.#inFlight = null;
    this.#revision = draft.revision;
    this.#answers = draft.answers;
    this.#issues = draft.preparation_issues ?? [];
    this.#progress = draft.progress ?? null;
    this.#error = null;
    this.#failures = 0;
  }

  async #recover(failure: ApiError): Promise<void> {
    let error = failure;
    if (error.conflict) {
      try {
        this.#rebase(await this.#options.transport.load(this.#id));
        return;
      } catch (caught) {
        error = ApiError.from(caught);
      }
    }
    // A batch that will be retried keeps its key: the server may have applied it before the
    // response was lost.
    if (!this.#fail(error) && this.#inFlight) {
      // The server refused this batch, so resending it cannot succeed. Return its operations
      // to the queue behind newer edits, so fixing a field replaces the refused value.
      for (const op of this.#inFlight.operations) {
        if (!this.#pending.has(op.field_id)) this.#pending.set(op.field_id, op);
      }
      this.#inFlight = null;
    }
  }

  /** Record a failed request, and retry later if it may succeed then. Returns whether it will. */
  #fail(error: ApiError): boolean {
    this.#error = error;
    if (!error.offline && error.status < 500) return false;
    this.#failures += 1;
    this.#schedule(Math.min(1000 * 2 ** (this.#failures - 1), MAX_BACKOFF_MS));
    return true;
  }

  #rebase(remote: StoredDraftResponse): void {
    const local = new Map<string, FieldOperationRequest>();
    for (const op of [...(this.#inFlight?.operations ?? []), ...this.#pending.values()]) {
      local.set(op.field_id, op);
    }
    const base = this.#answers;
    this.#pending = new Map();
    for (const op of local.values()) {
      const theirs = remote.answers[op.field_id];
      // A change that already landed, such as our own batch whose response was lost.
      if (isEqual(theirs, op.kind === "set" ? op.value : undefined)) continue;
      if (isEqual(theirs, base[op.field_id])) this.#pending.set(op.field_id, op);
      else this.#conflicts.set(op.field_id, op);
    }
    this.#accept(remote);
  }

  #status(): SyncStatus {
    if (this.#conflicts.size > 0) return "conflict";
    if (this.#error) return this.#error.offline ? "offline" : "error";
    if (this.#sending) return "saving";
    return this.unsent ? "pending" : "saved";
  }

  #schedule(delay: number): void {
    if (this.#options.hold !== undefined) return;
    clearTimeout(this.#timer);
    this.#timer = setTimeout(() => void this.flush(), delay);
  }

  #changed(): void {
    if (this.unsent || this.#conflicts.size > 0) {
      const saved: Saved = {
        revision: this.#revision,
        answers: this.#answers,
        inFlight: this.#inFlight,
        pending: this.#pending.values().toArray(),
        conflicts: this.#conflicts.values().toArray(),
      };
      this.#write(this.#storageKey, JSON.stringify(saved));
    } else {
      this.#write(this.#storageKey, undefined);
    }
    this.#options.onChange(this.snapshot);
  }

  get #storageKey(): string {
    return `squid:draft:${this.key}`;
  }

  // Storage can throw when the visitor blocks site data; the queue then just isn't mirrored.
  #read(key: string): string | undefined {
    try {
      return this.#options.storage?.getItem(key) ?? undefined;
    } catch {
      return undefined;
    }
  }

  #write(key: string, value: string | undefined): void {
    try {
      if (value === undefined) this.#options.storage?.removeItem(key);
      else this.#options.storage?.setItem(key, value);
    } catch {
      // See #read.
    }
  }
}

/**
 * The real calls for one draft, sent with the write headers `BrowserApi` adds. `start` is what
 * creating an unsaved draft asks for besides its ID.
 */
export function draftTransport(
  api: BrowserApi,
  start?: Omit<DraftCreateRequest, "draft_id">,
): DraftTransport {
  return {
    create: async (draftId) => {
      if (start === undefined) throw new Error("This draft has nothing to create it from.");
      return (
        await api.mutate(
          (headers) =>
            submissionDraftCreate({
              client: api.client,
              body: { ...start, draft_id: draftId },
              headers,
            }),
          { idempotencyKey: crypto.randomUUID() },
        )
      ).data;
    },
    change: async (draftId, body) =>
      (
        await api.mutate(
          (headers) =>
            submissionDraftChange({
              client: api.client,
              path: { draft_id: draftId },
              body,
              headers,
            }),
          { idempotencyKey: body.idempotency_key },
        )
      ).data.draft,
    load: async (draftId) =>
      unwrap(await submissionDraftGet({ client: api.client, path: { draft_id: draftId } })),
  };
}
