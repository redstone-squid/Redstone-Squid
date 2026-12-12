"""Loads that see staged inputs belong to the transaction that staged them."""

import asyncio
from contextvars import Context

import anyio
import pytest

from squid_reactivity import (
    Reactive,
    ReactiveConflictError,
    computed,
    state,
    transaction,
)
from squid_reactivity.resources import Pending, Ready, resource
from squid_reactivity.transactions import (
    relaxed_read,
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
