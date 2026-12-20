"""Declare permission nodes and built-in roles.

The catalogue lists every separately grantable capability. Stored permission
patterns select nodes from this catalogue when a subject's authority is checked.

Node names conventionally follow `<domain>.<resource>.<verb>`, allowing patterns
such as `build.*.view` to select related capabilities. The builder rejects
duplicate or structurally invalid declarations when this module is imported.
"""

from collections import OrderedDict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import override

from squid.core.i18n import tr
from squid.core.permissions.domain.matching import MAX_SEGMENTS, Pattern
from squid.core.permissions.domain.models import (
    CatalogueError,
    Default,
    NodeScope,
    PermissionNode,
    Tag,
    UnknownPermissionNodeError,
)
from squid_i18n import Text

MIN_SEGMENTS = 2
"""`<domain>.<verb>` is the shallowest a node may be. A single bare segment would
collide with a namespace and make `foo.**` ambiguous."""


class Catalogue(Mapping[str, PermissionNode]):
    """Permission nodes indexed by name. Use `CatalogueBuilder` to validate declarations."""

    def __init__(self, nodes: Iterable[PermissionNode]):
        self._nodes = {node.name: node for node in nodes}
        self._expansions: OrderedDict[Pattern, frozenset[PermissionNode]] = OrderedDict()

    @override
    def __getitem__(self, name: str) -> PermissionNode:
        try:
            return self._nodes[name]
        except KeyError:
            raise UnknownPermissionNodeError.for_name(name) from None

    @override
    def __contains__(self, name: object) -> bool:
        return name in self._nodes

    @override
    def __iter__(self) -> Iterator[str]:
        """Iterate names in stable order."""
        return iter(sorted(self._nodes))

    @override
    def __len__(self) -> int:
        return len(self._nodes)

    @property
    def names(self) -> tuple[str, ...]:
        """Every node name, sorted."""
        return tuple(sorted(self._nodes))

    def expand(self, pattern: Pattern | str) -> frozenset[PermissionNode]:
        """Every node `pattern` currently selects.

        Expansion is a read-time convenience for rendering and validation. It is
        never stored: a grant keeps the pattern, so nodes added later fall under
        it automatically.
        """
        parsed = Pattern.parse(pattern) if isinstance(pattern, str) else pattern
        if parsed in self._expansions:
            self._expansions.move_to_end(parsed)
            return self._expansions[parsed]
        result = frozenset(node for node in self.values() if parsed.matches(node))
        self._expansions[parsed] = result
        if len(self._expansions) > 1024:
            self._expansions.popitem(last=False)
        return result

    def scopes_reached(self, pattern: Pattern | str) -> frozenset[NodeScope]:
        """The distinct scopes of the nodes `pattern` selects.

        Delegation validation uses this: a guild administrator may only issue a
        pattern that reaches `NodeScope.GUILD` nodes and nothing else.
        """
        parsed = Pattern.parse(pattern) if isinstance(pattern, str) else pattern
        return frozenset(node.scope for node in self.values() if parsed.matches(node))


class CatalogueBuilder:
    """Accumulates node declarations and validates them as a whole."""

    def __init__(self) -> None:
        self._nodes: dict[str, PermissionNode] = {}

    def node(
        self,
        name: str,
        scope: NodeScope,
        description: Text,
        *,
        default: Default = Default.DENY,
        tags: Sequence[Tag] = (),
    ) -> PermissionNode:
        """Declare a node and return it, so the constant and the registration agree."""
        if name in self._nodes:
            msg = f"Duplicate permission node: {name!r}."
            raise CatalogueError(msg)
        parsed = Pattern.parse(name)
        if parsed.is_tag or any(segment in ("*", "**") for segment in parsed.segments):
            msg = f"Permission node {name!r} must be a concrete name, not a pattern."
            raise CatalogueError(msg)
        if not MIN_SEGMENTS <= len(parsed.segments) <= MAX_SEGMENTS:
            msg = f"Permission node {name!r} must have between {MIN_SEGMENTS} and {MAX_SEGMENTS} segments."
            raise CatalogueError(msg)
        created = PermissionNode(
            name=name,
            scope=scope,
            description=description,
            default=default,
            tags=frozenset(tags),
        )
        self._nodes[name] = created
        return created

    def build(self) -> Catalogue:
        """Build the catalogue, rejecting names that are also another node's namespace."""
        # A node that is also an interior namespace would make `foo.bar.**`
        # ambiguous: it could mean "the subtree" or "the subtree and its root".
        for name in self._nodes:
            prefix = f"{name}."
            shadowed = sorted(other for other in self._nodes if other.startswith(prefix))
            if shadowed:
                msg = f"Permission node {name!r} is also a namespace for {shadowed}."
                raise CatalogueError(msg)
        return Catalogue(self._nodes.values())


