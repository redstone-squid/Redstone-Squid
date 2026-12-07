import type { LucideIcon } from "@lucide/svelte";
import Gamepad2 from "@lucide/svelte/icons/gamepad-2";
import Pickaxe from "@lucide/svelte/icons/pickaxe";
import type { IdentityDetail, IdentityProvider, MergePreviewDetail } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import DiscordLogo from "@/ui/content/DiscordLogo.svelte";

const providers = {
  discord: { label: m.settingsProviderDiscord, icon: DiscordLogo },
  java: { label: m.settingsProviderJava, icon: Pickaxe },
  bedrock: { label: m.settingsProviderBedrock, icon: Gamepad2 },
} satisfies Record<IdentityProvider, { label: () => string; icon: LucideIcon }>;

/** The name of a sign-in or game account's service, such as "Minecraft: Java Edition". */
export function providerLabel(provider: IdentityProvider): string {
  return providers[provider].label();
}

export function providerIcon(provider: IdentityProvider): LucideIcon {
  return providers[provider].icon;
}

/** What an identity is called: its display name, or its ID when the service gave none. */
export function identityName(identity: Pick<IdentityDetail, "display_name" | "subject">): string {
  return identity.display_name ?? identity.subject;
}

/** What merging another account into this one moves, one sentence each. */
export function mergeSummary(preview: MergePreviewDetail): string[] {
  const names = preview.alias_names ?? [];
  return [
    ...(names.length > 0 ? [m.settingsMergeNames({ names: names.join(", ") })] : []),
    m.settingsMergeIdentities({ count: preview.identity_count ?? 0 }),
    m.settingsMergeBuilds({ count: preview.build_count ?? 0 }),
    m.settingsMergeProfileDeleted(),
  ];
}
