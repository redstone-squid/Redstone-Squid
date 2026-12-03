/** Context a `FilterPanel` reads to learn that a hydrated `FilterBar` applies its changes. */
export const LIVE_FILTERS = Symbol("live filters");
export type LiveFilters = { readonly hydrated: boolean };
