"""The rule-set cache and the epoch watcher that invalidates it."""

from squid.core.actors import UserActor
from squid.core.permissions.application import PermissionEpochWatcher, PermissionService, SubjectRuleCache, cache_key
from squid.core.permissions.application.ports import PermissionSubject, SubjectRecords
from squid.core.permissions.domain import BUILTIN_ROLES_BY_KEY, Effect, Pattern, Rule
from squid.core.permissions.models import PermissionRole, PermissionRoleAssignment
from tests.support.permissions import permission_uow_factory

GUILD = 555

BUILTIN_ROWS = tuple(
    PermissionRole(id=index + 1, slug=role.key, guild_id=None, builtin_key=role.key, rank=role.rank, protected=True)
    for index, role in enumerate(BUILTIN_ROLES_BY_KEY.values())
)
ROLE_ID = {row.builtin_key: row.id for row in BUILTIN_ROWS}


class CountingStore:
    """Count loads and return a trusted-role assignment at a manually controlled epoch."""

    def __init__(self, *, epoch: int = 1) -> None:
        self.epoch_version = epoch
        self.loads = 0

    async def load_for_subject(self, subject: PermissionSubject) -> SubjectRecords:
        account_id = subject.account_id if isinstance(subject, UserActor) else None
        self.loads += 1
        return SubjectRecords(
            epoch=self.epoch_version,
            roles=BUILTIN_ROWS,
            assignments=(PermissionRoleAssignment(role_id=ROLE_ID["trusted"], subject_account_id=account_id),),
            subject=subject,
        )

    async def epoch(self) -> int:
        return self.epoch_version


def rule(pattern: str = "build.**") -> tuple[Rule, ...]:
    return (Rule(pattern=Pattern.parse(pattern), effect=Effect.ALLOW),)


class TestSubjectRuleCache:
    def test_late_load_cannot_overwrite_or_evict_fresh_rules(self) -> None:
        cache = SubjectRuleCache(max_entries=1)
        key = cache_key(UserActor(account_id=7))
        other = cache_key(UserActor(account_id=8))
        cache.put(key, (), epoch=2)
        cache.put(key, rule(), epoch=1)
        assert cache.get(key) == ()
        cache.put(other, rule(), epoch=1)
        assert cache.get(key) == ()


class TestServiceCaching:
    async def test_a_second_check_reuses_the_loaded_rules(self) -> None:
        store = CountingStore()
        permissions = PermissionService(uow_factory=permission_uow_factory(store), cache=SubjectRuleCache())
        subject = UserActor(account_id=7, guild_id=GUILD)

        assert (await permissions.check(subject, "build.schematic.measure_timing")).allowed
        assert (await permissions.check(subject, "vote.poll.cast")).allowed
        assert store.loads == 1

    async def test_a_write_elsewhere_forces_a_reload(self) -> None:
        store = CountingStore()
        cache = SubjectRuleCache()
        permissions = PermissionService(uow_factory=permission_uow_factory(store), cache=cache)
        watcher = PermissionEpochWatcher(cache, uow_factory=permission_uow_factory(store))
        subject = UserActor(account_id=7, guild_id=GUILD)

        await permissions.check(subject, "build.schematic.measure_timing")
        store.epoch_version = 2
        await watcher.refresh()
        await permissions.check(subject, "build.schematic.measure_timing")

        assert store.loads == 2

    async def test_the_owner_is_never_cached(self) -> None:
        """Nothing is loaded for the owner, so nothing may be stored under their key."""
        store = CountingStore()
        cache = SubjectRuleCache()
        permissions = PermissionService(uow_factory=permission_uow_factory(store), cache=cache)

        assert (await permissions.check(UserActor(account_id=1, is_bot_owner=True), "bot.tree.sync")).allowed
        assert store.loads == 0
        assert len(cache) == 0
