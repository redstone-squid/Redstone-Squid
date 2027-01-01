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
export const postFiles = (issues: CatalogueIssue[]): PostFile[] =>
  new Map(
    issues.flatMap(({ id, revision, attachments }) =>
      attachments.map(({ identity, filename, mime, state }, index): [string, PostFile] => [
        identity,
        {
          identity,
          filename,
          mime,
          state,
          src: originalFileRoute.href({ query: { build: id, index, revision } }),
          build: id,
          revision,
        },
      ]),
    ),
  )
    .values()
    .toArray();
