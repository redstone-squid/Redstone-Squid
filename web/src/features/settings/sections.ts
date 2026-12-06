import { settingRoute } from "@/navigation/accounts";
import type { LucideIcon } from "@lucide/svelte";
import AppWindow from "@lucide/svelte/icons/app-window";
import Bell from "@lucide/svelte/icons/bell";
import Link2 from "@lucide/svelte/icons/link-2";
import Medal from "@lucide/svelte/icons/medal";
import Server from "@lucide/svelte/icons/server";
import ShieldCheck from "@lucide/svelte/icons/shield-check";
import SlidersHorizontal from "@lucide/svelte/icons/sliders-horizontal";
import UserRound from "@lucide/svelte/icons/user-round";
import UserRoundCog from "@lucide/svelte/icons/user-round-cog";
import * as m from "@/locales/messages.gen";

/**
 * One settings page. `id` is also its route segment: `/settings/<id>`, served by
 * `src/pages/settings/<id>.astro`.
 */
export type SettingsSection = {
  id: string;
  icon: LucideIcon;
  label: () => string;
};

type SettingsGroup = { heading: () => string; sections: SettingsSection[] };

/**
 * Every settings page, in the order the sidebar and command palette show them.
 * See docs/plans/web-components/settings.md for what belongs on each page.
 */
export const SETTINGS_GROUPS: SettingsGroup[] = [
  {
    heading: m.settingsGroupPublic,
    sections: [
      {
        id: "profile",
        icon: UserRound,
        label: m.settingsProfile,
      },
      {
        id: "credits",
        icon: Medal,
        label: m.settingsCredits,
      },
    ],
  },
  {
    heading: m.settingsGroupSite,
    sections: [
      {
        id: "preferences",
        icon: SlidersHorizontal,
        label: m.settingsPreferences,
      },
      {
        id: "notifications",
        icon: Bell,
        label: m.settingsNotifications,
      },
    ],
  },
  {
    heading: m.settingsGroupAccess,
    sections: [
      {
        id: "connections",
        icon: Link2,
        label: m.settingsConnections,
      },
      {
        id: "security",
        icon: ShieldCheck,
        label: m.settingsSecurity,
      },
      {
        id: "apps",
        icon: AppWindow,
        label: m.settingsApps,
      },
      {
        id: "servers",
        icon: Server,
        label: m.settingsServers,
      },
    ],
  },
  {
    heading: m.settingsGroupAccount,
    sections: [
      {
        id: "account",
        icon: UserRoundCog,
        label: m.settingsAccount,
      },
    ],
  },
];

export const SETTINGS_SECTIONS: SettingsSection[] = SETTINGS_GROUPS.flatMap(
  (group) => group.sections,
);

/** The localized address of a settings page. */
export function settingsHref(section: SettingsSection): string {
  return settingRoute({ section: section.id }).href();
}
