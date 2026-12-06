import { localizePath, type Locale } from "@/locales/locale";

import {
  patchQuery,
  readQuery,
  type QueryFields,
  type QueryPatch,
  type QueryState,
  type QueryValue,
} from "./query";

type State = Record<string, QueryValue | undefined>;
type Project<Query extends State> = (context: NavigationContext) => QueryPatch<Query>;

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

type LinkOptions<Query> = { query?: QueryPatch<Query>; fragment?: string };

const BASE = "https://catalogue.invalid";

/** A destination owns its path, query fields and projection from navigation context. */
export class Route<Query extends State> {
  constructor(
    readonly path: string,
    private readonly project: Project<Query> = () => ({}),
  ) {}

  href(options: LinkOptions<Query> = {}, context: NavigationContext = {}): string {
    return this.from(new URL(BASE), options, context);
  }

  /** Reuse a source URL's query at this path, as in a canonical redirect or edition switch. */
  from(source: URL, options: LinkOptions<Query> = {}, context: NavigationContext = {}): string {
    const target = new URL(this.path, BASE);
    target.search = source.search;
    patchQuery(target.searchParams, this.project(context));
    if (options.query !== undefined) patchQuery(target.searchParams, options.query);
    target.hash = options.fragment ?? "";
    return localizePath(target.href, context.locale);
  }

  at(url: URL, context: NavigationContext = {}): RouteNavigation<Query> {
    return new RouteNavigation<Query>(url, context, this.project(context));
  }
}

class QueryRoute<Fields extends QueryFields> extends Route<QueryState<Fields>> {
  constructor(
    path: string,
    private readonly fields: Fields,
    project?: Project<QueryState<Fields>>,
  ) {
    super(path, project);
  }

  read(source: URL | URLSearchParams): QueryState<Fields> {
    return readQuery(this.fields, source instanceof URL ? source.searchParams : source);
  }

  /** GET forms submit empty strings for unfilled controls. Keep the rest of the address. */
  withoutEmptyFields(source: URL): string | undefined {
    const clean = new URL(source);
    for (const [key, value] of source.searchParams) {
      if (value === "") clean.searchParams.delete(key, value);
    }
    return clean.search === source.search ? undefined : this.from(clean);
  }
}

type EmptyFields = Record<string, never>;

export function defineRoute<const Fields extends QueryFields = EmptyFields>(
  path: string,
  fields: Fields = {} as Fields,
  project?: Project<QueryState<Fields>>,
): QueryRoute<Fields> {
  return new QueryRoute(path, fields, project);
}

type ParametersOf<Pattern extends string> = Pattern extends `${infer Segment}/${infer Rest}`
  ? ParametersOf<Segment> | ParametersOf<Rest>
  : Pattern extends `:${infer Name}`
    ? Name
    : never;

type PathParams<Pattern extends string> = Record<ParametersOf<Pattern>, string | number>;

/** Bind decoded values to a route pattern with required, whole-segment parameters. */
export function defineDynamicRoute<
  const Pattern extends string,
  const Fields extends QueryFields = EmptyFields,
>(
  pattern: Pattern,
  fields: Fields = {} as Fields,
  project?: (
    context: NavigationContext,
    params: PathParams<Pattern>,
  ) => QueryPatch<QueryState<Fields>>,
) {
  function bind(params: PathParams<Pattern>): QueryRoute<Fields> {
    const path = pattern.replaceAll(/\/:([a-z][a-zA-Z0-9]*)(?=\/|$)/g, (_segment, name: string) => {
      const value = params[name as keyof typeof params];
      if (value === undefined || value === "" || value === "." || value === "..")
        throw new Error(`Invalid value for path parameter "${name}".`);
      return `/${encodeURIComponent(String(value))}`;
    });
    return new QueryRoute(path, fields, project && ((context) => project(context, params)));
  }
  return Object.assign(bind, {
    read: (source: URL | URLSearchParams) =>
      readQuery(fields, source instanceof URL ? source.searchParams : source),
  });
}

/** A feature binds its declared fields and resolved scope values to the rendered route. */
export class RouteNavigation<Query extends State> {
  constructor(
    private readonly url: URL,
    private readonly context: NavigationContext = {},
    private readonly retained: QueryPatch<Query> = {},
  ) {}

  /** The destination selects which context to use. Explicit query changes take precedence. */
  link<Target extends State>(
    destination: Route<Target>,
    options: LinkOptions<NoInfer<Target>> = {},
  ): string {
    return destination.href(options, this.context);
  }

  private current(changes: QueryPatch<Query>): URL {
    const target = new URL(this.url);
    patchQuery(target.searchParams, this.retained);
    patchQuery(target.searchParams, changes);
    return target;
  }

  /** Keep unrelated entries, including repeated keys. Null removes a field. */
  update(changes: QueryPatch<Query>): string {
    const target = this.current(changes);
    return localizePath(target.href, this.context.locale);
  }

  /** Visible controls own fields. Fixed values survive both submission and reset. */
  form(fields: readonly (keyof Query & string)[], fixed: QueryPatch<Query> = {}): FormDestination {
    const target = this.current(fixed);
    for (const field of fields) target.searchParams.delete(field);
    return {
      action: localizePath(target.pathname, this.context.locale),
      hidden: [...target.searchParams],
      resetHref: localizePath(target.href, this.context.locale),
    };
  }
}
