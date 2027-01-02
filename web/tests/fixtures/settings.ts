import { omit } from "es-toolkit";
import type {
  AccountDetail,
  BrowserSession,
  CliDeviceResponse,
  InstallationResponse,
  NotificationSubscriptionCreate,
  NotificationSubscriptionDetail,
  PlayerGrantResponse,
  ProfileUpdateRequest,
  ServerProfileSchema,
} from "@/generated/types.gen";

/**
 * The account settings endpoints for the fixture API: the account and its profile, linked
 * identities, browser sessions, CLI devices, Minecraft grants, Paper servers, follows, merges
 * and deletion. Each browser session gets its own account, so tests stay apart.
 */

type Problem = (request: Request, status: number, code: string) => Response;
type Account = AccountDetail & {
  sessions: BrowserSession[];
  devices: CliDeviceResponse[];
  grants: PlayerGrantResponse[];
  servers: InstallationResponse[];
  follows: NotificationSubscriptionDetail[];
  /** Unfollowed subscriptions, which a later follow of the same thing restores by ID. */
  unfollowed: NotificationSubscriptionDetail[];
};

const ACCOUNT_ID = "00000000-0000-4000-8000-000000000007";
const OTHER_ACCOUNT_ID = "00000000-0000-4000-8000-000000000011";
const JAVA_UUID = "069a79f4-44e9-4726-a5be-fca90e38aaf5";
const day = (days: number) => new Date(Date.UTC(2026, 10, 30) - days * 86_400_000).toISOString();
const accounts = new Map<string, Account>();

function accountFor(session: string): Account {
  let account = accounts.get(session);
  if (account === undefined) {
    account = seed();
    accounts.set(session, account);
  }
  return account;
}

/** The subscription ID with which `session` follows a record, for its page. */
export function recordFollow(session: string, recordId: number): number | undefined {
  return accounts.get(session)?.follows.find((follow) => follow.record_id === recordId)?.id;
}

/** The subscription ID with which `session` follows a creator, for the creator page. */
export function creatorFollow(session: string, creatorId: string): number | undefined {
  return accounts.get(session)?.follows.find((follow) => follow.creator_id === creatorId)?.id;
}

function seed(): Account {
  return {
    id: ACCOUNT_ID,
    revision: 1,
    created_at: day(400),
    discord_build_indexing_enabled: false,
    identities: [
      {
        id: 1,
        provider: "discord",
        subject: "400000000000000001",
        display_name: "spacebuilder",
        verified_at: day(400),
        is_public: true,
        can_unlink: false,
      },
      {
        id: 2,
        provider: "java",
        subject: JAVA_UUID,
        display_name: "SpaceBuilder",
        verified_at: day(120),
        is_public: true,
        can_unlink: true,
      },
    ],
    profile: {
      display_name: "Space Builder",
      bio: "Tiny, fast piston doors. Mostly Java 1.21.",
      pronouns: "she/her",
      links: [{ label: "YouTube", url: "https://youtube.com/@spacebuilder" }],
      hidden: false,
      avatar: null,
      handles: [],
    },
    sessions: [
      {
        id: "00000000-0000-4000-8000-0000000000a1",
        current: true,
        signed_in_at: new Date().toISOString(),
        last_seen_at: new Date().toISOString(),
        expires_at: day(-30),
        browser: "Firefox",
        platform: "Linux",
      },
      {
        id: "00000000-0000-4000-8000-0000000000a2",
        current: false,
        signed_in_at: day(12),
        last_seen_at: day(2),
        expires_at: day(-18),
        browser: "Safari",
        platform: "iOS",
      },
    ],
    devices: [
      {
        id: "00000000-0000-4000-8000-0000000000b1",
        client_instance_id: "00000000-0000-4000-8000-0000000000b9",
        label: "Workshop laptop",
        public_key_fingerprint: "SHA256:q8pD4u0F1n3v2yE6s7Kx0b9QW1mZr5cT8hLaN2jYV4o",
        created_at: day(60),
        last_used_at: day(1),
        revoked_at: null,
      },
    ],
    grants: [
      {
        id: "00000000-0000-4000-8000-0000000000c1",
        origin: "paper",
        server_label: "Redstone Squid SMP",
        expires_at: day(-25),
      },
    ],
    servers: [
      {
        id: "00000000-0000-4000-8000-0000000000d1",
        label: "Creative test server",
        credential_version: 2,
        profile: {
          enabled: true,
          display_name: "Squid Creative",
          address: "creative.example.net",
          description: "A flat creative world for testing doors.",
          website_url: null,
          sponsor_opt_in: false,
        },
        created_at: day(90),
        rotated_at: day(30),
        revoked_at: null,
      },
    ],
    unfollowed: [],
    follows: [
      {
        id: 41,
        kind: "creator",
        creator_id: "00000000-0000-4000-8000-000000000010",
        record_id: null,
        record_scope: null,
        filter: null,
        subject_label: "Copper Fan",
        subject_href: "/creators/00000000-0000-4000-8000-000000000010",
        filter_summary: null,
      },
      {
        id: 43,
        kind: "build_search",
        creator_id: null,
        record_id: null,
        record_scope: null,
        search_query: "width>=5",
        filter: null,
        subject_label: null,
        subject_href: null,
        filter_summary: "width>=5",
      },
      {
        id: 42,
        kind: "record_filter",
        creator_id: null,
        record_id: null,
        record_scope: null,
        filter: { build_kinds: ["door"], door_sizes: ["3x3"] },
        subject_label: null,
        subject_href: "/records?kind=door&opening=3x3",
        filter_summary: "Doors · 3×3",
      },
    ],
  };
}

