import type { Client } from "@/generated/client";
import { titleBaselineGet } from "@/generated/sdk.gen";
import type { BaselinePreferences } from "@/generated/types.gen";
import { load } from "@/server/api";

/** How long signed-out visitors share one answer; a changed default reaches them within this. */
const SHARED_TTL_MS = 30_000;

let shared: { expiresAt: number; preferences: Promise<BaselinePreferences> } | undefined;

/**
 * Load the title conventions for a page. Signed-out visitors all get the same answer, so
 * they share one copy instead of each asking the API before every page renders.
 */
export function loadBaselines(
  client: Client,
  cookie: string | undefined,
): Promise<BaselinePreferences> {
  if (cookie !== undefined) return load(titleBaselineGet({ client, headers: { Cookie: cookie } }));
  const now = Date.now();
  if (shared === undefined || shared.expiresAt <= now) {
    const preferences = load(titleBaselineGet({ client }));
    const entry = { expiresAt: now + SHARED_TTL_MS, preferences };
    shared = entry;
    // Retry on the next page instead of serving a failure for the whole window.
    preferences.catch(() => {
      if (shared === entry) shared = undefined;
    });
  }
  return shared.preferences;
}
