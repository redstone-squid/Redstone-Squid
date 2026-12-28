"""Read-only projections that exist only to answer suggestion queries.

These read the same tables the owning contexts do, but shaped for typeahead: display names
together with every alias a user might type, rather than the normalized entities the owning
services return.
"""

from collections.abc import Callable, Collection, Sequence
from uuid import UUID

from rapidfuzz.distance import DamerauLevenshtein
from sqlalchemy import (
    ColumnElement,
    Row,
    Select,
    String,
    Subquery,
    case,
    cast,
    func,
    literal,
    or_,
    select,
    type_coerce,
    union_all,
)
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.accounts.domain import fold_creator_name
from squid.core.accounts.infrastructure.attribution import attributed_credits
from squid.core.accounts.infrastructure.names import account_names
from squid.core.accounts.models import Account, AccountIdentity, AccountProfile, CreatorAlias
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Build, BuildCredit
from squid.core.catalogue.domain.titles import FormattedTitle
from squid.core.records.infrastructure.reads import RecordDefinition, TimelineTitle
from squid.core.search.domain.scope import SearchScope
from squid.core.search.domain.text import close_distance
from squid.core.search.infrastructure.compiler import restriction_names
from squid.core.search.infrastructure.repository import visible_documents
from squid.core.search.infrastructure.vocabulary import title_matches
from squid.core.search.models import SearchDocument, SearchDocumentContent, SearchValue
from squid.core.suggestions.application.queries import AccountEntry, DocumentEntry, TagEntry
from squid.core.tags.domain import TagValueType
from squid.core.tags.models import TagAlias, TagApplicability, TagAssignment, TagDefinition
from squid.core.versions.models import Version


def _account_names(*, private: bool) -> Subquery:
    """Every name an account is known by, with the folded form queries compare.

    Public names leave out hidden profiles, private identities and Discord usernames.
    """
    owners = attributed_credits(private=private)
    credits = (
        select(owners.c.account_id, owners.c.name, CreatorAlias.normalized_name.label("folded"))
        .join(BuildCredit, (BuildCredit.build_id == owners.c.build_id) & (BuildCredit.position == owners.c.position))
        .join(CreatorAlias, CreatorAlias.id == BuildCredit.alias_id)
        .join(Build, Build.id == BuildCredit.build_id)
        .where(Build.submission_status == BuildStatus.APPROVED)
    )
    profiles = select(
        AccountProfile.account_id, AccountProfile.display_name, func.lower(AccountProfile.display_name)
    ).where(AccountProfile.display_name.is_not(None))
    identities = (
        select(AccountIdentity.account_id, AccountIdentity.display_name, func.lower(AccountIdentity.display_name))
        .outerjoin(AccountProfile, AccountProfile.account_id == AccountIdentity.account_id)
        .where(AccountIdentity.display_name.is_not(None))
    )
    if private:
        usernames = select(
            AccountIdentity.account_id, AccountIdentity.username, func.lower(AccountIdentity.username)
        ).where(AccountIdentity.username.is_not(None))
        return union_all(credits, profiles, identities, usernames).subquery()
    return union_all(
        credits,
        profiles.where(AccountProfile.hidden.is_(False)),
        identities.where(AccountIdentity.is_public, AccountProfile.hidden.is_not(True)),
    ).subquery()


def _closest_names(
    names: Subquery, condition: ColumnElement[bool], order: ColumnElement[int], *, limit: int
) -> Select[int, UUID, str]:
    """Select each matching account once, by the name that sorts first in `order`."""
    best = (
        select(names.c.account_id, names.c.name, order.label("position"))
        .ext(distinct_on(names.c.account_id))
        .where(condition)
        .order_by(names.c.account_id, order, names.c.name)
        .subquery()
    )
    return (
        select(Account.id, Account.public_account_id, type_coerce(best.c.name, String()))
        .join(best, best.c.account_id == Account.id)
        .where(Account.deleted_at.is_(None))
        .order_by(best.c.position, func.lower(best.c.name), Account.public_account_id)
        .limit(limit)
    )