function json(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return Response.json(body, { status, headers: { "Cache-Control": "no-store", ...headers } });
}

const etag = (account: Account) => `"account-${account.revision}"`;
const page = <T>(items: T[]) => ({ items, total: items.length, next: null, prev: null });
const empty = () => new Response(null, { status: 204 });

export async function routeSettings(
  request: Request,
  url: URL,
  session: string | null,
  problem: Problem,
): Promise<Response | undefined> {
  const path = url.pathname;
  const method = request.method;
  const owned =
    path === "/v1/accounts/me" ||
    /^\/v1\/accounts\/me\/(?:profile|identities|minecraft-link|merge|export|discord-build-indexing)/.test(
      path,
    ) ||
    path.startsWith("/v1/accounts/me/notifications/subscriptions") ||
    path === `/v1/accounts/${ACCOUNT_ID}/minecraft/refresh` ||
    path.startsWith("/v1/auth/sessions") ||
    path === "/v1/auth/discord/link" ||
    path.startsWith("/v1/cli/auth/devices") ||
    path.startsWith("/v1/minecraft/auth/grants") ||
    path.startsWith("/v1/minecraft/auth/paper/installations");
  if (!owned) return undefined;
  if (session === null) return problem(request, 401, "AUTHENTICATION_REQUIRED");
  if (method !== "GET" && request.headers.get("CSRF-Token") !== "fixture-csrf")
    return problem(request, 403, "FORBIDDEN");
  if (
    (session === "member:no-integrations" && path.startsWith("/v1/cli/auth/")) ||
    (["member:no-integrations", "member:no-minecraft"].includes(session) &&
      path.startsWith("/v1/minecraft/auth/"))
  ) {
    return problem(request, 503, "SERVICE_UNAVAILABLE");
  }
  const account = accountFor(session);
  const changed = () => {
    account.revision += 1;
  };
  const tail = (prefix: string) => decodeURIComponent(path.slice(prefix.length));

  if (path === "/v1/accounts/me" && method === "GET") {
    const detail = omit(account, [
      "sessions",
      "devices",
      "grants",
      "servers",
      "follows",
      "unfollowed",
    ]);
    return json(detail, 200, { ETag: etag(account) });
  }
  if (path === "/v1/accounts/me" && method === "DELETE") {
    accounts.delete(session);
    return empty();
  }
  if (path === "/v1/accounts/me/export") return json({ schema_version: 1, account: account.id });
  if (path === "/v1/accounts/me/discord-build-indexing" && method === "PUT") {
    const body = (await request.json()) as { enabled: boolean };
    account.discord_build_indexing_enabled = body.enabled;
    return json({ discord_build_indexing_enabled: body.enabled });
  }
  if (path === "/v1/accounts/me/profile" && method === "PATCH") {
    const match = request.headers.get("If-Match");
    if (match !== null && match !== etag(account))
      return problem(request, 412, "REVISION_CONFLICT");
    const body = (await request.json()) as ProfileUpdateRequest;
    const { avatar_identity_id: avatar, hidden, ...text } = body;
    for (const [key, value] of Object.entries(text))
      Object.assign(account.profile, { [key]: value });
    if (hidden != null) account.profile.hidden = hidden;
    if (avatar !== undefined) {
      const identity = account.identities.find((entry) => entry.id === avatar);
      account.profile.avatar =
        identity === undefined
          ? null
          : { identity_id: identity.id, provider: identity.provider, url: null };
    }
    changed();
    return json(account.profile, 200, { ETag: etag(account) });
  }
  const identity = /^\/v1\/accounts\/me\/identities\/(\d+)(\/visibility)?$/.exec(path);
  if (identity !== null) {
    const id = Number(identity[1]);
    const found = account.identities.find((entry) => entry.id === id);
    if (found === undefined) return problem(request, 404, "ACCOUNT_IDENTITY_NOT_FOUND");
    if (identity[2] !== undefined) {
      found.is_public = ((await request.json()) as { public: boolean }).public;
    } else {
      if (!found.can_unlink) return problem(request, 409, "LAST_IDENTITY");
      account.identities = account.identities.filter((entry) => entry !== found);
    }
    changed();
    return empty();
  }
  if (path === "/v1/accounts/me/minecraft-link/preview") {
    const { code } = (await request.json()) as { code: string };
    if (code !== "LINK1234") return problem(request, 422, "INVALID_VERIFICATION_CODE");
    return json({
      minecraft_uuid: "853c80ef-3c37-49fd-aa49-938b674adae6",
      ign: "PistonPal",
      reservation_token: "fixture-reservation",
      expires_at: new Date(Date.now() + 180_000).toISOString(),
    });
  }
  if (path === "/v1/accounts/me/minecraft-link") {
    account.identities.push({
      id: 3,
      provider: "java",
      subject: "853c80ef-3c37-49fd-aa49-938b674adae6",
      display_name: "PistonPal",
      verified_at: new Date().toISOString(),
      is_public: true,
      can_unlink: true,
    });
    changed();
    return json({
      minecraft_uuid: "853c80ef",
      ign: "PistonPal",
      previous_ign: null,
      renamed: false,
    });
  }
  if (path === `/v1/accounts/${ACCOUNT_ID}/minecraft/refresh`)
    return json({
      minecraft_uuid: JAVA_UUID,
      ign: "SpaceBuilder",
      previous_ign: null,
      renamed: false,
    });
  if (path === "/v1/accounts/me/merge-code")
    return json({
      code: "MRG-7K2Q-9XPA",
      expires_at: new Date(Date.now() + 600_000).toISOString(),
    });
  if (
    path === "/v1/accounts/me/merge/preview" ||
    path.startsWith("/v1/accounts/me/merge-offers/")
  ) {
    if (method === "POST" && path.startsWith("/v1/accounts/me/merge-offers/")) return empty();
    return json({
      absorbed_account_id: OTHER_ACCOUNT_ID,
      alias_names: ["SpaceBuilderAlt"],
      identity_count: 1,
      build_count: 3,
    });
  }
  if (path === "/v1/accounts/me/merge") return json({ absorbed_account_id: OTHER_ACCOUNT_ID });
  const follows = "/v1/accounts/me/notifications/subscriptions";
  if (path === follows && method === "GET") return json(page(account.follows));
  if (path === follows && method === "POST") {
    const body = (await request.json()) as NotificationSubscriptionCreate;
    const same = (follow: NotificationSubscriptionDetail) =>
      follow.kind === body.kind &&
      (follow.search_query ?? null) === (body.search_query ?? null) &&
      follow.creator_id === (body.creator_id ?? null) &&
      follow.record_id === (body.record_id ?? null) &&
      JSON.stringify(follow.filter) === JSON.stringify(body.filter ?? null);
    const existing = account.follows.find(same);
    if (existing !== undefined) return json(existing);
    const follow = account.unfollowed.find(same) ?? {
      id:
        Math.max(
          0,
          ...account.follows.map((entry) => entry.id),
          ...account.unfollowed.map((entry) => entry.id),
        ) + 1,
      kind: body.kind,
      creator_id: body.creator_id ?? null,
      record_id: body.record_id ?? null,
      record_scope: body.record_scope ?? null,
      search_query: body.search_query ?? null,
      filter: body.filter ?? null,
      subject_label: null,
      subject_href: null,
      filter_summary: null,
    };
    account.unfollowed = account.unfollowed.filter((entry) => entry !== follow);
    account.follows.push(follow);
    return json(follow, 201);
  }
  if (path.startsWith(`${follows}/`)) {
    const id = Number(tail(`${follows}/`));
    const follow = account.follows.find((entry) => entry.id === id);
    if (follow === undefined) return problem(request, 404, "NOT_FOUND");
    account.follows = account.follows.filter((entry) => entry !== follow);
    account.unfollowed.push(follow);
    return empty();
  }
  if (path === "/v1/auth/discord/link")
    return json({ authorization_url: "https://discord.example/oauth2/authorize?state=fixture" });

  if (path === "/v1/auth/sessions") return json(page(account.sessions));
  if (path === "/v1/auth/sessions/others") {
    account.sessions = account.sessions.filter((entry) => entry.current);
    return empty();
  }
  if (path.startsWith("/v1/auth/sessions/")) {
    const id = tail("/v1/auth/sessions/");
    account.sessions = account.sessions.filter((entry) => entry.id !== id);
    return empty();
  }
  if (path === "/v1/cli/auth/devices") return json(page(account.devices));
  if (path.startsWith("/v1/cli/auth/devices/")) {
    const device = account.devices.find((entry) => entry.id === tail("/v1/cli/auth/devices/"));
    if (device === undefined) return problem(request, 404, "NOT_FOUND");
    device.revoked_at = new Date().toISOString();
    return empty();
  }
  if (path === "/v1/minecraft/auth/grants") return json(page(account.grants));
  if (path.startsWith("/v1/minecraft/auth/grants/")) {
    const id = tail("/v1/minecraft/auth/grants/");
    account.grants = account.grants.filter((entry) => entry.id !== id);
    return empty();
  }
  const servers = "/v1/minecraft/auth/paper/installations";
  if (path === servers && method === "GET") return json(page(account.servers));
  if (path === servers && method === "POST") {
    const { label } = (await request.json()) as { label: string };
    const installation: InstallationResponse = {
      id: `00000000-0000-4000-8000-0000000000d${account.servers.length + 1}`,
      label,
      credential_version: 1,
      profile: { enabled: false, sponsor_opt_in: false },
      created_at: new Date().toISOString(),
      rotated_at: null,
      revoked_at: null,
    };
    account.servers.push(installation);
    return json({ installation, secret: "sq_paper_fixture_secret_0123456789" }, 201);
  }
  const server = new RegExp(`^${servers}/([^/]+)(/rotate|/profile)?$`).exec(path);
  if (server !== null) {
    const found = account.servers.find((entry) => entry.id === server[1]);
    if (found === undefined) return problem(request, 404, "NOT_FOUND");
    if (server[2] === "/rotate") {
      found.credential_version += 1;
      found.rotated_at = new Date().toISOString();
      return json({ installation: found, secret: "sq_paper_fixture_rotated_9876543210" });
    }
    if (server[2] === "/profile") {
      found.profile = (await request.json()) as ServerProfileSchema;
      return json(found.profile);
    }
    found.revoked_at = new Date().toISOString();
    return empty();
  }
  return undefined;
}
