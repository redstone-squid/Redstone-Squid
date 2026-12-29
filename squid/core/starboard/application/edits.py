"""Versioned configuration edits and reversible creation of unused starboards."""

from typing import Annotated, Protocol, cast, override

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from squid.core.actors import Actor, UserActor
from squid.core.edits.application import EditUnitOfWork
from squid.core.edits.domain import EditCommand, EditValues, PreparedEdit, Revision, require_revision
from squid.core.edits.fields import Aggregate, FieldCommand
from squid.core.errors import (
    ConflictError,
    GuildContextRequiredError,
    NotFoundError,
    ValidationError,
)
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain import PermissionNode
from squid.core.permissions.domain.catalogue import (
    STARBOARD_BOARD_CREATE,
    STARBOARD_BOARD_DELETE,
    STARBOARD_BOARD_EDIT,
    STARBOARD_EMOJI_EDIT,
    STARBOARD_WEIGHT_EDIT,
)
from squid.core.starboard.application.ports import StarboardUnitOfWork
from squid.core.starboard.application.snapshots import StarboardSnapshot
from squid.core.starboard.domain import EDITABLE_SETTINGS, StarboardDirection
from squid.core.starboard.models import StarboardConfig, StarboardEmoji

STARBOARD_EDIT = "starboard.configure"
STARBOARD_CREATE = "starboard.create"
STARBOARD_DELETE = "starboard.delete"


class StarboardEditUnitOfWork(StarboardUnitOfWork, EditUnitOfWork, Protocol):
    pass