_b = CatalogueBuilder()

# --------------------------------------------------------------------------- #
# Global nodes.
#
# These reach the shared cross-guild build database or bot-wide state, so they
# are never delegable by a guild administrator and a guild-scoped rule can never
# satisfy them.
# --------------------------------------------------------------------------- #

BUILD_SUBMISSION_READ = _b.node(
    "build.submission.read",
    NodeScope.GLOBAL,
    tr(t"permissions-view-published-builds = View published builds."),
    default=Default.ALLOW,
    tags=(Tag.READONLY,),
)
BUILD_SUBMISSION_CREATE = _b.node(
    "build.submission.create",
    NodeScope.GLOBAL,
    tr(t"permissions-submit-build-review = Submit a build for review."),
    default=Default.ALLOW,
)
BUILD_SUBMISSION_EDIT = _b.node(
    "build.submission.edit",
    NodeScope.GLOBAL,
    tr(t"permissions-edit-unsubmitted-builds = Edit builds you did not submit."),
)
BUILD_SUBMISSION_RECLASSIFY = _b.node(
    "build.submission.reclassify",
    NodeScope.GLOBAL,
    tr(t"permissions-reclassify-build = Change a saved build's kind."),
    tags=(Tag.MODERATION,),
)
BUILD_SUBMISSION_APPROVE = _b.node(
    "build.submission.approve",
    NodeScope.GLOBAL,
    tr(t"permissions-approve-pending-build = Approve pending build submissions."),
    tags=(Tag.MODERATION,),
)
BUILD_SUBMISSION_REJECT = _b.node(
    "build.submission.reject",
    NodeScope.GLOBAL,
    tr(t"permissions-reject-pending-build = Reject pending build submissions."),
    tags=(Tag.MODERATION,),
)
BUILD_SUBMISSION_VIEW_PENDING = _b.node(
    "build.submission.view_pending",
    NodeScope.GLOBAL,
    tr(t"permissions-view-unreviewed-builds = View builds that have not been reviewed yet."),
    tags=(Tag.MODERATION, Tag.READONLY),
)
BUILD_SUBMISSION_DISCUSS = _b.node(
    "build.submission.discuss",
    NodeScope.GLOBAL,
    tr(t"permissions-discuss-submissions = Read staff notes on submissions and write to their authors as staff."),
    tags=(Tag.MODERATION,),
)
BUILD_SUBMISSION_RECALC = _b.node(
    "build.submission.recalc",
    NodeScope.GLOBAL,
    tr(t"permissions-recompute-build-derived = Recompute a build's derived attributes."),
)
BUILD_SCHEMATIC_DOWNLOAD_PRIVATE = _b.node(
    "build.schematic.download_private",
    NodeScope.GLOBAL,
    tr(t"permissions-download-convert-schematics = Download or convert non-public schematics you did not upload."),
)
BUILD_SCHEMATIC_VIEW_PRIVATE = _b.node(
    "build.schematic.view_private",
    NodeScope.GLOBAL,
    tr(
        t"permissions-inspect-nonpublic-schematics = Inspect and render "
        t"schematics that are not publicly downloadable, without receiving the file."
    ),
    tags=(Tag.READONLY,),
)
BUILD_SCHEMATIC_MEASURE_TIMING = _b.node(
    "build.schematic.measure_timing",
    NodeScope.GLOBAL,
    tr(t"permissions-measure-schematic-timing = Measure a schematic's timing."),
    tags=(Tag.DIAGNOSTIC,),
)

RECORD_ENTRY_INSPECT = _b.node(
    "record.entry.inspect",
    NodeScope.GLOBAL,
    tr(t"permissions-inspect-record-gaps = Inspect record gaps, lookups and title issues."),
    tags=(Tag.MODERATION, Tag.READONLY),
)
RECORD_ENTRY_REBUILD = _b.node(
    "record.entry.rebuild",
    NodeScope.GLOBAL,
    tr(t"permissions-rebuild-record-table = Rebuild the record table from scratch."),
    tags=(Tag.DESTRUCTIVE,),
)

