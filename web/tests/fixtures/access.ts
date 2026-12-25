import type {
  AssignmentDetail,
  AuditEntryDetail,
  ChangesRequest,
  DecisionDetail,
  GrantDetail,
  PermissionDomainDetail,
  PermissionsSubjectResponse,
  RoleDetail,
  RuleDetail,
  ServerDetail,
} from "@/generated/types.gen";

type Problem = (request: Request, status: number, code: string) => Response;
type Change = ChangesRequest["changes"][number];
type State = {
  revision: number;
  assignments: AssignmentDetail[];
  grants: GrantDetail[];
  patterns: Map<number, string[]>;
  included: Map<number, number[]>;
};

/** What the fixture's `admin` session may do. */
export const ACCESS_PERMISSIONS = [
  "perm.subject.inspect",
  "perm.audit.view",
  "perm.grant.global",
  "role.definition.manage",
];

const HOME = "433618741528625152";
const BUILDERS = "433618741528625155";
const ids = {
  ana: "00000000-0000-4000-8000-000000000007",
  cy: "00000000-0000-4000-8000-0000000000c1",
  dee: "00000000-0000-4000-8000-0000000000d1",
  eli: "00000000-0000-4000-8000-0000000000e1",
};
const people: Record<string, string> = {
  [ids.ana]: "Ana",
  [ids.cy]: "Cy",
  [ids.dee]: "Dee",
  [ids.eli]: "Eli",
};

const domains: PermissionDomainDetail[] = [
  {
    domain: "build",
    nodes: (
      [
        ["build.submission.approve", "Approve pending build submissions.", []],
        ["build.submission.reject", "Reject pending build submissions.", []],
        ["build.submission.view_pending", "View builds that have not been reviewed yet.", []],
        ["build.submission.purge", "Delete builds for good.", ["destructive"]],
      ] as const
    ).map(([name, description, tags]) => ({
      name,
      description,
      scope: "global",
      default_allowed: false,
      tags: [...tags],
    })),
  },
  {
    domain: "vote",
    nodes: [
      {
        name: "vote.poll.cast",
        description: "Vote in polls.",
        scope: "guild",
        default_allowed: true,
        tags: [],
      },
      {
        name: "vote.log_delete.cast",
        description: "Vote in build log deletion votes.",
        scope: "guild",
        default_allowed: false,
        tags: [],
      },
    ],
  },
];
const nodes = domains.flatMap((domain) => domain.nodes);

const role = {
  description: null,
  guild_id: null,
  excludes: [],
  included_role_ids: [],
  builtin: true,
  protected: true,
  can_manage: false,
  can_assign: true,
} satisfies Partial<RoleDetail>;
const baseRoles: Omit<RoleDetail, "permissions">[] = [
  {
    ...role,
    id: 1,
    slug: "owner",
    name: "Owner",
    rank: 1000,
    includes: ["**"],
    can_assign: false,
  },
  {
    ...role,
    id: 2,
    slug: "global-admin",
    name: "Global administrator",
    rank: 800,
    includes: ["build.**", "vote.**"],
    excludes: ["@destructive"],
  },
  {
    ...role,
    id: 3,
    slug: "helper",
    name: "Helper",
    description: "Reviews new builds",
    rank: 300,
    includes: ["build.submission.approve", "build.submission.view_pending"],
    builtin: false,
    protected: false,
    can_manage: true,
  },
  {
    ...role,
    id: 4,
    slug: "trusted",
    name: "Trusted",
    rank: 200,
    includes: ["vote.log_delete.cast"],
  },
];

function matches(pattern: string, node: string): boolean {
  if (pattern.startsWith("@"))
    return nodes.some(
      (item) => item.name === node && item.tags.some((tag) => `@${tag}` === pattern),
    );
  if (pattern === "**") return true;
  return pattern.endsWith(".**") ? node.startsWith(pattern.slice(0, -2)) : pattern === node;
}

