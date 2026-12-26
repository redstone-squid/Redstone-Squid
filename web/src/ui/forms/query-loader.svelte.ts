type QueryOptions<T> = {
  query: string;
  load: (query: string, signal: AbortSignal) => Promise<T>;
  debounceMs: number;
  /** Shorter queries, after trimming, pause loading. */
  minQueryLength?: number;
};

/**
 * Loads results for typed text, as `Autocomplete` and `Combobox` do: it waits for
 * `debounceMs` of quiet, and a new query aborts the request before it, so a slow stale
 * response never replaces a newer one. Create it while a component initializes; it reads
 * `options` in an effect, so every reactive value the getter reads restarts the load. The
 * getter returns `null` to pause, such as while the list is closed.
 *
 * Only the latest successful query has a `current` result. `loading` includes the debounce,
 * so a previous suggestion can never replace part of the new text.
 */
export class QueryLoader<T> {
  current = $state.raw<T>();
  status = $state<"idle" | "loading" | "ready" | "failed">("idle");

  constructor(options: () => QueryOptions<T> | null) {
    $effect(() => {
      const next = options();
      this.current = undefined;
      if (next === null || next.query.trim().length < (next.minQueryLength ?? 0)) {
        this.status = "idle";
        return;
      }
      const { query, load, debounceMs } = next;
      this.status = "loading";
      const controller = new AbortController();
      const timer = window.setTimeout(() => {
        load(query, controller.signal)
          .then((result) => {
            if (controller.signal.aborted) return;
            this.current = result;
            this.status = "ready";
          })
          .catch(() => {
            if (!controller.signal.aborted) this.status = "failed";
          });
      }, debounceMs);
      return () => {
        window.clearTimeout(timer);
        controller.abort();
      };
    });
  }
}
