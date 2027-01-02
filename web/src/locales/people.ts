import type { Platform, PublicHandle } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";

const platforms = {
  discord: m.creatorIdentityDiscord,
  java: m.creatorIdentityJava,
  bedrock: m.creatorIdentityBedrock,
  youtube: m.personPlatformYoutube,
  github: m.personPlatformGithub,
  website: m.personPlatformWebsite,
} satisfies Record<Platform, () => string>;

export const platformLabel = (platform: Platform): string => platforms[platform]();

/** The platforms a handle can be typed for. A web address says its own, so it needs none. */
export const platformOptions = () => [
  { value: "", label: m.personHandleLink() },
  ...(["discord", "java", "bedrock", "youtube", "github"] as const).map((value) => ({
    value,
    label: platformLabel(value),
  })),
];

/** What a handle is called in a list: the owner's label, a site's address, or the username. */
export function handleName({ platform, value, label }: PublicHandle): string {
  if (label != null) return label;
  if (platform === "website") return value.replace(/^https:\/\/(?:www\.)?/, "");
  // A channel ID means nothing to a reader. The link still leads to it.
  return platform === "youtube" && value.startsWith("channel/") ? m.personChannel() : value;
}

/** The text of `HandleFields`. */
export const handleFieldLabels = () => ({
  label: m.personHandles(),
  hint: m.personHandlesHint(),
  platform: m.personHandlePlatform(),
  value: m.personHandleValue(),
  example: m.personHandleExample(),
  visibility: m.personHandleVisibility(),
  add: m.personHandleAdd(),
  remove: (row: string) => m.personHandleRemove({ row }),
  rowLabel: (n: number) => m.personHandleRow({ n }),
  removed: (n: number) => m.personHandleRemoved({ n }),
});

/** Who may see a handle, as staff choose it. */
export const visibilityOptions = () => [
  { value: "public", label: m.personHandlePublic() },
  { value: "staff", label: m.personHandleStaff() },
];