function listRoles(state: State): RoleDetail[] {
  return baseRoles.map((item) => {
    const includes = state.patterns.get(item.id) ?? item.includes;
    const included = state.included.get(item.id) ?? [];
    // One level is enough for the fixture's roles.
    const inherited = baseRoles.filter(({ id }) => included.includes(id));
    return {
      ...item,
      includes,
      included_role_ids: included,
      permissions: nodes
        .map(({ name }) => name)
        .filter(
          (name) =>
            [...includes, ...inherited.flatMap((other) => other.includes)].some((pattern) =>
              matches(pattern, name),
            ) && !item.excludes.some((pattern) => matches(pattern, name)),
        ),
    };
  });
}

const person = (account_id: string): PermissionsSubjectResponse => ({
  kind: "account",
  account_id,
  name: people[account_id] ?? null,
});
const builders: PermissionsSubjectResponse = {
  kind: "discord_role",
  guild_id: HOME,
  guild_name: "Redstone Squid",
  discord_role_id: BUILDERS,
  name: "Builders",
};
const terms = {
  scope_guild_id: null,
  scope_guild_name: null,
  expires_at: null,
  granted_at: "2026-12-02T12:00:00Z",
  granted_by: { account_id: ids.ana, name: "Ana" },
  reason: null,
};

const start = (): State => ({
  revision: 1,
  patterns: new Map(),
  included: new Map(),
  assignments: [
    { ...terms, id: 1, role_id: 1, subject: person(ids.ana) },
    { ...terms, id: 2, role_id: 2, subject: person(ids.dee) },
    {
      ...terms,
      id: 3,
      role_id: 3,
      subject: person(ids.cy),
      expires_at: "2127-03-03T23:59:59Z",
      reason: "Covering while Dee is away",
    },
    { ...terms, id: 4, role_id: 4, subject: builders, scope_guild_id: HOME },
  ],
  grants: [
    {
      ...terms,
      id: 5,
      subject: person(ids.cy),
      pattern: "build.submission.approve",
      effect: "allow",
    },
    {
      ...terms,
      id: 6,
      subject: person(ids.eli),
      pattern: "vote.poll.cast",
      effect: "deny",
      reason: "Repeated spam",
    },
  ],
});
const states = new Map<string, State>();

const history: AuditEntryDetail[] = [
  {
    id: 2,
    at: "2026-12-02T12:00:00Z",
    action: "role_assign",
    actor: { account_id: ids.ana, name: "Ana" },
    subject: person(ids.cy),
    pattern: null,
    role_id: 3,
    role_slug: "helper",
    other_role_slug: null,
    scope_guild_id: null,
    scope_guild_name: null,
    effect: null,
    expires_at: "2127-03-03T23:59:59Z",
    reason: "Covering while Dee is away",
  },
  {
    id: 1,
    at: "2026-12-01T12:00:00Z",
    action: "grant",
    actor: { account_id: ids.ana, name: "Ana" },
    subject: person(ids.eli),
    pattern: "vote.poll.cast",
    role_id: null,
    role_slug: null,
    other_role_slug: null,
    scope_guild_id: null,
    scope_guild_name: null,
    effect: "deny",
    expires_at: null,
    reason: "Repeated spam",
  },
];

const keyOf = (subject: object): string =>
  "discord_role_id" in subject
    ? String(subject.discord_role_id)
    : "account_id" in subject
      ? String(subject.account_id)
      : "";

