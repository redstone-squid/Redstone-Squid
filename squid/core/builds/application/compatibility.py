"""Report and review build compatibility with Minecraft releases."""

from squid.core.actors import Actor
from squid.core.builds.application.ports import (
    BuildCompatibilityUnitOfWork,
)
from squid.core.builds.application.queries import visible_builds
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.compatibility import BuildEditions, PendingVersionResults
from squid.core.builds.errors import BuildNotFoundError
from squid.core.builds.models import Build
from squid.core.errors import (
    AuthorizationError,
    NotFoundError,
    ValidationError,
)
from squid.core.pagination import Page, PageSelector
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_EDIT,
    REPORT_SUBMIT,
)
from squid.core.unit_of_work import UnitOfWorkFactory


class BuildCompatibilityService:
    def __init__(
        self,
        *,
        uow_factory: UnitOfWorkFactory[BuildCompatibilityUnitOfWork],
        permissions: PermissionService,
        actor: Actor,
    ) -> None:
        self._uow_factory = uow_factory
        self._permissions = permissions
        self._actor = actor

    async def report(self, build_id: int, version: str, *, compatible: bool) -> bool:
        """Record that a build works or fails on a release, and return whether the result counts yet.

        Results from the build's maintainers and from moderators count at once. Other members may
        report on approved builds; their result waits until one of those confirms it, and reporting
        again replaces their waiting result. A release without an edition, such as "1.21.4", is
        read in the build's edition, or Java when the build names none or both.
        """
        actor = self._actor
        account_id = actor.require_account_id()
        async with self._uow_factory() as uow:
            await self._permissions.require(actor, REPORT_SUBMIT, uow=uow)
            build = await uow.builds.get_for_update(build_id)
            if build is None:
                raise BuildNotFoundError(build_id)
            confirmed = await self._settles_results(build, actor, uow)
            if not confirmed and build.submission_status is not BuildStatus.APPROVED:
                raise BuildNotFoundError(build_id)
            await uow.version_reports.report(
                build_id,
                _release_name(build, version, confirming=confirmed and compatible),
                compatible=compatible,
                account_id=account_id,
                confirmed=confirmed,
            )
            await uow.commit()
            return confirmed

    async def list_pending(self, build_id: int) -> list[PendingVersionResults]:
        """Unconfirmed results on a build anyone can see. They do not change the build's releases."""
        async with self._uow_factory() as uow:
            build = await uow.builds.get(build_id)
            if build is None or not await visible_builds((build,), self._actor, self._permissions, uow=uow):
                raise BuildNotFoundError(build_id)
            return await uow.version_reports.list_pending(build_id)

    async def may_settle_reports(self, build_id: int) -> bool:
        """Whether the caller maintains or moderates the build, so may confirm members' results."""
        async with self._uow_factory() as uow:
            build = await uow.builds.get(build_id)
            return build is not None and await self._settles_results(build, self._actor, uow)

    async def page_pending(self, selector: PageSelector, page_size: int) -> Page[PendingVersionResults]:
        """Unconfirmed results on every build, grouped by build and release, oldest first."""
        await self._permissions.require(self._actor, BUILD_SUBMISSION_EDIT)
        async with self._uow_factory() as uow:
            return await uow.version_reports.page_pending(selector, page_size)

    async def settle_reports(self, build_id: int, version: str, *, compatible: bool | None) -> list[int | None]:
        """Confirm the waiting results on a release that agree with `compatible`, and reject the rest.

        None rejects them all. Only the build's maintainers and moderators may settle results.
        Returns the reporters whose results were settled.

        Raises:
            NotFoundError: No results were waiting on that release.
        """
        actor = self._actor
        reviewer_id = actor.require_account_id()
        async with self._uow_factory() as uow:
            build = await uow.builds.get_for_update(build_id)
            if build is None:
                raise BuildNotFoundError(build_id)
            if not await self._settles_results(build, actor, uow):
                raise AuthorizationError
            reporters = await uow.version_reports.settle_reports(
                build_id,
                _release_name(build, version, confirming=compatible is True),
                compatible=compatible,
                reviewer_id=reviewer_id,
            )
            if not reporters:
                raise NotFoundError
            await uow.commit()
            return reporters

    async def _settles_results(self, build: Build, actor: Actor, uow: BuildCompatibilityUnitOfWork) -> bool:
        if build.is_maintainer(actor.linked_account_id):
            return True
        return (await self._permissions.check(actor, BUILD_SUBMISSION_EDIT, uow=uow)).allowed


def _release_name(build: Build, version: str, *, confirming: bool = False) -> str:
    version = version.strip()
    if version.split(" ", 1)[0].casefold() in {"java", "bedrock"}:
        if confirming and (declaration := build.compatibility):
            edition = version.split(" ", 1)[0].title()
            if all(entry.edition != edition for entry in declaration.editions):
                msg = f"Add {edition} to the build before confirming a working release."
                raise ValidationError(msg)
        return version
    editions = (
        BuildEditions(entry.edition for entry in declaration.editions)
        if (declaration := build.compatibility)
        else BuildEditions.from_compatibility(build.version_spec, build.versions)
    )
    edition = next(iter(editions)) if len(editions) == 1 else "Java"
    return f"{edition} {version}"
