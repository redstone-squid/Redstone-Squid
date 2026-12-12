import pytest

from squid_reactivity import Reactive, state, transaction
from squid_reactivity.resources import resource
from squid_reactivity.subscriptions import Subscriptions


class Page(Reactive):
    revision = state(0)

    @resource
    async def title(self) -> str:
        return "old title"

    @resource
    async def subtitle(self) -> str:
        return "old subtitle"


async def test_direct_resource_subscribers_see_the_whole_commit() -> None:
    page = Page()
    await page.title
    await page.subtitle
    snapshots: list[tuple[int, str, str]] = []
    subscriptions = Subscriptions(lambda _: snapshots.append((page.revision, page.title.value, page.subtitle.value)))
    subscriptions.stage([page.title.address, page.subtitle.address])
    subscriptions.commit()

    with transaction():
        page.title.replace("draft")
        page.title.replace("new title")
        page.subtitle.replace("new subtitle")
        page.revision = 1
        assert snapshots == []

    assert snapshots == [(1, "new title", "new subtitle")] * 2
    subscriptions.close()


def test_immediate_replacement_notifies_but_rollback_does_not() -> None:
    page = Page()
    titles: list[str] = []
    unsubscribe = page.title.address.subscribe(lambda _: titles.append(page.title.value))
    page.title.replace("published")
    assert titles == ["published"]

    with pytest.raises(ValueError, match="abort"), transaction():
        page.title.replace("discarded")
        raise ValueError("abort")

    assert titles == ["published"]
    unsubscribe()