/** Direct rules win, then roles; in the server, Cy and Dee also hold @Builders. */
function decide(state: State, subject: string, node: string, guild: string | null): DecisionDetail {
  const held =
    guild === HOME && (subject === ids.cy || subject === ids.dee) ? [subject, BUILDERS] : [subject];
  const rules: RuleDetail[] = held.flatMap((key) => {
    const discord_role_id = key === BUILDERS ? BUILDERS : null;
    const common = { scope_guild_id: null, discord_role_id, decisive: false, lost_on: null };
    return [
      ...state.grants
        .filter((item) => keyOf(item.subject) === key && matches(item.pattern, node))
        .map((item) => ({
          ...common,
          pattern: item.pattern,
          effect: item.effect,
          origin: "account_grant" as const,
          role_id: null,
        })),
      ...state.assignments
        .filter((item) => keyOf(item.subject) === key)
        .flatMap((item) =>
          listRoles(state).some(
            (found) => found.id === item.role_id && found.permissions.includes(node),
          )
            ? [
                {
                  ...common,
                  pattern: node,
                  effect: "allow" as const,
                  origin: "role" as const,
                  role_id: item.role_id,
                },
              ]
            : [],
        ),
    ];
  });
  const [first, ...rest] = rules;
  if (first === undefined) {
    const allowed = nodes.some((item) => item.name === node && item.default_allowed);
    return { node, allowed, reason: "default", trace: [] };
  }
  return {
    node,
    allowed: first.effect === "allow",
    reason: "rule",
    trace: [{ ...first, decisive: true }, ...rest],
  };
}

function apply(state: State, changes: Change[]): State {
  const next = structuredClone(state);
  const id = () => 100 + next.revision * 10 + next.assignments.length + next.grants.length;
  const named = (subject: { kind?: string; account_id?: string }) =>
    subject.account_id === undefined ? builders : person(subject.account_id);
  for (const change of changes) {
    if (change.kind === "assign" || change.kind === "unassign") {
      next.assignments = next.assignments.filter(
        (item) => item.role_id !== change.role_id || keyOf(item.subject) !== keyOf(change.subject),
      );
      if (change.kind === "assign")
        next.assignments.push({
          ...terms,
          id: id(),
          role_id: change.role_id,
          subject: named(change.subject),
          scope_guild_id: change.scope_guild_id ?? null,
          expires_at: change.expires_at ?? null,
          reason: change.reason ?? null,
        });
    } else if (change.kind === "grant" || change.kind === "revoke") {
      next.grants = next.grants.filter(
        (item) => item.pattern !== change.pattern || keyOf(item.subject) !== keyOf(change.subject),
      );
      if (change.kind === "grant")
        next.grants.push({
          ...terms,
          id: id(),
          pattern: change.pattern,
          effect: change.effect ?? "allow",
          subject: named(change.subject),
          scope_guild_id: change.scope_guild_id ?? null,
          expires_at: change.expires_at ?? null,
          reason: change.reason ?? null,
        });
    } else if (change.kind === "role_include") {
      const current = next.included.get(change.role_id) ?? [];
      next.included.set(change.role_id, [
        ...current.filter((id) => id !== change.other_role_id),
        ...(change.included ? [change.other_role_id] : []),
      ]);
    } else if (change.kind === "role_pattern") {
      const current = listRoles(next).find((item) => item.id === change.role_id)?.includes ?? [];
      next.patterns.set(change.role_id, [
        ...current.filter((pattern) => pattern !== change.pattern),
        ...(change.mode === "include" ? [change.pattern] : []),
      ]);
    }
  }
  next.revision += 1;
  return next;
}

function preview(state: State, changes: Change[]) {
  const next = apply(state, changes);
  const subjects = new Map<string, PermissionsSubjectResponse>();
  for (const change of changes) {
    if ("subject" in change) {
      const key = keyOf(change.subject);
      subjects.set(key, key === BUILDERS ? builders : person(key));
    } else
      for (const item of state.assignments)
        if (item.role_id === change.role_id) subjects.set(keyOf(item.subject), item.subject);
  }
  const effects = subjects
    .entries()
    .toArray()
    .flatMap(([key, subject]) =>
      (key === BUILDERS ? [HOME] : [null, HOME]).map((guild_id) => {
        const pairs = nodes.map(({ name }) => ({
          before: decide(state, key, name, guild_id),
          after: decide(next, key, name, guild_id),
        }));
        const same = (a: RuleDetail, b: RuleDetail) =>
          a.role_id === b.role_id && a.pattern === b.pattern && a.origin === b.origin;
        return {
          subject,
          guild_id,
          guild_name: null,
          gained: pairs
            .filter(({ before, after }) => after.allowed && !before.allowed)
            .map(({ after }) => after.node),
          lost: pairs
            .filter(({ before, after }) => before.allowed && !after.allowed)
            .map(({ after }) => after.node),
          kept: pairs
            .filter(
              ({ before, after }) =>
                before.allowed &&
                after.allowed &&
                before.trace.some(
                  (rule) =>
                    rule.effect === "allow" && !after.trace.some((left) => same(rule, left)),
                ),
            )
            .map(({ after }) => after),
        };
      }),
    );
  return {
    revision: state.revision,
    subjects: subjects.values().toArray(),
    effects: effects.filter(
      ({ gained, lost, kept }) => gained.length + lost.length + kept.length > 0,
    ),
    memberships_known: true,
  };
}

