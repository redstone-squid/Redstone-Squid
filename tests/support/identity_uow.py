"""Typed transaction scopes for identity service fixtures.

CLI and Minecraft scopes copy accounts for reads but only publish their authorization
repository. WebScope also publishes account changes when it commits.
"""

from copy import deepcopy
from typing import override
from unittest.mock import AsyncMock

from squid.core.actors import ActingContext
from squid.core.creators.application.ports import CreatorRepository
from squid.core.permissions.application.ports import PermissionRepository, PermissionSubject, SubjectRecords
from tests.support.database import TEST_WORKER
from tests.support.unit_of_work import PublishingFakeUnitOfWork


class AccountScope[AccountsT](PublishingFakeUnitOfWork[AccountsT]):
    @property
    def permissions(self) -> PermissionRepository:
        return self

    async def load_for_subject(self, subject: PermissionSubject) -> SubjectRecords:
        return SubjectRecords(0, subject)

    async def epoch(self) -> int:
        return 0

    @property
    def accounts(self) -> AccountsT:
        return self.state

    @property
    def creators(self) -> CreatorRepository:
        """Creators with no credited names or handles."""
        creators = AsyncMock(spec=CreatorRepository)
        creators.credited_names.return_value = creators.handles.return_value = ()
        return creators


class CliScope[RepositoryT, AccountsT](PublishingFakeUnitOfWork[RepositoryT]):
    def __init__(self, repository: RepositoryT, accounts: AccountsT, *, context: ActingContext = TEST_WORKER) -> None:
        super().__init__(repository, context=context)
        self.accounts = deepcopy(accounts)

    @property
    def cli_authorization(self) -> RepositoryT:
        return self.state


class MinecraftScope[RepositoryT, AccountsT](PublishingFakeUnitOfWork[RepositoryT]):
    def __init__(self, repository: RepositoryT, accounts: AccountsT, *, context: ActingContext = TEST_WORKER) -> None:
        super().__init__(repository, context=context)
        self.accounts = deepcopy(accounts)

    @property
    def minecraft_authorization(self) -> RepositoryT:
        return self.state


class WebScope[RepositoryT, AccountsT](PublishingFakeUnitOfWork[RepositoryT]):
    def __init__(self, repository: RepositoryT, accounts: AccountsT, *, context: ActingContext = TEST_WORKER) -> None:
        super().__init__(repository, context=context)
        self._accounts = accounts
        self.accounts = deepcopy(accounts)

    @property
    def web_sessions(self) -> RepositoryT:
        return self.state

    @override
    async def commit(self) -> None:
        await super().commit()
        vars(self._accounts).update(vars(deepcopy(self.accounts)))