REPORT_SUBMIT = _b.node(
    "catalogue.report.submit",
    NodeScope.GLOBAL,
    tr(t"permissions-report-submit = Report a published build."),
    default=Default.ALLOW,
)
REPORT_LIST = _b.node(
    "catalogue.report.list",
    NodeScope.GLOBAL,
    tr(t"permissions-report-list = Read reports against builds."),
    tags=(Tag.READONLY, Tag.MODERATION),
)
REPORT_RESOLVE = _b.node(
    "catalogue.report.resolve",
    NodeScope.GLOBAL,
    tr(t"permissions-report-resolve = Resolve reports against builds."),
    tags=(Tag.MODERATION,),
)

TAG_PROPOSAL_LIST = _b.node(
    "tag.proposal.list",
    NodeScope.GLOBAL,
    tr(t"permissions-list-pending-tag = List pending tag proposals."),
    tags=(Tag.MODERATION, Tag.READONLY),
)
TAG_PROPOSAL_APPROVE = _b.node(
    "tag.proposal.approve",
    NodeScope.GLOBAL,
    tr(t"permissions-approve-tag-proposal = Approve a tag proposal."),
    tags=(Tag.MODERATION,),
)
TAG_PROPOSAL_REJECT = _b.node(
    "tag.proposal.reject",
    NodeScope.GLOBAL,
    tr(t"permissions-reject-tag-proposal = Reject a tag proposal."),
    tags=(Tag.MODERATION,),
)
TAG_PROPOSAL_ARCHIVE = _b.node(
    "tag.proposal.archive",
    NodeScope.GLOBAL,
    tr(t"permissions-archive-tag = Archive a tag."),
    tags=(Tag.MODERATION,),
)

RESTRICTION_ALIAS_CREATE = _b.node(
    "restriction.alias.create",
    NodeScope.GLOBAL,
    tr(t"permissions-add-alias-restriction = Add an alias for a restriction."),
    tags=(Tag.MODERATION,),
)

VERSION_ENTRY_CREATE = _b.node(
    "version.entry.create",
    NodeScope.GLOBAL,
    tr(t"permissions-register-minecraft-version = Register a new Minecraft version."),
)
VERSION_ENTRY_EDIT = _b.node(
    "version.entry.edit",
    NodeScope.GLOBAL,
    tr(t"permissions-correct-minecraft-version = Correct a registered Minecraft version."),
)
# Not @destructive: only an entry nothing refers to can be deleted, and it can be added again.
VERSION_ENTRY_DELETE = _b.node(
    "version.entry.delete",
    NodeScope.GLOBAL,
    tr(t"permissions-delete-minecraft-version = Delete an unused Minecraft version."),
)

ACCOUNT_CLAIM_LIST = _b.node(
    "account.claim.list",
    NodeScope.GLOBAL,
    tr(t"permissions-list-pending-creator = List pending creator alias claims."),
    tags=(Tag.MODERATION, Tag.READONLY),
)
ACCOUNT_CLAIM_APPROVE = _b.node(
    "account.claim.approve",
    NodeScope.GLOBAL,
    tr(t"permissions-approve-creator-alias = Approve a creator alias claim."),
    tags=(Tag.MODERATION,),
)
ACCOUNT_CLAIM_REJECT = _b.node(
    "account.claim.reject",
    NodeScope.GLOBAL,
    tr(t"permissions-reject-creator-alias = Reject a creator alias claim."),
    tags=(Tag.MODERATION,),
)
ACCOUNT_VERIFY_RELAY = _b.node(
    "account.verify.relay",
    NodeScope.GLOBAL,
    tr(t"permissions-relay-account-verification = Relay account verification on another user's behalf."),
)
ACCOUNT_SELF_READ = _b.node(
    "account.self.read",
    NodeScope.GLOBAL,
    tr(t"permissions-read-account-notifications = Read your own account and notifications."),
    default=Default.ALLOW,
    tags=(Tag.READONLY,),
)
ACCOUNT_IDENTITY_REFRESH = _b.node(
    "account.identity.refresh",
    NodeScope.GLOBAL,
    tr(t"permissions-re-read-linked = Re-read your linked Minecraft name after a rename."),
    default=Default.ALLOW,
)
ACCOUNT_IDENTITY_REFRESH_ANY = _b.node(
    "account.identity.refresh_any",
    NodeScope.GLOBAL,
    tr(t"permissions-re-read-user = Re-read another user's linked Minecraft name."),
    tags=(Tag.MODERATION,),
)
ACCOUNT_IMPERSONATE = _b.node(
    "account.session.impersonate",
    NodeScope.GLOBAL,
    tr(t"permissions-impersonate-account = Act as another account during a debugging session."),
    tags=(Tag.DESTRUCTIVE,),
)
ACCOUNT_SELF_MANAGE = _b.node(
    "account.self.manage",
    NodeScope.GLOBAL,
    tr(t"permissions-edit-profile-visibility = Edit your own profile, visibility, linked identities, and merges."),
    default=Default.ALLOW,
)
ACCOUNT_PROFILE_MODERATE = _b.node(
    "account.profile.moderate",
    NodeScope.GLOBAL,
    tr(t"permissions-clear-user-public = Clear another user's public profile."),
    tags=(Tag.MODERATION,),
)

