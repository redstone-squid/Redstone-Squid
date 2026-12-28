import { AccessDirectory } from "@/features/access/directory";
import type {
  AssignmentDetail,
  AuditEntryDetail,
  ChangePreviewDetail,
  DecisionDetail,
  GrantDetail,
  RoleDetail,
} from "@/generated/types.gen";

import * as m from "@/locales/messages-workbench.gen";

/** Ana's weekend role expired, but she can still review through the server's Builders role. */
export function accessScenario() {
  const view = "build.submission.view_pending";
  const approve = "build.submission.approve";
  const purge = "build.submission.purge";
  const server = m.storyAccessServer();
  const guild = "125";
  const ana = { account_id: "00000000-0000-4000-8000-000000000001", name: "Ana" };
  const cy = { account_id: "00000000-0000-4000-8000-000000000002", name: "Cy" };
  const builders = {
    guild_id: guild,
    guild_name: server,
    discord_role_id: "127",
    name: m.storyBuilders(),
  };
  const helper: RoleDetail = {
    id: 501,
    slug: "helpers",
    name: m.storyAccessHelpers(),
    description: null,
    rank: 10,
    guild_id: null,
    builtin: false,
    protected: false,
    can_manage: false,
    can_assign: false,
    includes: [view],
    excludes: [],
    included_role_ids: [],
    permissions: [view],
  };
  const reviewer: RoleDetail = {
    ...helper,
    id: 502,
    slug: "reviewers",
    name: m.storyAccessReviewers(),
    rank: 20,
    includes: [approve],
    excludes: [purge],
    included_role_ids: [helper.id],
    permissions: [view, approve],
  };
  const directory = new AccessDirectory(
    [reviewer, helper],
    [
      {
        guild_id: guild,
        home: true,
        name: server,
        roles: [{ id: builders.discord_role_id, name: builders.name }],
      },
    ],
    [
      {
        name: view,
        scope: "global",
        description: m.storyAccessView(),
        default_allowed: false,
        tags: [],
      },
      {
        name: approve,
        scope: "global",
        description: m.storyAccessApprove(),
        default_allowed: false,
        tags: [],
      },
      {
        name: purge,
        scope: "global",
        description: m.storyAccessPurge(),
        default_allowed: false,
        tags: ["destructive"],
      },
    ],
  );
  const now = Date.parse("2026-03-08T12:00:00Z");
  const terms = {
    granted_at: "2026-03-01T10:00:00Z",
    granted_by: cy,
    expires_at: null,
    scope_guild_id: null,
    scope_guild_name: null,
    reason: null,
  };
  const assignments: AssignmentDetail[] = [
    { ...terms, id: 1, subject: ana, role_id: helper.id },
    {
      ...terms,
      id: 2,
      subject: ana,
      role_id: reviewer.id,
      expires_at: "2026-03-07T10:00:00Z",
      reason: m.storyAccessReason(),
    },
    {
      ...terms,
      id: 3,
      subject: builders,
      role_id: reviewer.id,
      scope_guild_id: guild,
      scope_guild_name: server,
    },
  ];
  const grants: GrantDetail[] = [
    { ...terms, id: 4, subject: ana, effect: "deny", pattern: purge },
    {
      ...terms,
      id: 5,
      subject: cy,
      effect: "allow",
      pattern: view,
      granted_by: null,
      scope_guild_id: guild,
      scope_guild_name: server,
      expires_at: "2026-04-01T00:00:00Z",
    },
  ];
  const rule = {
    decisive: true,
    lost_on: null,
    scope_guild_id: null,
    discord_role_id: null,
    role_id: null,
  };
  const inherited: DecisionDetail = {
    node: approve,
    allowed: true,
    reason: "rule",
    trace: [
      {
        ...rule,
        pattern: approve,
        origin: "role",
        effect: "allow",
        role_id: reviewer.id,
        discord_role_id: builders.discord_role_id,
        scope_guild_id: guild,
      },
    ],
  };

  const decisions = (where: string): DecisionDetail[] => [
    {
      node: view,
      allowed: true,
      reason: "rule",
      trace: [{ ...rule, pattern: view, origin: "role", effect: "allow", role_id: helper.id }],
    },
    where === guild ? inherited : { node: approve, allowed: false, reason: "default", trace: [] },
    {
      node: purge,
      allowed: false,
      reason: "rule",
      trace: [{ ...rule, pattern: purge, origin: "account_grant", effect: "deny" }],
    },
  ];

  const history: AuditEntryDetail[] = [
    {
      ...terms,
      id: 2,
      at: "2026-03-03T08:30:00Z",
      action: "grant",
      actor: cy,
      subject: ana,
      pattern: purge,
      effect: "deny",
      role_id: null,
      role_slug: null,
      other_role_slug: null,
    },
    {
      ...terms,
      id: 1,
      at: terms.granted_at,
      action: "role_assign",
      actor: cy,
      subject: ana,
      pattern: null,
      effect: null,
      role_id: reviewer.id,
      role_slug: reviewer.slug,
      other_role_slug: null,
      expires_at: "2026-03-07T10:00:00Z",
      reason: m.storyAccessReason(),
    },
  ];
  const preview: ChangePreviewDetail = {
    revision: 3,
    subjects: [ana],
    memberships_known: true,
    effects: [
      { subject: ana, guild_id: null, guild_name: null, gained: [], lost: [approve], kept: [] },
      {
        subject: ana,
        guild_id: guild,
        guild_name: server,
        gained: [],
        lost: [],
        kept: [inherited],
      },
    ],
  };
  return {
    ana,
    guild,
    server,
    builders,
    reviewer,
    assignments,
    grants,
    now,
    directory,
    approve,
    decisions,
    inherited,
    history,
    preview,
  };
}
