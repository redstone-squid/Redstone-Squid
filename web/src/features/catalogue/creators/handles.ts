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
  return label ?? (platform === "website" ? value.replace(/^https:\/\/(?:www\.)?/, "") : value);
}

/** One row of `HandleFields` as typed. */
export type HandleRow = { platform: string; text: string; visibility: string };
export const blankHandle = (): HandleRow => ({ platform: "", text: "", visibility: "public" });
export const MAX_HANDLES = 10;

/** What the visitor typed into a suggestion form that failed, and why it did. */
export type TypedSuggestion = {
  message: string;
  name: string;
  handles: HandleRow[];
  source: string;
  person: { text: string; id: string };
  credits: string[];
};