class EmojiValues(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    emoji: str
    direction: StarboardDirection
    multiplier: Annotated[float, Field(gt=0)]
    position: int

    def row(self) -> StarboardEmoji:
        return StarboardEmoji(**self.model_dump())


class BoardValues(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    guild_id: int
    settings: dict[str, JsonValue]
    emojis: tuple[EmojiValues, ...]
    weights: dict[int, Annotated[float, Field(gt=0)]]
    sources: tuple[int, ...] | None = None

    @classmethod
    def capture(cls, snapshot: StarboardSnapshot) -> BoardValues:
        return cls(
            guild_id=snapshot.guild_id,
            settings=cast(dict[str, JsonValue], dict(snapshot.settings)),
            emojis=tuple(
                EmojiValues(emoji=emoji, direction=direction, multiplier=weight, position=position)
                for emoji, direction, weight, position in snapshot.emojis
            ),
            weights=dict(snapshot.weights),
            sources=snapshot.sources,
        )

    def values(self) -> EditValues:
        return EditValues.of(self.model_dump(mode="json"))

    def config(self, starboard_id: int) -> StarboardConfig:
        if self.settings.keys() != EDITABLE_SETTINGS.keys():
            msg = "A starboard configuration must include exactly its editable settings."
            raise ValidationError(msg)
        for key, value in self.settings.items():
            valid = False
            match EDITABLE_SETTINGS[key]:
                case "boolean":
                    valid = isinstance(value, bool)
                case "integer":
                    valid = isinstance(value, int) and not isinstance(value, bool)
                case "threshold":
                    valid = isinstance(value, (int, float)) and not isinstance(value, bool)
                case "text":
                    valid = isinstance(value, str)
            if not valid:
                msg = f"Invalid value for starboard setting {key}."
                raise ValidationError(msg)
        row = StarboardConfig(
            id=starboard_id,
            guild_id=self.guild_id,
            name=str(self.settings["name"]),
            channel_id=int(str(self.settings["channel_id"])),
            emojis=tuple(emoji.row() for emoji in self.emojis),
            sources=self.sources,
        )
        for key, value in self.settings.items():
            setattr(row, key, value)
        row.name = row.name.strip()
        row.validate()
        return row


class BoardPresence(BoardValues):
    present: bool


class StarboardOperations:
    def __init__(self, permissions: PermissionService) -> None:
        self._permissions = permissions

    @staticmethod
    def identity(command: EditCommand) -> int:
        if len(command.expected) != 1 or command.expected[0].target.kind != "starboard":
            msg = "A starboard edit must guard one board's revision."
            raise ValidationError(msg)
        return int(command.expected[0].target.key)

    async def row(
        self, uow: StarboardEditUnitOfWork, command: EditCommand, *, missing: bool = False
    ) -> tuple[StarboardConfig | None, Revision]:
        """Lock the board and check its revision. A board that does not exist yet has revision 0."""
        row = await uow.starboards.get(self.identity(command), for_update=True, include_archived=True)
        revision = require_revision(command.expected[0], 0 if row is None else row.revision)
        if row is None and not missing:
            msg = "Starboard not found."
            raise NotFoundError(msg)
        return row, revision

    async def authorize_board(
        self, uow: StarboardEditUnitOfWork, actor: Actor, guild_id: int, nodes: set[PermissionNode]
    ) -> None:
        if not isinstance(actor, UserActor) or actor.guild_id != guild_id:
            raise GuildContextRequiredError
        if nodes:
            await self._permissions.require(actor, *sorted(nodes, key=lambda node: node.name), uow=uow)

    @staticmethod
    async def board_values(uow: StarboardEditUnitOfWork, row: StarboardConfig) -> BoardValues:
        return BoardValues.capture(StarboardSnapshot.capture(row, dict(await uow.starboards.role_multipliers(row.id))))


class StarboardEdit(FieldCommand[StarboardEditUnitOfWork, StarboardConfig, BoardValues], StarboardOperations):
    def __init__(self, permissions: PermissionService) -> None:
        StarboardOperations.__init__(self, permissions)

        async def load(uow: StarboardEditUnitOfWork, command: EditCommand) -> StarboardConfig:
            row = await uow.starboards.get(int(command.expected[0].target.key), for_update=True, include_archived=True)
            if row is None or row.archived:
                raise NotFoundError
            return row

        async def flush(uow: StarboardEditUnitOfWork, row: StarboardConfig, expected: Revision) -> Revision:
            return await uow.starboards.flush_revision(row, expected)

        async def authorize_root(uow: StarboardEditUnitOfWork, actor: Actor, row: StarboardConfig) -> None:
            if not isinstance(actor, UserActor) or actor.guild_id != row.guild_id:
                raise GuildContextRequiredError

        FieldCommand.__init__(
            self, Aggregate("starboard", load, lambda row: row.revision, flush), BoardValues, authorize_root
        )

    @override
    async def capture(self, uow: StarboardEditUnitOfWork, root: StarboardConfig, command: EditCommand) -> BoardValues:
        return await self.board_values(uow, root)

    @override
    async def validate(
        self,
        uow: StarboardEditUnitOfWork,
        actor: Actor,
        root: StarboardConfig,
        command: EditCommand,
        before: BoardValues,
        after: BoardValues,
    ) -> BoardValues:
        if after.guild_id != root.guild_id:
            msg = "A starboard edit cannot change its guild."
            raise ValidationError(msg)
        nodes = set()
        if before.settings != after.settings or before.sources != after.sources:
            nodes.add(STARBOARD_BOARD_EDIT)
        if before.emojis != after.emojis:
            nodes.add(STARBOARD_EMOJI_EDIT)
        if before.weights != after.weights:
            nodes.add(STARBOARD_WEIGHT_EDIT)
        await StarboardOperations.authorize_board(self, uow, actor, root.guild_id, nodes or {STARBOARD_BOARD_EDIT})
        normalized = after.config(root.id)
        await uow.starboards.lock_names(root.guild_id)
        collision = await uow.starboards.get_by_name(root.guild_id, normalized.name)
        if collision is not None and collision.id != root.id:
            msg = "A starboard with this name already exists."
            raise ConflictError(msg)
        return after.model_copy(update={"settings": after.settings | {"name": normalized.name}})

    @override
    async def write(
        self, uow: StarboardEditUnitOfWork, root: StarboardConfig, before: BoardValues, after: BoardValues
    ) -> None:
        for key, value in after.settings.items():
            setattr(root, key, value)
        if after.sources != before.sources:
            await uow.starboards.set_sources(root.id, after.sources)
        if after.emojis != before.emojis:
            await uow.starboards.set_emojis(root.id, tuple(emoji.row() for emoji in after.emojis))
        for role_id in before.weights.keys() | after.weights.keys():
            if before.weights.get(role_id) != after.weights.get(role_id):
                await uow.starboards.set_role_multiplier(root.id, role_id, after.weights.get(role_id))


class StarboardCreation(StarboardOperations):
    async def prepare(self, uow: StarboardEditUnitOfWork, command: EditCommand) -> PreparedEdit:
        actor = uow.context.effective
        row, revision = await self.row(uow, command, missing=True)
        after = BoardPresence.model_validate(command.values.unpack())
        normalized = after.config(self.identity(command))
        after = after.model_copy(update={"settings": after.settings | {"name": normalized.name}})
        await self.authorize_board(uow, actor, after.guild_id, {STARBOARD_BOARD_CREATE})
        if row is None:
            if not after.present:
                msg = "Starboard not found."
                raise NotFoundError(msg)
            before = after.model_copy(update={"present": False})
        else:
            before = BoardPresence(**(await self.board_values(uow, row)).model_dump(), present=not row.archived)
            if before.model_copy(update={"present": after.present}) != after:
                msg = "The starboard configuration changed after creation."
                raise ConflictError(msg)
            if not after.present and not await uow.starboards.is_unused(row.id):
                msg = "This starboard is already in use; creation cannot be undone."
                raise ConflictError(msg)
        if after.present:
            await uow.starboards.lock_names(after.guild_id)
            collision = await uow.starboards.get_by_name(after.guild_id, normalized.name)
            if collision is not None and collision.id != self.identity(command):
                msg = "A starboard with this name already exists."
                raise ConflictError(msg)
        return PreparedEdit(before.values(), after.values(), revisions=(revision,))

    async def apply(
        self, uow: StarboardEditUnitOfWork, command: EditCommand, prepared: PreparedEdit
    ) -> tuple[Revision, ...]:
        row, _ = await self.row(uow, command, missing=True)
        after = BoardPresence.model_validate(prepared.after.unpack())
        if row is None:
            row = after.config(self.identity(command))
            await uow.starboards.create_reserved(row)
            for role_id, weight in after.weights.items():
                await uow.starboards.set_role_multiplier(row.id, role_id, weight)
        else:
            row.archived = not after.present
        return (await uow.starboards.flush_revision(row, prepared.revisions[0]),)


class StarboardDeletion(StarboardOperations):
    async def prepare(self, uow: StarboardEditUnitOfWork, command: EditCommand) -> PreparedEdit:
        actor = uow.context.effective
        row, revision = await self.row(uow, command)
        assert row is not None
        await self.authorize_board(uow, actor, row.guild_id, {STARBOARD_BOARD_DELETE})
        before = BoardPresence(**(await self.board_values(uow, row)).model_dump(), present=not row.archived)
        return PreparedEdit(
            before.values(), before.model_copy(update={"present": False}).values(), final=True, revisions=(revision,)
        )

    async def apply(
        self, uow: StarboardEditUnitOfWork, command: EditCommand, prepared: PreparedEdit
    ) -> tuple[Revision, ...]:
        row, _ = await self.row(uow, command)
        assert row is not None
        row.archived = True
        return (await uow.starboards.flush_revision(row, prepared.revisions[0]),)
