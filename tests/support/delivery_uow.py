"""Delivery-service scopes that publish shallow repository copies on commit.

Nested mutable objects remain shared with the fixture; these scopes do not isolate in-place
changes to those objects. Use repository methods that replace state when testing rollback.
"""

from collections.abc import Sequence
from copy import copy

from squid.core.builds.application.queries import ListedBuild
from tests.support.unit_of_work import PublishingFakeUnitOfWork


class DomainEventUnitOfWork[RepositoryT](PublishingFakeUnitOfWork[RepositoryT]):
    def __init__(self, repository: RepositoryT) -> None:
        super().__init__(repository, clone=copy)

    @property
    def domain_events(self) -> RepositoryT:
        return self.state


class ReconciliationUnitOfWork[RepositoryT](PublishingFakeUnitOfWork[RepositoryT]):
    def __init__(self, repository: RepositoryT) -> None:
        super().__init__(repository, clone=copy)

    @property
    def reconciliation(self) -> RepositoryT:
        return self.state


class EmptyBuildQueries:
    async def get_summaries(self, build_ids: Sequence[int]) -> Sequence[ListedBuild]:
        return ()


class NotificationUnitOfWork[RepositoryT](PublishingFakeUnitOfWork[RepositoryT]):
    def __init__(self, repository: RepositoryT) -> None:
        super().__init__(repository, clone=copy)

    @property
    def build_queries(self) -> EmptyBuildQueries:
        return EmptyBuildQueries()

    @property
    def notifications(self) -> RepositoryT:
        return self.state
