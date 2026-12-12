"""Loads that see staged inputs belong to the transaction that staged them."""

import asyncio
from contextvars import Context

import anyio
import pytest

from squid_reactivity import (
    Reactive,
    ReactiveConflictError,
    ReactiveWriteError,
    computed,
    observe_reads,
    state,
    transaction,
)
from squid_reactivity.resources import Pending, PendingMode, Ready, resource
from squid_reactivity.transactions import (
    TransactionContext,
    fresh_transaction,
    readonly_transaction,
    relaxed_read,
    strong_read,
)


class Page(Reactive):
    key: int = state(1)

    @resource
    async def title(self) -> str:
        return f"Page {self.key}"


@pytest.mark.parametrize("action", ["invalidate", "reload", "resolve"])
async def test_rollback_preserves_the_committed_resource(action: str) -> None:
    page = Page()
    assert await page.title == "Page 1"
    published: list[str] = []
    unsubscribe = page.title.address.subscribe(lambda address: published.append(address.name))
    with pytest.raises(ValueError, match="abort"), transaction():
        page.key = 2
        if action == "invalidate":
            page.title.invalidate()
            assert page.title.pending
        elif action == "reload":
            assert await page.title.reload() == Ready("Page 2")
        else:
            assert page.title.pending
            assert await page.title.resolve() == Ready("Page 2")
        assert Context().run(lambda: page.title.status) == Ready("Page 1")
        raise ValueError("abort")

    assert page.title.status == Ready("Page 1")
    assert published == []
    unsubscribe()


async def test_status_alone_does_not_enlist_a_participant() -> None:
    page = Page()
    with readonly_transaction():
        assert page.title.status == Pending()
    assert await page.title == "Page 1"
    page.key = 2
    with transaction():
        assert page.title.pending
        # A fresh transaction is admitted only if the outer one has staged no work.
        with fresh_transaction(transaction_context=TransactionContext.create()):
            assert page.title.pending


async def test_independent_reader_does_not_join_a_load_with_staged_inputs() -> None:
    started = asyncio.Event()
    resume = asyncio.Event()

    class SlowPage(Page):
        @resource
        async def detail(self) -> int:
            key = self.key
            if key == 2:
                started.set()
                await resume.wait()
            return key

    page = SlowPage()

    async def preview() -> None:
        with pytest.raises(ValueError, match="abort"), transaction():
            page.key = 2
            assert await page.detail == 2
            raise ValueError("abort")

    with anyio.fail_after(2):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(preview)
            await started.wait()
            assert await page.detail == 1
            resume.set()
    assert page.detail.status == Ready(1)


@pytest.mark.parametrize("change_title", [True, False])
async def test_commit_keeps_nested_loads_and_their_computed_inputs(change_title: bool) -> None:
    loaded: list[str] = []

    class Article(Page):
        section: str = state("news")

        @computed
        def slug(self) -> str:
            return f"/{self.section}/{self.key}"

        @resource
        async def link(self) -> str:
            loaded.append(self.slug)
            return f"{self.slug} {await self.title}"

    page = Article()
    with transaction():
        page.key = 2
        assert await page.link == "/news/2 Page 2"
        assert Context().run(lambda: page.link.pending and page.title.pending)
    assert page.title.status == Ready("Page 2")
    assert page.link.status == Ready("/news/2 Page 2")
    with transaction():
        assert await page.link == "/news/2 Page 2"
    assert loaded == ["/news/2"]
    if change_title:
        page.title.replace("Edited")
    else:
        page.section = "archive"
    assert page.link.pending
    assert await page.link == ("/news/2 Edited" if change_title else "/archive/2 Page 2")


async def test_implicit_load_cannot_overwrite_a_newer_committed_replacement() -> None:
    page = Page()
    with transaction():
        assert await page.title == "Page 1"
        Context().run(page.title.replace, "Edited")
    assert page.title.status == Ready("Edited")


@pytest.mark.parametrize("mode", [PendingMode.ATOMIC, PendingMode.EXPLICIT])
async def test_every_read_sees_the_last_replacement(mode: PendingMode) -> None:
    class Profile(Reactive):
        @resource(pending=mode)
        async def name(self) -> str:
            return "old"

        @computed
        def display(self) -> str:
            return self.name.value.upper()

    profile = Profile()
    assert await profile.name == "old"
    with transaction():
        assert profile.display == "OLD"
        for name in ("first", "second"):
            profile.name.replace(name)
            assert profile.name.status == Ready(name)
            assert profile.name.latest_ready == Ready(name)
            assert not profile.name.pending
            assert await profile.name.resolve() == Ready(name)
            assert await profile.name == name
            assert profile.display == name.upper()
            assert Context().run(lambda: profile.display) == "OLD"
    assert profile.display == "SECOND"


