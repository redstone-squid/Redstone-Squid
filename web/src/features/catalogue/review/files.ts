import type { CatalogueIssue, IssueAttachment } from "@/generated/types.gen";
import * as m from "@/locales/messages-workspace.gen";
import { originalFileRoute } from "@/navigation/review";

/** An unsorted file, read through one of the builds it might show. */
export type PostFile = {
  identity: string;
  filename: string;
  /** Null for a file that can't be shown. */
  mime: string | null;
  /** Only a ready file can be published on a build. */
  state: IssueAttachment["state"];
  src: string;
  candidates: number[];
  build: number;
  revision: number;
};

/** Why a file belongs to none of its builds. */
export const DISMISSALS = {
  published: m.workspaceRepeat,
  unrelated: m.workspaceUnrelated,
} as const;
export type Dismissal = keyof typeof DISMISSALS;
export const isDismissal = (value: string): value is Dismissal => Object.hasOwn(DISMISSALS, value);

/** What a file's boxes and choices call the build being split off, which has no ID yet. */
export const NEW_BUILD = 0;

/** The field of the builds a file shows, and of why it shows none. */
export const fileField = (identity: string) => `file-${identity}`;
export const reasonField = (identity: string) => `reason-${identity}`;

/** Each file the builds of a post share, once. */
export function postFiles(issues: CatalogueIssue[]): PostFile[] {
  const files = new Map<string, PostFile>();
  for (const { id, revision, attachments } of issues) {
    for (const [index, { identity, filename, mime, state }] of attachments.entries()) {
      const existing = files.get(identity);
      if (existing) {
        existing.candidates.push(id);
        continue;
      }
      files.set(identity, {
        identity,
        filename,
        mime,
        state,
        src: originalFileRoute.href({ query: { build: id, index, revision } }),
        candidates: [id],
        build: id,
        revision,
      });
    }
  }
  return files.values().toArray();
}
