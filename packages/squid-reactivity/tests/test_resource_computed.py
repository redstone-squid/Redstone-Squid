import pytest

from squid_reactivity import Reactive, computed, state, transaction
from squid_reactivity.resources import Failed, Pending, Ready, resource


class Report(Reactive):
    divisor: int = state(0)

    @computed
    def quotient(self) -> int:
        return 12 // self.divisor

    @computed
    def label(self) -> str:
        return str(self.quotient)

    @resource
    async def result(self) -> str:
        return self.label


async def test_failed_computed_keeps_inputs_after_commit() -> None:
    report = Report()
    with transaction():
        status = await report.result.resolve()
        assert isinstance(status, Failed)
        assert isinstance(status.error, ZeroDivisionError)

    assert report.result.status is status
    report.divisor = 3
    assert report.result.pending
    assert await report.result == "4"


async def test_validation_leaves_the_error_for_the_loader() -> None:
    report = Report()
    report.divisor = 2
    assert await report.result == "6"

    report.divisor = 0
    assert report.result.status == Pending(Ready("6"))
    with pytest.raises(ZeroDivisionError):
        await report.result
    assert report.result.latest_ready == Ready("6")

    report.divisor = 4
    assert await report.result == "3"


async def test_invalid_replacement_baseline_aborts_the_whole_transaction() -> None:
    report = Report()
    report.divisor = 2
    assert await report.result == "6"
    with pytest.raises(ZeroDivisionError), transaction():
        report.divisor = 0
        report.result.replace("unknown")
    assert report.divisor == 2
    assert report.result.status == Ready("6")
    report.divisor = 6
    assert await report.result == "2"


async def test_pending_async_input_retries_through_a_synchronous_computed() -> None:
    class Model(Reactive):
        number: int = state(1)

        @computed
        async def loaded(self) -> int:
            return self.number

        @computed
        def doubled(self) -> int:
            return self.loaded * 2

        @resource
        async def result(self) -> int:
            return self.doubled

    model = Model()
    assert await model.result == 2
    model.number = 2
    assert await model.result == 4
