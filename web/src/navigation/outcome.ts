/**
 * Fields that report what a form did, once. The browser drops them from the address after the
 * page shows the notice, so a reload or shared link doesn't repeat it.
 */
export const OUTCOME_FIELDS = ["done", "decided_version", "failed", "mapped", "removed"] as const;