PERM_GRANT_GLOBAL = _b.node(
    "perm.grant.global",
    NodeScope.GLOBAL,
    tr(t"permissions-grant-revoke-permissions = Grant or revoke permissions anywhere, including global ones."),
)
ROLE_DEFINITION_MANAGE = _b.node(
    "role.definition.manage",
    NodeScope.GLOBAL,
    tr(t"permissions-create-edit-global = Create and edit global permission roles."),
)

DIAGNOSTICS_ERROR_READ = _b.node(
    "diagnostics.error.read",
    NodeScope.GLOBAL,
    tr(t"permissions-read-stored-error = Read a stored error report by the reference its user was shown."),
    tags=(Tag.DIAGNOSTIC, Tag.READONLY),
)
DIAGNOSTICS_ERROR_CLEAR = _b.node(
    "diagnostics.error.clear",
    NodeScope.GLOBAL,
    tr(t"permissions-delete-every-stored = Delete every stored error report."),
    # `@destructive` is excluded from both admin roles (see GLOBAL_ADMIN, GUILD_ADMIN below), so
    # this node's default DENY leaves it reachable only through the owner's unconditional `**`
    # or an explicit grant, without a bespoke "owner only" mechanism.
    tags=(Tag.DESTRUCTIVE, Tag.DIAGNOSTIC),
)

BOT_TREE_SYNC = _b.node(
    "bot.tree.sync",
    NodeScope.GLOBAL,
    tr(t"permissions-synchronise-command-tree = Synchronise the application command tree with Discord."),
)
BOT_RUNTIME_DEBUG = _b.node(
    "bot.runtime.debug",
    NodeScope.GLOBAL,
    tr(t"permissions-run-raw-database = Run raw database and error-handling diagnostics against the live bot."),
    tags=(Tag.DESTRUCTIVE, Tag.DIAGNOSTIC),
)

SETTINGS_RUNTIME_VIEW = _b.node(
    "settings.runtime.view",
    NodeScope.GLOBAL,
    tr(t"permissions-view-wide-settings = View application-wide runtime settings."),
    tags=(Tag.READONLY,),
)
SETTINGS_RUNTIME_EDIT = _b.node(
    "settings.runtime.edit",
    NodeScope.GLOBAL,
    tr(t"permissions-change-wide-settings = Change application-wide runtime settings."),
)

# --------------------------------------------------------------------------- #
# Guild nodes.
#
# These affect a single Discord server, so a guild administrator may delegate
# them within their own guild.
# --------------------------------------------------------------------------- #

SETTINGS_SERVER_VIEW = _b.node(
    "settings.server.view",
    NodeScope.GUILD,
    tr(t"permissions-view-server-bot = View this server's bot settings."),
    tags=(Tag.READONLY,),
)
SETTINGS_SERVER_EDIT = _b.node(
    "settings.server.edit",
    NodeScope.GUILD,
    tr(t"permissions-change-server-bot = Change this server's bot settings."),
)
SETTINGS_VOTING_EDIT = _b.node(
    "settings.voting.edit",
    NodeScope.GUILD,
    tr(t"permissions-change-server-voting = Change this server's voting emojis and role weights."),
)