/** Permission routes, for one session's own copy of the rules. */
export async function routeAccess(
  request: Request,
  url: URL,
  viewer: string | undefined,
  problem: Problem,
): Promise<Response | null> {
  const query = url.searchParams;
  if (url.pathname === "/v1/suggest/accounts") {
    const wanted = query.get("q")?.toLowerCase() ?? "";
    return Response.json({
      source: "accounts",
      revision: null,
      replacement: null,
      items: Object.entries(people)
        .filter(([, name]) => viewer !== undefined && name.toLowerCase().includes(wanted))
        .map(([value, name]) => ({
          value,
          label: name,
          description: `@${name.toLowerCase()}`,
          kind: "account",
        })),
    });
  }
  if (!url.pathname.startsWith("/v1/permissions/")) return null;
  if (viewer === undefined) return problem(request, 403, "UNAUTHORIZED");
  const state = states.get(viewer) ?? start();
  const page = (items: unknown[]) =>
    Response.json({ items, total: items.length, prev: null, next: null });
  const key = query.get("account_id") ?? query.get("discord_role_id");
  const about = <T extends { subject: object | null }>(items: T[]) =>
    items.filter((item) => key === null || (item.subject && keyOf(item.subject) === key));
  switch (url.pathname.slice("/v1/permissions/".length)) {
    case "nodes": {
      return Response.json(domains);
    }
    case "roles": {
      return page(listRoles(state));
    }
    case "servers": {
      return Response.json([
        {
          guild_id: HOME,
          name: "Redstone Squid",
          home: true,
          roles: [{ id: BUILDERS, name: "Builders" }],
        },
      ] satisfies ServerDetail[]);
    }
    case "assignments": {
      return page(about(state.assignments));
    }
    case "grants": {
      return page(about(state.grants));
    }
    case "audit": {
      const role_id = query.get("role_id");
      return page(
        about(history).filter((entry) => role_id === null || String(entry.role_id) === role_id),
      );
    }
    case "subject": {
      if (key === BUILDERS) return Response.json(builders);
      return key !== null && key in people
        ? Response.json(person(key))
        : problem(request, 404, "ACCOUNT_NOT_FOUND");
    }
    case "explain": {
      const guild = key === BUILDERS ? HOME : query.get("guild_id");
      return Response.json(nodes.map(({ name }) => decide(state, key ?? "", name, guild)));
    }
    case "holders": {
      const node = query.get("node") ?? "";
      const subjects = new Map(
        [...state.assignments, ...state.grants].map((item) => [keyOf(item.subject), item.subject]),
      );
      return Response.json(
        subjects
          .entries()
          .toArray()
          .flatMap(([id, subject]) => {
            const guild_id = id === BUILDERS ? HOME : null;
            const decision = decide(state, id, node, guild_id);
            return decision.trace.length === 0
              ? []
              : [{ subject, guild_id, guild_name: null, decision }];
          }),
      );
    }
    case "changes/preview": {
      const { changes } = (await request.json()) as ChangesRequest;
      return Response.json(preview(state, changes));
    }
    case "changes": {
      const { changes, revision } = (await request.json()) as ChangesRequest;
      if (revision !== state.revision) return problem(request, 409, "DOMAIN_ERROR");
      states.set(viewer, apply(state, changes));
      return new Response(null, { status: 204 });
    }
    default: {
      return null;
    }
  }
}
