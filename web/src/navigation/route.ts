import { localizePath, type Locale } from "@/locales/locale";

type Value = string | number | readonly string[];
type Patch<State> = { [K in keyof State]?: State[K] | null };

type FormDestination = {
  action: string;
  hidden: [string, string][];
  resetHref: string;
};

/** Features extend this interface with context their destinations can consume. */
// eslint-disable-next-line @typescript-eslint/consistent-type-definitions -- Context keys use interface merging.
export interface NavigationContext {
  locale?: Locale;
}

type LinkOptions<State> = { query?: Patch<State>; fragment?: string };

const BASE = "https://catalogue.invalid";

/** A destination owns its path, query fields and projection from navigation context. */
export class Route<State extends Record<string, Value>> {
  constructor(
    readonly path: string,
    private readonly project: (context: NavigationContext) => Patch<State> = () => ({}),
  ) {}

  href(options: LinkOptions<State> = {}, context: NavigationContext = {}): string {
    const target = new URL(this.path, BASE);
    write(target.searchParams, this.project(context));
    if (options.query !== undefined) write(target.searchParams, options.query);
    target.hash = options.fragment ?? "";
    return localizePath(target.href, context.locale);
  }

  at(url: URL, context: NavigationContext = {}): RouteNavigation<State> {
    return new RouteNavigation<State>(url, context, this.project(context));
  }
}

function write(params: URLSearchParams, patch: Record<string, Value | null | undefined>) {
  for (const [key, value] of Object.entries(patch)) {
    if (value === undefined) continue;
    if (value === null) params.delete(key);
    else if (typeof value === "object") {
      params.delete(key);
      for (const item of value) params.append(key, item);
    } else params.set(key, String(value));
  }
}

/** A feature binds its declared fields and resolved scope values to the rendered route. */
export class RouteNavigation<State extends Record<string, Value>> {
  constructor(
    private readonly url: URL,
    private readonly context: NavigationContext = {},
    private readonly retained: Patch<State> = {},
  ) {}

  /** The destination selects which context to use. Explicit query changes take precedence. */
  link<Target extends Record<string, Value>>(
    destination: Route<Target>,
    options: LinkOptions<NoInfer<Target>> = {},
  ): string {
    return destination.href(options, this.context);
  }

  private current(changes: Patch<State>): URL {
    const target = new URL(this.url);
    write(target.searchParams, this.retained);
    write(target.searchParams, changes);
    return target;
  }

  /** Keep unrelated entries, including repeated keys. Null removes a field. */
  update(changes: Patch<State>): string {
    const target = this.current(changes);
    return localizePath(target.href, this.context.locale);
  }

  /** Visible controls own fields. Fixed values survive both submission and reset. */
  form(fields: readonly (keyof State & string)[], fixed: Patch<State> = {}): FormDestination {
    const target = this.current(fixed);
    for (const field of fields) target.searchParams.delete(field);
    return {
      action: localizePath(target.pathname, this.context.locale),
      hidden: [...target.searchParams],
      resetHref: localizePath(target.href, this.context.locale),
    };
  }
}