STARBOARD_BOARD_VIEW = _b.node(
    "starboard.board.view",
    NodeScope.GUILD,
    tr(t"permissions-view-server-starboards = View this server's starboards."),
    tags=(Tag.READONLY,),
)
STARBOARD_BOARD_CREATE = _b.node(
    "starboard.board.create",
    NodeScope.GUILD,
    tr(t"permissions-create-starboard = Create a starboard."),
)
STARBOARD_BOARD_EDIT = _b.node(
    "starboard.board.edit",
    NodeScope.GUILD,
    tr(t"permissions-change-starboard-configuration = Change a starboard's configuration."),
)
STARBOARD_BOARD_DELETE = _b.node(
    "starboard.board.delete",
    NodeScope.GUILD,
    tr(t"permissions-delete-starboard-recorded = Delete a starboard and its recorded stars."),
    # Not @destructive despite deleting rows: that tag is subtracted by both
    # built-in admin roles, and deleting a starboard you created is routine guild
    # administration. @destructive is reserved for irreversible damage to state
    # shared across guilds.
)
STARBOARD_BOARD_RECOUNT = _b.node(
    "starboard.board.recount",
    NodeScope.GUILD,
    tr(t"permissions-recount-starboard-reactions = Recount a starboard's reactions."),
)
STARBOARD_EMOJI_EDIT = _b.node(
    "starboard.emoji.edit",
    NodeScope.GUILD,
    tr(t"permissions-change-which-emojis = Change which emojis count towards a starboard."),
)
STARBOARD_WEIGHT_EDIT = _b.node(
    "starboard.weight.edit",
    NodeScope.GUILD,
    tr(t"permissions-change-starboard-per = Change a starboard's per-role vote weights."),
)

MESSAGE_ARCHIVE_CREATE = _b.node(
    "message.archive.create",
    NodeScope.GUILD,
    tr(t"permissions-archive-channel-messages = Archive a channel's messages."),
)

REDSTONER_PANEL_MANAGE = _b.node(
    "redstoner.panel.manage",
    NodeScope.GUILD,
    tr(t"permissions-post-manage-redstoner = Post and manage the Redstoner self-assign panel."),
)
REDSTONER_ROLE_RESYNC = _b.node(
    "redstoner.role.resync",
    NodeScope.GUILD,
    tr(t"permissions-resynchronise-redstoner-role = Resynchronise Redstoner role membership."),
)

VOTE_BUILD_CAST = _b.node(
    "vote.build.cast",
    NodeScope.GUILD,
    tr(t"permissions-vote-build-reviews = Vote on build submissions and edits. Checked in the network's home server."),
    default=Default.ALLOW,
)
VOTE_POLL_CAST = _b.node(
    "vote.poll.cast",
    NodeScope.GUILD,
    tr(t"permissions-vote-polls = Vote in polls."),
    default=Default.ALLOW,
)
VOTE_POLL_CREATE = _b.node(
    "vote.poll.create",
    NodeScope.GUILD,
    tr(t"permissions-create-poll = Create a poll."),
)
VOTE_NETWORK_CREATE = _b.node(
    "vote.network.create",
    NodeScope.GLOBAL,
    tr(t"permissions-create-poll-carded = Create a poll carded in every server's vote channel."),
)
VOTE_POLL_RECOUNT = _b.node(
    "vote.poll.recount",
    NodeScope.GUILD,
    tr(t"permissions-review-poll-recount = Inspect and retry an incomplete final poll count."),
)
VOTE_POLL_CLOSE_ANY = _b.node(
    "vote.poll.close_any",
    NodeScope.GUILD,
    tr(t"permissions-close-server-poll = Close or review a server poll you did not create."),
)
VOTE_NETWORK_CLOSE_ANY = _b.node(
    "vote.network.close_any",
    NodeScope.GLOBAL,
    tr(t"permissions-close-network-poll = Close or review a network poll you did not create."),
)
VOTE_NETWORK_RECOUNT = _b.node(
    "vote.network.recount",
    NodeScope.GLOBAL,
    tr(t"permissions-recount-network-poll = Inspect and retry an incomplete final count of a network poll."),
)
VOTE_LOG_DELETE_CAST = _b.node(
    "vote.log_delete.cast",
    NodeScope.GUILD,
    tr(t"permissions-vote-build-log = Vote in build log deletion votes."),
)

