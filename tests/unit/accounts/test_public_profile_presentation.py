"""What a stranger sees: the visibility matrix applied by `PublicCreatorProfile.from_record`."""

from dataclasses import replace
from uuid import UUID

from whenever import Instant

from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.models import AccountIdentity
from squid.core.creators.domain.names import CreditedNameCount
from squid.core.creators.domain.profiles import CreatorProfileRecord, ProfileLink, PublicCreatorProfile
from squid.core.creators.models import Creator

PUBLIC_ID = UUID("11111111-1111-4111-8111-111111111111")
JOINED = Instant.from_utc(2026, 1, 1)

DISCORD = AccountIdentity(
    provider=IdentityProvider.DISCORD, subject="123", display_name="squidder", id=1, avatar_key="abc"
)
JAVA = AccountIdentity(
    provider=IdentityProvider.JAVA,
    subject="0d1e5f2a-3b4c-4d5e-8f60-718293a4b5c6",
    display_name="Notch",
    id=2,
)


def record(profile: Creator, *identities: AccountIdentity) -> CreatorProfileRecord:
    return CreatorProfileRecord(
        public_id=PUBLIC_ID,
        account_id=7,
        profile=profile,
        identities=identities or (DISCORD, JAVA),
        aliases=(CreditedNameCount("Notch", build_count=3),),
        joined_at=JOINED,
    )


class TestHiddenIdentities:
    def test_hidden_identity_is_stripped(self) -> None:
        hidden_discord = replace(DISCORD, is_public=False)
        public = PublicCreatorProfile.from_record(record(Creator(account_id=7), hidden_discord, JAVA))
        assert [identity.provider for identity in public.identities] == [IdentityProvider.JAVA]


class TestHiddenProfile:
    def test_hidden_profile_omits_credit_links(self) -> None:
        profile = Creator(
            account_id=7,
            display_name="Notch",
            bio="secret",
            pronouns="they/them",
            links=(ProfileLink("Site", "https://example.com"),),
            avatar_identity_id=2,
            hidden=True,
        )
        public = PublicCreatorProfile.from_record(record(profile))
        assert public.hidden
        assert public.aliases == ()
        assert public.display_name is None
        assert public.bio is None
        assert public.pronouns is None
        assert public.links == ()
        assert public.avatar_url is None
        assert public.identities == ()
        assert public.joined_at is None


class TestRedirects:
    def test_merged_creator_reports_its_canonical_id(self) -> None:
        canonical = UUID("22222222-2222-4222-8222-222222222222")
        base = record(Creator(account_id=7))
        public = PublicCreatorProfile.from_record(replace(base, canonical_public_id=canonical))
        assert public.was_redirected
        assert public.canonical_public_id == canonical


def test_name_prefers_display_name_then_most_credited_name_then_minecraft_identity() -> None:
    named = Creator(account_id=7, display_name="Space Builder")
    unnamed = Creator(account_id=7)
    aliases = (CreditedNameCount("Zed", build_count=5), CreditedNameCount("Ant", build_count=2))

    assert PublicCreatorProfile.from_record(record(named)).name == "Space Builder"
    assert PublicCreatorProfile.from_record(replace(record(unnamed), aliases=aliases)).name == "Zed"
    assert PublicCreatorProfile.from_record(replace(record(unnamed), aliases=())).name == "Notch"
