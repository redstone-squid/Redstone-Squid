import type { BuildMedia } from "@/generated/types.gen";

/**
 * The preview URL when it is safe to show: HTTPS or same-origin. The API should never send
 * others, but it is untrusted input.
 */
export function previewUrl(preview: { url: string } | null): string | null {
  const url = preview?.url;
  if (url === undefined) return null;
  if (url.startsWith("/") && !url.startsWith("//")) return url;
  return URL.canParse(url) && url.startsWith("https://") ? url : null;
}

// Uploads are kept in their original container; only these play in every current browser.
const PLAYABLE_VIDEO_TYPES = new Set(["video/mp4", "video/webm"]);

/**
 * How the gallery shows one media item, or null when only a link can: an untrusted URL, or a
 * video that is neither a playable upload nor a known host's player. Missing sizes are
 * estimates the gallery tolerates.
 */
export function galleryItem(media: BuildMedia) {
  const thumb = previewUrl({ url: media.thumbnail_url ?? "" });
  if (media.kind !== "video") {
    const src = previewUrl(media);
    if (src === null) return null;
    const size = { width: media.width ?? 1600, height: media.height ?? 1000 };
    return { kind: "image" as const, src, thumb: thumb ?? src, ...size };
  }
  const embed = previewUrl({ url: media.embed_url ?? "" });
  const playable = PLAYABLE_VIDEO_TYPES.has(media.content_type ?? "");
  const src = embed ?? (playable ? previewUrl(media) : null);
  if (src === null) return null;
  const size = { width: media.width ?? 1600, height: media.height ?? 900 };
  return { kind: embed === null ? ("video" as const) : ("embed" as const), src, thumb, ...size };
}