PERM_NODE_VIEW = _b.node(
    "perm.node.view",
    NodeScope.GUILD,
    tr(t"permissions-browse-permission = Browse the permission catalogue and your own permissions."),
    default=Default.ALLOW,
    tags=(Tag.READONLY,),
)
PERM_SUBJECT_INSPECT = _b.node(
    "perm.subject.inspect",
    NodeScope.GUILD,
    tr(t"permissions-inspect-explain-user = Inspect and explain another user's permissions."),
    tags=(Tag.READONLY,),
)
PERM_AUDIT_VIEW = _b.node(
    "perm.audit.view",
    NodeScope.GUILD,
    tr(t"permissions-read-permission-audit = Read the permission audit log."),
    tags=(Tag.READONLY,),
)
PERM_GRANT_GUILD = _b.node(
    "perm.grant.guild",
    NodeScope.GUILD,
    tr(t"permissions-grant-revoke-server = Grant or revoke this server's permissions."),
)
ROLE_DEFINITION_MANAGE_GUILD = _b.node(
    "role.definition.manage_guild",
    NodeScope.GUILD,
    tr(t"permissions-create-edit-server = Create and edit this server's permission roles."),
)

CATALOGUE = _b.build()
"""Every permission node the application defines."""


@dataclass(frozen=True, slots=True, init=False)
class RoleDefinition:
    """A built-in role's identity and pattern lists.

    Code-defined patterns can evolve with the application without updating seeded
    rows. Stored role patterns supplement these lists, and both are expanded against
    the current catalogue.
    """

    key: str
    name: str
    description: str
    rank: int
    includes: tuple[Pattern, ...]
    excludes: tuple[Pattern, ...]
    protected: bool

    def __init__(
        self,
        key: str,
        name: str,
        description: str,
        rank: int,
        includes: Iterable[Pattern | str],
        excludes: Iterable[Pattern | str] = (),
        *,
        protected: bool = True,
    ) -> None:
        object.__setattr__(self, "key", key)
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "description", description)
        object.__setattr__(self, "rank", rank)
        object.__setattr__(self, "includes", tuple(Pattern.parse(p) if isinstance(p, str) else p for p in includes))
        object.__setattr__(self, "excludes", tuple(Pattern.parse(p) if isinstance(p, str) else p for p in excludes))
        object.__setattr__(self, "protected", protected)


OWNER = RoleDefinition(
    key="owner",
    name="Owner",
    description="The bot owner. Holds everything, unconditionally.",
    rank=1000,
    includes=("**",),
)
GLOBAL_ADMIN = RoleDefinition(
    key="global-admin",
    name="Global administrator",
    description="Application-wide moderation, short of destructive and permission-granting powers.",
    rank=800,
    includes=(
        "catalogue.report.**",
        "build.**",
        "record.**",
        "tag.**",
        "restriction.**",
        "version.**",
        "account.**",
        "settings.**",
        "starboard.**",
        "message.**",
        "redstoner.**",
        "vote.**",
        # A new top-level namespace is not reached by any include above, so it has to be named
        # here or global administrators silently do not hold it.
        "diagnostics.**",
        "perm.subject.inspect",
        "perm.audit.view",
        "perm.grant.guild",
        "role.definition.manage_guild",
    ),
    # Expressed as subtraction rather than a hand-enumerated include list so that
    # a `@destructive` node added later is excluded without editing this role.
    excludes=("@destructive", "bot.**", "perm.grant.global", "role.definition.manage"),
)
GUILD_ADMIN = RoleDefinition(
    key="guild-admin",
    name="Server administrator",
    description="What Discord's Manage Server permission implies, as permission nodes.",
    rank=500,
    includes=(
        "settings.**",
        "starboard.**",
        "message.**",
        "redstoner.**",
        # Not vote.**: vote.network.* manages polls every guild votes in.
        "vote.poll.**",
        "vote.log_delete.**",
        "vote.weight.**",
        "perm.grant.guild",
        "perm.subject.inspect",
        "role.definition.manage_guild",
    ),
    excludes=("@destructive", "settings.runtime.**"),
)
TRUSTED = RoleDefinition(
    key="trusted",
    name="Trusted",
    description="The legacy Trusted tier: schematic diagnostics and log deletion votes.",
    rank=200,
    includes=(
        "build.schematic.measure_timing",
        "vote.log_delete.cast",
    ),
)


class BuiltinRoleKeys(StrEnum):
    """Stable values stored in a built-in role's `builtin_key` column."""

    OWNER = "owner"
    GLOBAL_ADMIN = "global-admin"
    GUILD_ADMIN = "guild-admin"
    TRUSTED = "trusted"


BUILTIN_ROLES: tuple[RoleDefinition, ...] = (OWNER, GLOBAL_ADMIN, GUILD_ADMIN, TRUSTED)
"""Built-in roles, highest rank first."""

BUILTIN_ROLES_BY_KEY: dict[str, RoleDefinition] = {role.key: role for role in BUILTIN_ROLES}
