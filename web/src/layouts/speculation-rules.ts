import { LOCALES } from "@/locales/locale";

/**
 * Fetch a same-origin page when the visitor hovers or presses its link, so it opens at once.
 * Prefetch rather than prerender: a prerendered page would run its scripts and count a visit.
 * `astro.config.ts` hashes this exact text into the content security policy.
 */
export const SPECULATION_RULES = JSON.stringify({
  prefetch: [
    {
      where: {
        and: [
          { href_matches: "/*" },
          { not: { href_matches: "/api/*" } },
          { not: { href_matches: "/telemetry/*" } },
          // The records entry depends on the saved scope and listings remember actual visits.
          ...Object.values(LOCALES).flatMap(({ prefix }) => [
            { not: { href_matches: `${prefix}/records` } },
            { not: { href_matches: `${prefix}/records/:edition(java|bedrock)` } },
            // Opening a notification marks it read.
            { not: { href_matches: `${prefix}/notifications/*` } },
          ]),
          { not: { selector_matches: "[rel~=nofollow], [download]" } },
        ],
      },
      eagerness: "moderate",
    },
  ],
});
