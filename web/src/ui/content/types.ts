/**
 * A machine-readable date or duration, rendered by `Timestamp`. Messages format the visible
 * `label` (such as "3 days ago" or "14 gt") so translators control it; `title` can carry
 * another form of the value, shown on hover. `datetime` is ISO 8601, such as `2026-11-29`
 * or `PT0.7S`.
 */
export type TimeText = { datetime: string; label: string; title?: string };
