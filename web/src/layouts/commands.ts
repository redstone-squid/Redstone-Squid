import { recordsEntry } from "@/features/catalogue/records/records-route";
import { buildsRoute } from "@/features/catalogue/builds/builds-route";
import { listingHref } from "@/features/catalogue/filters/saved-filters";
import { SETTINGS_SECTIONS, settingsHref } from "@/features/settings/sections";
import type { SessionSnapshot } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import {
  favouritesRoute,
  myCollectionsRoute,
  requestsRoute,
  savedFiltersRoute,
} from "@/navigation/accounts";
import { accessRoute } from "@/navigation/access";
import { myBuildsRoute } from "@/navigation/builds";
import { notificationsRoute } from "@/navigation/notifications";
import { pollsRoute } from "@/navigation/polls";
import { reviewRoute } from "@/navigation/review";
import { aboutRoute, homeRoute } from "@/navigation/site";
import { patternsRoute, restrictionsRoute, rulesRoute, tagsRoute } from "@/navigation/tags";
import type { Destination } from "@/ui/lib/hotkeys";

/**
 * A listing's address in the header and its search. The visitor's default filter opens from there;
 * a plain /builds address stays unfiltered, so clearing the filters and links from other people
 * show everything.
 */
export function listingEntry(
  session: SessionSnapshot | null,
  listing: "builds" | "records",
): string {
  const saved = session?.default_filters?.find((filter) => filter.filter.listing === listing);
  if (saved !== undefined) return listingHref(saved.filter);
  return listing === "builds" ? buildsRoute.href() : recordsEntry.href();
}

/**
 * The pages this visitor can open from anywhere, in the order search lists them. `key` follows `g` as a
 * shortcut, so each must be unique.
 */
export function siteCommands(session: SessionSnapshot | null): Destination[] {
  return [
    { label: m.navBuilds(), href: listingEntry(session, "builds"), key: "b" },
    { label: m.navRecords(), href: listingEntry(session, "records"), key: "r" },
    { label: m.navRules(), href: rulesRoute.href() },
    { label: m.tagsPatterns(), href: patternsRoute.href(), key: "t" },
    { label: m.tagsRestrictions(), href: restrictionsRoute.href() },
    { label: m.tagsCommunity(), href: tagsRoute.href() },
    { label: m.pollsTitle(), href: pollsRoute.href() },
    { label: m.navAbout(), href: aboutRoute.href() },
    { label: m.navSubmit(), href: myBuildsRoute.href() },
    { label: m.navHome(), href: homeRoute.href(), key: "h" },
    ...(session?.user
      ? [
          { label: m.accountBuilds(), href: myBuildsRoute.href(), key: "m" },
          { label: m.notificationsTitle(), href: notificationsRoute.href(), key: "n" },
          { label: m.favouritesTitle(), href: favouritesRoute.href(), key: "f" },
          { label: m.collectionsTitle(), href: myCollectionsRoute.href(), key: "c" },
          { label: m.savedFilters(), href: savedFiltersRoute.href() },
          { label: m.requestsTitle(), href: requestsRoute.href() },
          // The count is null for people who can read no review queue.
          ...(session.counts.review_queue == null
            ? []
            : [{ label: m.submissionReviewQueue(), href: reviewRoute.href(), key: "q" }]),
          ...(session.permissions.includes("perm.subject.inspect")
            ? [{ label: m.accessTitle(), href: accessRoute.href() }]
            : []),
          ...SETTINGS_SECTIONS.map((section) => ({
            label: m.settingsCommand({ section: section.label() }),
            href: settingsHref(section),
          })),
        ]
      : []),
  ];
}
