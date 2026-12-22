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
type TransferOptions<Query> = LinkOptions<Query> & { keep?: readonly (keyof Query & string)[] };

const BASE = "https://catalogue.invalid";

/** A destination owns its path, query fields and projection from navigation context. */
class Route<Fields extends QueryFields> {
  constructor(
    readonly path: string,
    private readonly fields: Fields,
    private readonly project: Project<QueryState<Fields>> = () => ({}),
  ) {}

  href(options: LinkOptions<QueryState<Fields>> = {}, context: NavigationContext = {}): string {
    return this.from(new URL(BASE), options, context);
  }

  /** Reuse a source URL's query at this path, as in a canonical redirect or edition switch. */
  from(
    source: URL,
    options: TransferOptions<QueryState<Fields>> = {},
    context: NavigationContext = {},
  ): string {
    const target = new URL(this.path, BASE);
    if (options.keep === undefined) target.search = source.search;
    else {
      for (const [key, value] of source.searchParams) {
        if (options.keep.includes(key)) target.searchParams.append(key, value);
      }
    }
    patchQuery(target.searchParams, this.project(context));
    if (options.query !== undefined) patchQuery(target.searchParams, options.query);
    target.hash = options.fragment ?? "";
    return localizePath(target.href, context.locale);
  }

  at(url: URL, context: NavigationContext = {}): RouteNavigation<QueryState<Fields>> {
    return new RouteNavigation(url, context, this.project(context));
  }

  form(
    fields: readonly (keyof Fields & string)[],
    fixed: QueryPatch<QueryState<Fields>> = {},
    context: NavigationContext = {},
  ): FormDestination {
    return this.at(new URL(this.path, BASE), context).form(fields, fixed);
  }

  read(source: URL | URLSearchParams): QueryState<Fields> {
    return readQuery(this.fields, source instanceof URL ? source.searchParams : source);
  }

  /** The declared fields of `source` in a stable order, so equal states make equal queries. */
  canonicalQuery(source: URL): URLSearchParams {
    const known = [...source.searchParams].filter(
      ([key, value]) => Object.hasOwn(this.fields, key) && value !== "",
    );
    const query = new URLSearchParams(known);
    query.sort();
    return query;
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

export function defineRoute(path: string): Route<EmptyFields>;
export function defineRoute<const Fields extends QueryFields>(
  path: string,
  fields: Fields,
  project?: Project<QueryState<NoInfer<Fields>>>,
): Route<Fields>;
export function defineRoute(
  path: string,
  fields: QueryFields = {},
  project?: Project<QueryState<QueryFields>>,
) {
  return new Route(path, fields, project);
}

type ParametersOf<Pattern extends string> = Pattern extends `${infer Segment}/${infer Rest}`
  ? ParametersOf<Segment> | ParametersOf<Rest>
  : Pattern extends `:${infer Name}`
    ? Name
    : never;

type PathParams<Pattern extends string> = Record<ParametersOf<Pattern>, string | number>;

type DynamicRoute<Pattern extends string, Fields extends QueryFields> = {
  (params: PathParams<Pattern>): Route<Fields>;
  read(source: URL | URLSearchParams): QueryState<Fields>;
};

type DynamicProject<Pattern extends string, Fields extends QueryFields> = (
  context: NavigationContext,
  params: PathParams<Pattern>,
) => QueryPatch<QueryState<Fields>>;

/** Bind decoded values to a route pattern with required, whole-segment parameters. */
export function defineDynamicRoute<const Pattern extends string>(
  pattern: Pattern,
): DynamicRoute<Pattern, EmptyFields>;
export function defineDynamicRoute<const Pattern extends string, const Fields extends QueryFields>(
  pattern: Pattern,
  fields: Fields,
  project?: DynamicProject<NoInfer<Pattern>, NoInfer<Fields>>,
): DynamicRoute<Pattern, Fields>;
export function defineDynamicRoute<Pattern extends string>(
  pattern: Pattern,
  fields: QueryFields = {},
  project?: DynamicProject<Pattern, QueryFields>,
) {
  function bind(params: PathParams<Pattern>) {
    const values: Partial<Record<string, string | number>> = params;
    const path = pattern.replaceAll(/\/:([^/]+)/g, (_segment, name: string) => {
      const value = values[name];
      if (value === undefined || value === "" || value === "." || value === "..")
        throw new Error(`Invalid value for path parameter "${name}".`);
      return `/${encodeURIComponent(String(value))}`;
    });
    return new Route(path, fields, project && ((context) => project(context, params)));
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
  link<Target extends QueryFields>(
    destination: Route<Target>,
    options: LinkOptions<QueryState<NoInfer<Target>>> = {},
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
  update(changes: QueryPatch<Query>, fragment?: string): string {
    const target = this.current(changes);
    if (fragment !== undefined) target.hash = fragment;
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