class PostgresSuggestionRepository:
    """Read tags, search projections, versions, and creators in the caller's session."""

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def tag_entries(
        self,
        semantic_kind: str | None,
        *,
        build_kind: str | None = None,
        authority: str | None = "official",
    ) -> Sequence[TagEntry]:
        """Return approved definitions of one or all semantic kinds, with their aliases.

        `build_kind` limits results to definitions declared applicable to that kind
        of build. `authority=None` accepts every authority, as needed for showcase tags.
        """
        statement = (
            select(
                TagDefinition.id,
                TagDefinition.stable_key,
                TagDefinition.display_name,
                TagDefinition.semantic_kind,
                TagDefinition.authority,
                TagDefinition.edition,
                TagDefinition.restriction_type,
                select(func.array_agg(TagApplicability.build_kind))
                .where(TagApplicability.tag_id == TagDefinition.id)
                .correlate(TagDefinition)
                .scalar_subquery()
                .label("applies_to"),
                TagDefinition.value_type,
                TagDefinition.description,
                select(func.count())
                .select_from(TagAssignment)
                .join(Build, Build.id == TagAssignment.build_id)
                .where(TagAssignment.tag_id == TagDefinition.id, Build.submission_status == BuildStatus.APPROVED)
                .correlate(TagDefinition)
                .scalar_subquery()
                .label("build_count"),
                func.array_agg(TagAlias.alias)
                .aggregate_order_by(TagAlias.normalized_alias)
                .filter(TagAlias.alias.is_not(None))
                .label("aliases"),
            )
            .outerjoin(TagAlias, TagAlias.tag_id == TagDefinition.id)
            .where(TagDefinition.moderation_status == "approved", ~TagDefinition.withdrawn)
            .group_by(TagDefinition.id)
            .order_by(TagDefinition.display_name)
        )
        if semantic_kind is not None:
            statement = statement.where(TagDefinition.semantic_kind == semantic_kind)
        if authority is not None:
            statement = statement.where(TagDefinition.authority == authority)
        if build_kind is not None:
            statement = statement.join(TagApplicability, TagApplicability.tag_id == TagDefinition.id).where(
                TagApplicability.build_kind == build_kind
            )
        session = self._active_session()
        definitions = await session.execute(statement)
        return [
            TagEntry(
                id=row.id,
                stable_key=row.stable_key,
                display_name=row.display_name,
                semantic_kind=row.semantic_kind,
                authority=row.authority,
                edition=row.edition,
                restriction_type=row.restriction_type,
                applies_to=tuple(sorted(kind.lower() for kind in row.applies_to or ())),
                aliases=tuple(row.aliases or ()),
                description=row.description if row.semantic_kind == "showcase" else None,
                build_count=row.build_count if row.semantic_kind == "showcase" else None,
                value_type=None if row.value_type is TagValueType.NONE else row.value_type.value,
            )
            for row in definitions
        ]

    async def documents(
        self,
        resource_kind: str,
        query: str,
        *,
        statuses: Collection[str] | None = None,
        limit: int,
    ) -> Sequence[DocumentEntry]:
        """Rank exact IDs before matches against titles and their translations.

        Empty queries return the most recently refreshed rows. Status filtering
        is optional; the caller must supply it when a source excludes private builds.
        """
        label = (
            func.coalesce(SearchDocumentContent.document_data["inline_name"].as_string(), SearchDocumentContent.title)
            if resource_kind == "record"
            else SearchDocumentContent.title
        )
        statement = (
            select(
                SearchDocument.source_key,
                label.label("title"),
                SearchDocumentContent.document_data["title_parts"].label("parts"),
                SearchDocumentContent.document_data["given_name"].as_string().label("subtitle"),
                SearchDocument.status,
            )
            .join(SearchDocument.content)
            .where(SearchDocument.resource_kind == resource_kind)
        )
        if statuses is not None:
            statement = statement.where(SearchDocument.status.in_(tuple(statuses)))
        terms = query.strip()
        if terms:
            exact = SearchDocument.source_key == terms
            titles = await title_matches(self._active_session(), terms)
            statement = (
                statement.outerjoin(titles, titles.c.document_id == SearchDocument.id)
                .where(or_(exact, titles.c.score.is_not(None)))
                .order_by(
                    exact.desc(), titles.c.score.desc().nulls_last(), SearchDocument.normalized_title, SearchDocument.id
                )
            )
        else:
            # No query yet: offer what changed most recently, which is what a moderator working a
            # queue or a submitter revisiting their build is looking for.
            statement = statement.order_by(SearchDocumentContent.refreshed_at.desc())
        session = self._active_session()
        rows = (await session.execute(statement.limit(limit))).all()
        return [
            DocumentEntry(
                source_key=row.source_key,
                title=FormattedTitle.from_parts(row.parts).render().inline if row.parts else row.title,
                subtitle=row.subtitle,
                status=row.status,
            )
            for row in rows
        ]

    async def version_ids(self) -> Sequence[tuple[int, str]]:
        """Return version IDs and names, ordered by edition and then newest release first."""
        statement = select(
            Version.id,
            Version.edition,
            Version.label,
        ).order_by(
            Version.edition,
            Version.sort_order.desc(),
        )
        session = self._active_session()
        rows = (await session.execute(statement)).all()
        return [(row.id, f"{row.edition} {row.label}") for row in rows]

    async def conversion_versions(self) -> Sequence[tuple[int, str]]:
        """Return Java releases with a known world-format version."""
        statement = (
            select(Version)
            .where(Version.edition == "Java", Version.data_version.is_not(None))
            .order_by(Version.sort_order.desc())
        )
        rows = (await self._active_session().scalars(statement)).all()
        return [(version.data_version, f"Java {version.label}") for version in rows if version.data_version is not None]

    async def accounts(self, query: str, *, limit: int) -> Sequence[AccountEntry]:
        """Find accounts for staff by public ID, provider ID or any name, hidden or not."""
        text = query.strip().lower()
        if not text:
            return []
        session = self._active_session()
        public_id = cast(Account.public_account_id, String)
        by_id = (
            select(Account.id, Account.public_account_id, literal(text))
            .where(
                Account.deleted_at.is_(None),
                or_(
                    public_id == text,
                    Account.id.in_(select(AccountIdentity.account_id).where(AccountIdentity.subject == text)),
                ),
            )
            .order_by(Account.id)
            .limit(limit)
        )
        found = (await session.execute(by_id)).all() or await self._accounts_named(
            _account_names(private=True), text, limit=limit
        )
        labels = await account_names(session, [account_id for account_id, _, _ in found], private=True)
        return [
            AccountEntry(public_id=public_id, name=labels.get(account_id) or str(public_id), matched=matched)
            for account_id, public_id, matched in found
        ]

    async def creator_profiles(self, query: str, *, limit: int) -> Sequence[tuple[str, str]]:
        """Find public accounts by ID, credited name, profile name or visible identity."""
        try:
            public_id = UUID(query.strip())
        except ValueError:
            pass
        else:
            account = await self._active_session().scalar(
                select(Account.public_account_id)
                .outerjoin(AccountProfile, AccountProfile.account_id == Account.id)
                .where(Account.public_account_id == public_id, AccountProfile.hidden.is_not(True))
            )
            return [(str(account), str(account))] if account else []
        found = await self._accounts_named(_account_names(private=False), query, limit=limit)
        return [(str(public_id), name) for _, public_id, name in found]

    async def _accounts_named(self, names: Subquery, query: str, *, limit: int) -> Sequence[Row[int, UUID, str]]:
        """Return accounts with a name containing the query, closest first, or else a misspelled one.

        Each account comes once, with its closest name. An empty query matches every name.
        """
        session = self._active_session()
        text = fold_creator_name(query)
        folded = names.c.folded
        order = case(
            (folded == text, 0),
            (folded.startswith(text, autoescape=True), 1),
            (folded.contains(" " + text, autoescape=True), 2),
            else_=3,
        )
        rows = (
            await session.execute(_closest_names(names, folded.contains(text, autoescape=True), order, limit=limit))
        ).all()
        budget = close_distance(text)
        if rows or not budget:
            return rows
        # Levenshtein counts a swapped pair as two edits, so allow for that before measuring exactly.
        # It rejects arguments longer than 255 characters.
        edits = case((func.length(folded) <= 64, func.levenshtein_less_equal(folded, text, 2 * budget)))
        distances = {
            name: distance
            for name in await session.scalars(select(folded).distinct().where(edits <= 2 * budget))
            if (distance := DamerauLevenshtein.distance(text, name)) <= budget
        }
        if not distances:
            return []
        order = case(distances, value=folded)
        return (await session.execute(_closest_names(names, folded.in_(distances), order, limit=limit))).all()

    async def filter_values(
        self, field_name: str, prefix: str, *, scope: SearchScope = SearchScope.ALL, limit: int
    ) -> Sequence[str]:
        """Return distinct indexed text values for a field, ordered by the database.

        Prefix matching uses `lower(text_value)` to match the expression in the
        functional index. The query is stripped and casefolded before matching.
        """
        statement = (
            select(SearchValue.text_value)
            .join(SearchDocument)
            .where(
                visible_documents(scope),
                SearchValue.field_name == field_name,
                SearchValue.text_value.is_not(None),
            )
        )
        normalized = prefix.strip().casefold()
        if normalized:
            statement = statement.where(func.lower(SearchValue.text_value).startswith(normalized, autoescape=True))
        if field_name == "restriction" and scope is SearchScope.RECORDS:
            names = restriction_names()
            # Check one live use per tag instead of expanding every matching record.
            used = (
                select(SearchValue.document_id)
                .join(SearchDocument)
                .where(
                    visible_documents(scope),
                    SearchValue.field_name == "category_tag_id",
                    SearchValue.numeric_value == names.c.tag_id,
                )
                .correlate(names)
                .exists()
            )
            shared = select(names.c.text_value).where(used)
            if normalized:
                shared = shared.where(func.lower(names.c.text_value).startswith(normalized, autoescape=True))
            candidates = statement.union(shared).subquery()
            statement = select(candidates.c.text_value).order_by(candidates.c.text_value).limit(limit)
        else:
            statement = statement.distinct().order_by(SearchValue.text_value).limit(limit)
        session = self._active_session()
        return [value for value in (await session.scalars(statement)).all() if value is not None]

    async def record_titles(self, query: str, *, limit: int) -> Sequence[tuple[str, str]]:
        """Return title IDs with the newest definition's readable title.

        Titles without a definition are omitted.
        """
        statement = select(TimelineTitle.id, RecordDefinition).join(
            RecordDefinition, RecordDefinition.id == RecordDefinition.latest_id(TimelineTitle.id)
        )
        terms = query.strip()
        if terms:
            condition = RecordDefinition.inline_name.icontains(terms, autoescape=True)
            if terms.isascii() and terms.isdecimal() and len(terms) <= 19 and int(terms) < 2**63:
                condition = or_(condition, TimelineTitle.id == int(terms))
            statement = statement.where(condition)
        statement = statement.order_by(RecordDefinition.inline_name, TimelineTitle.id).limit(limit)
        rows = await self._active_session().execute(statement)
        return [(str(title_id), definition.catalogue_name.inline) for title_id, definition in rows]

    async def creators(self, query: str, *, limit: int) -> Sequence[str]:
        """Return names used on approved builds."""
        statement = select(CreatorAlias.name).where(
            select(BuildCredit.id)
            .join(Build, Build.id == BuildCredit.build_id)
            .where(BuildCredit.alias_id == CreatorAlias.id, Build.submission_status == BuildStatus.APPROVED)
            .exists()
        )
        # Folded the same way the stored column is, so a prefix typed in any case or
        # compatibility form matches. Anchored on `normalized_name`, which the unique index
        # and the `text_pattern_ops` prefix index are both built on.
        terms = fold_creator_name(query)
        if terms:
            statement = statement.where(CreatorAlias.normalized_name.startswith(terms, autoescape=True))
        statement = statement.order_by(CreatorAlias.normalized_name).limit(limit)
        session = self._active_session()
        return (await session.scalars(statement)).all()
