/** Where one file in a `MediaUploader` stands. `removed` keeps the row so it can be undone. */
export type MediaStatus = "queued" | "uploading" | "processing" | "ready" | "failed" | "removed";

export type MediaItem = {
  id: string;
  name: string;
  status: MediaStatus;
  /** Upload progress from 0 to 100, while `uploading`. */
  progress?: number;
  /** Size it when known, such as a server thumbnail; a file still uploading has none. */
  thumb?: { src: string; width?: number; height?: number };
  preview?: { kind: "image" | "video"; src?: string };
  error?: string;
  /** True for the main file and false for files that could become it; leave it out otherwise. */
  primary?: boolean;
  /** False until the server has registered an in-flight upload. */
  removable?: boolean;
  /** False for a `failed` file that would fail again, which then has no Retry. */
  retryable?: boolean;
};

/**
 * The text a `MediaUploader` shows. Icon buttons take the file name, so each is named
 * uniquely; Undo and Retry are described by the file name instead.
 */
export type MediaLabels = {
  drop: string;
  browse: string;
  status: Record<MediaStatus, string>;
  primary: string;
  remove: (name: string) => string;
  undo: string;
  retry: string;
  setPrimary: (name: string) => string;
  /** The aggregate announcement, such as "2 files uploaded, 1 failed". */
  summary: (counts: { ready: number; failed: number }) => string;
};
