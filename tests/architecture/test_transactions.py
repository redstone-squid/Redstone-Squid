"""Application scopes own business transactions across all repositories."""

import ast
import importlib
import inspect
import pkgutil
import typing
from pathlib import Path

import squid.core
from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.unit_of_work import AttributedUnitOfWork, ReadUnitOfWork
from tests.support.source_tree import source_nodes, source_tree

UNIT_OF_WORK_MODULES = {Path("squid/core/persistence/unit_of_work.py"), Path("squid/bootstrap/unit_of_work.py")}
SESSION_FACTORY_OWNERS = {
    Path("squid/core/persistence/engine.py"),
    *UNIT_OF_WORK_MODULES,
    # Queue metrics are an infrastructure read, independent of business workflows.
    Path("squid/worker/queue_health.py"),
}


def test_session_factories_stay_with_database_lifetime_owners() -> None:
    violations: list[str] = []
    for path in Path("squid").rglob("*.py"):
        if path in SESSION_FACTORY_OWNERS:
            continue
        violations.extend(
            f"{path}:{node.lineno}"
            for node in source_nodes(source_tree(path))
            if (
                isinstance(node, ast.ImportFrom)
                and node.module is not None
                and node.module.startswith("sqlalchemy")
                and any(alias.name in {"sessionmaker", "async_sessionmaker"} for alias in node.names)
            )
        )
    assert not violations, f"Use a bound repository or an application UoW: {violations}"


def test_sql_adapters_leave_commit_and_rollback_to_the_unit_of_work() -> None:
    violations: list[str] = []
    for path in Path("squid").rglob("*.py"):
        if path in UNIT_OF_WORK_MODULES:
            continue
        tree = source_tree(path)
        imports_sqlalchemy = any(
            isinstance(node, ast.ImportFrom) and node.module is not None and node.module.startswith("sqlalchemy")
            for node in source_nodes(tree)
        )
        if not imports_sqlalchemy:
            continue
        violations.extend(
            f"{path}:{node.lineno}"
            for node in source_nodes(tree)
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"commit", "rollback"}
                # Scope failures abort even when caught by the caller. Commit still belongs to the UoW.
                and not (
                    path == Path("squid/core/builds/infrastructure/edit_scope.py") and node.func.attr == "rollback"
                )
            )
        )
    assert not violations, f"Transaction completion belongs to the application UoW: {violations}"


# Authorization reads, edit receipts, events, idempotency and attribution join most transactions.
SHARED_PACKAGES = {"permissions", "edits", "events", "idempotency", "persistence"}