async def test_read_only_loads_are_private_and_reject_explicit_writes() -> None:
    page = Page()
    with readonly_transaction():
        assert await page.title == "Page 1"
        assert page.title.value == "Page 1"
        with pytest.raises(ReactiveWriteError):
            page.title.invalidate()
    assert page.title.pending
    with observe_reads():
        with pytest.raises(ReactiveWriteError):
            page.title.replace("invalid")
        with pytest.raises(ReactiveWriteError):
            await page.title.reload()
    assert page.title.pending


async def test_invalidate_after_replace_and_reload_in_one_transaction() -> None:
    page = Page()
    page.title.replace("saved")
    with transaction():
        page.title.replace("working")
        page.title.invalidate()
        assert page.title.status == Pending(Ready("working"))
        assert await page.title == "Page 1"
        assert Context().run(lambda: page.title.value) == "saved"
    assert page.title.status == Ready("Page 1")
    with transaction():
        page.title.invalidate()
    assert page.title.status == Pending(Ready("Page 1"))


async def test_blind_write_and_competing_commit_cannot_share_a_revision() -> None:
    page = Page()
    assert await page.title == "Page 1"

    def compete() -> None:
        page.key = 3
        page.title.replace("Page 3")

    with transaction():
        page.key = 2
        Context().run(compete)
        assert await page.title == "Page 2"
        page.title.replace("edited")
    assert page.key == 2
    assert page.title.status == Ready("edited")


async def test_an_obsolete_child_load_cannot_publish_its_parent() -> None:
    class Article(Page):
        @resource
        async def heading(self) -> str:
            return (await self.title).upper()

    page = Article()
    with transaction():
        assert await page.heading == "PAGE 1"
        Context().run(page.title.replace, "edited")
    assert page.heading.status == Pending()
    assert await page.heading == "EDITED"


@pytest.mark.parametrize("warm", [False, True])
@pytest.mark.parametrize("change_input", [False, True])
async def test_strong_reads_guard_resources_and_inputs(warm: bool, change_input: bool) -> None:
    page = Page()
    other = Page()
    if warm:
        assert await page.title == "Page 1"
    with pytest.raises(ReactiveConflictError), transaction(), strong_read():
        assert await page.title == "Page 1"
        other.key = 4
        if change_input:
            Context().run(setattr, page, "key", 2)
        else:
            Context().run(page.title.replace, "concurrent")
    assert other.key == 1


async def test_resource_read_modify_write_conflicts_unless_relaxed() -> None:
    page = Page()
    page.title.replace("original")
    with pytest.raises(ReactiveConflictError), transaction():
        page.title.replace(page.title.value.upper())
        Context().run(page.title.replace, "other")
    assert page.title.value == "other"

    with transaction(), relaxed_read():
        page.title.replace(page.title.value.upper())
        Context().run(page.title.replace, "newer")
    assert page.title.value == "OTHER"


async def test_owner_publishes_loads_completed_by_child_tasks() -> None:
    page = Page()
    with transaction():
        page.key = 4
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(page.title.resolve)
        assert page.title.status == Ready("Page 4")
        assert Context().run(lambda: page.title.pending)
    assert page.title.status == Ready("Page 4")


async def test_child_finishing_after_rollback_reads_committed_status() -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    results = []

    class Slow(Page):
        @resource
        async def detail(self) -> int:
            key = self.key
            started.set()
            await release.wait()
            return key

    page = Slow()

    async def load() -> None:
        results.append(await page.detail.resolve())

    async with anyio.create_task_group() as tasks:
        with pytest.raises(ValueError, match="abort"), transaction():
            page.key = 9
            tasks.start_soon(load)
            await started.wait()
            raise ValueError("abort")
        release.set()
    assert results == [Pending()]
    assert await page.detail == 1


async def test_resource_write_keeps_its_identity_when_renumbered_at_commit() -> None:
    page = Page()
    page.title.replace("initial")
    with transaction():
        page.title.replace("local")
        with observe_reads() as reads:
            assert page.title.value == "local"
        Context().run(page.title.replace, "other")
        other_version = Context().run(lambda: page.title.version)
        assert not Context().run(reads.current)
        assert reads.current()
    assert page.title.version > other_version
    assert reads.current()
    assert page.title.value == "local"