CROSS_PACKAGE_TRANSACTIONS = {
    ("accounts.application.ports.AccountUnitOfWork", ("accounts", "builds", "creators")): (
        "Merges and deletion rewrite the account's creator and build credits in the same edit as the account."
    ),
    ("creators.application.ports.CreatorUnitOfWork", ("builds", "creators")): (
        "Approving a suggestion moves build credits in the same edit as the page they go to."
    ),
    ("auth.application.ports.ImpersonationUnitOfWork", ("accounts", "auth")): "Reads the account being impersonated.",
    (
        "auth.application.ports.WebSessionUnitOfWork",
        ("accounts", "auth"),
    ): "Signing in creates or links the account with its session.",
    ("builds.application.edits.BuildFieldsUnitOfWork", ("builds", "conversations", "creators", "settings", "voting")): (
        "An edit that needs a vote reads runtime settings and opens the vote with the edit; revising an edit "
        "sent back for changes records the resubmission in its conversation."
    ),
    (
        "builds.application.edits.BuildReviewUnitOfWork",
        ("builds", "conversations", "creators", "reports", "voting"),
    ): "A build status decision writes to the build's conversation and closes any active vote or, for a take-down, reports.",
    ("builds.application.moderation.ModerationUnitOfWork", ("builds", "conversations", "creators", "media")): (
        "Merging a duplicate rejects it, tells its conversation which build was kept. Cleanup saves attach original files."
    ),
    ("builds.application.ports.BuildUnitOfWork", ("builds", "conversations", "creators")): (
        "Edits and decisions on a build under review are recorded in its conversation. What the author knows about "
        "credited people is filed for staff with the build."
    ),
    (
        "builds.application.queries.BuildQueryUnitOfWork",
        ("builds", "records"),
    ): "Reads record titles beside the builds that hold them.",
    ("builds.application.tag_review.TagReviewUnitOfWork", ("builds", "tags")): (
        "Renaming, merging or removing a community tag changes the builds that use it in the same edit."
    ),
    (
        "catalogue.application.stats.CatalogueStatsUnitOfWork",
        ("builds", "records"),
    ): "Reads build and record counts from one snapshot.",
    (
        "catalogue_exports.CatalogueExportUnitOfWork",
        ("builds", "records", "search"),
    ): "Reads builds, records and search from one export snapshot.",
    (
        "minecraft_auth.application.ports.MinecraftAuthorizationUnitOfWork",
        ("accounts", "minecraft_auth"),
    ): "Reads the account's verified Java identity.",
    (
        "notifications.application.NotificationUnitOfWork",
        ("builds", "notifications"),
    ): "Reads build summaries for notification text.",
    (
        "posts.application.ports.PostUnitOfWork",
        ("messages", "posts"),
    ): "Recording an accepted send links its message and post atomically.",
    (
        "records.application.preview.PreviewUnitOfWork",
        ("builds", "records"),
    ): "Reads build summaries for record previews.",
    ("reports.application.CatalogueReportUnitOfWork", ("accounts", "reports")): "Reads the reporting accounts.",
    (
        "schematics.application.preview_storage.PreviewUnitOfWork",
        ("builds", "schematics"),
    ): "A generated preview is an attributed build edit.",
    (
        "schematics.application.storage.SchematicStorageUnitOfWork",
        ("builds", "schematics"),
    ): "Attaching a schematic is an attributed build edit.",
    (
        "search.application.services.SearchUnitOfWork",
        ("records", "search"),
    ): "Reads the formulas of expandable doors to measure the sizes they win.",
    (
        "settings.application.ports.GuildSettingsUnitOfWork",
        ("settings", "voting"),
    ): "Guild settings include vote emoji and role weights.",
    (
        "submissions.application.build_drafts.BuildDraftUnitOfWork",
        ("builds", "conversations", "creators", "settings", "submissions", "voting"),
    ): "Rebasing a draft locks the build it edits, and submitting it may revise an edit sent back for changes.",
    (
        "submissions.application.commit.SubmissionCommitUnitOfWork",
        ("builds", "conversations", "creators", "submissions"),
    ): "Submitting saves the build, files what the author knows about credited people, and finishes the draft.",
    (
        "submissions.application.decisions.ReviewUnitOfWork",
        ("builds", "conversations", "creators", "submissions", "voting"),
    ): "A direct decision or withdrawal updates the submission, build, vote and conversation together.",
    (
        "submissions.application.intake.AttachmentIntakeUnitOfWork",
        ("builds", "conversations", "creators", "media", "submissions"),
    ): (
        "Discarding a supplied file removes its media reference and resolves the intake requirement together. "
        "Builds and conversations come with the draft schematic transaction it extends."
    ),
    (
        "submissions.application.schematics.DraftSchematicUnitOfWork",
        ("builds", "conversations", "creators", "submissions"),
    ): ("The duplicate check only reads the titles of matching builds. Conversations come with the build transaction."),
    (
        "submissions.application.recalculation.RevisionUnitOfWork",
        ("builds", "conversations", "creators", "submissions"),
    ): "Accepting a proposal saves the build and records the edit in its conversation.",
    (
        "tags.application.edits.TagAliasUnitOfWork",
        ("builds", "tags"),
    ): "An alias edit replaces the build restriction alias with it.",
    ("versions.application.ports.VersionUnitOfWork", ("builds", "versions")): (
        "Build history snapshots include version labels, so version changes are build edits."
    ),
}
"""Unit-of-work protocols that first combine repositories of several packages, and why."""


def _repository_packages(protocol: type) -> frozenset[str]:
    """Name the non-shared packages whose repositories a unit-of-work protocol exposes."""
    if ReadUnitOfWork not in protocol.__mro__ or not getattr(protocol, "_is_protocol", False):
        return frozenset()
    packages = set()
    for name in typing.get_protocol_members(protocol) - typing.get_protocol_members(AttributedUnitOfWork):
        build = inspect.getattr_static(SqlAlchemyUnitOfWork, name).func
        packages.add(typing.get_type_hints(build)["return"].__module__.split(".")[2])
    return frozenset(packages - SHARED_PACKAGES)


def _unit_of_work_protocols() -> set[type]:
    for info in pkgutil.walk_packages(squid.core.__path__, "squid.core."):
        if ".migrations" not in info.name:
            importlib.import_module(info.name)
    found: set[type] = set()
    pending = [ReadUnitOfWork]
    while pending:
        for subclass in pending.pop().__subclasses__():
            if subclass not in found and getattr(subclass, "_is_protocol", False):
                found.add(subclass)
                pending.append(subclass)
    return found


def test_cross_package_transactions_are_listed() -> None:
    combining = set()
    for protocol in _unit_of_work_protocols():
        packages = _repository_packages(protocol)
        # A protocol that adds no package to one of its bases repeats that base's combination.
        if len(packages) > 1 and not any(_repository_packages(base) == packages for base in protocol.__bases__):
            name = f"{protocol.__module__.removeprefix('squid.core.')}.{protocol.__qualname__}"
            combining.add((name, tuple(sorted(packages))))
    assert combining == CROSS_PACKAGE_TRANSACTIONS.keys(), (
        "the packages exposed by a cross-package transaction changed; explain the combination in "
        "CROSS_PACKAGE_TRANSACTIONS, or move the write to a queue or domain event (docs/plans/"
        f"change-propagation.md). new: {sorted(combining - CROSS_PACKAGE_TRANSACTIONS.keys())}, "
        f"gone: {sorted(CROSS_PACKAGE_TRANSACTIONS.keys() - combining)}"
    )
