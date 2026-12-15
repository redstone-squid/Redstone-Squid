"""Portable guard admission: the built-in vocabulary and its ledger."""

import pytest

import squid_ui as ui
from squid_ui import testing
from squid_ui.interactions import guards
from squid_ui.interactions.guards import GuardDecision, GuardLedger, GuardScope


def _event(actor: str = "7") -> ui.PressEvent:
    """Guards answer verdicts, not interactions, so the responder must stay untouched."""
    return testing.press_event(actor=actor, responder=testing.UntouchedResponder())


def _ledger(clock: testing.ManualClock, action: str = "press") -> GuardLedger:
    return GuardLedger(now=clock).for_action(action)


async def _decision(guard: guards.Guard, event: ui.PressEvent, ledger: GuardLedger) -> GuardDecision:
    """Require a yes/no verdict from these fixtures; a challenge would need a frontend response."""
    decision = await guard.admit(event, ledger)
    assert isinstance(decision, GuardDecision), "this guard answers yes or no, never a question"
    return decision


async def test_cooldown_counts_per_actor_unless_scoped_to_the_root() -> None:
    clock = testing.ManualClock()
    ledger = _ledger(clock)
    per_actor = guards.cooldown(30)
    assert (await _decision(per_actor, _event("1"), ledger)).allowed
    assert (await _decision(per_actor, _event("2"), ledger)).allowed

    message_root_wide = guards.cooldown(30, per=GuardScope.MOUNT, key="shared")
    assert (await _decision(message_root_wide, _event("1"), ledger)).allowed
    assert not (await _decision(message_root_wide, _event("2"), ledger)).allowed


async def test_once_is_spent_per_actor_and_survives_the_whole_root() -> None:
    clock = testing.ManualClock()
    ledger = _ledger(clock)
    guard = guards.once()

    assert (await _decision(guard, _event("1"), ledger)).allowed
    assert not (await _decision(guard, _event("1"), ledger)).allowed
    assert (await _decision(guard, _event("2"), ledger)).allowed

    clock.advance(100_000)
    assert not (await _decision(guard, _event("1"), ledger)).allowed


async def test_rate_limit_admits_a_burst_then_reports_the_oldest_press_expiring() -> None:
    clock = testing.ManualClock()
    ledger = _ledger(clock)
    guard = guards.rate_limit(2, 60)

    assert (await _decision(guard, _event(), ledger)).allowed
    clock.advance(10)
    assert (await _decision(guard, _event(), ledger)).allowed
    denied = await _decision(guard, _event(), ledger)
    assert not denied.allowed
    assert denied.retry_after == pytest.approx(50)

    clock.advance(50)
    assert (await _decision(guard, _event(), ledger)).allowed


async def test_when_awaits_the_predicate_and_preserves_the_denial_reason() -> None:
    ledger = _ledger(testing.ManualClock())

    async def never(event: ui.ActionEvent) -> bool:
        del event
        return False

    verdict = await _decision(guards.when(never), _event(), ledger)
    assert not verdict.allowed
    assert verdict.reason is None
    assert (await _decision(guards.when(never, reason="Mods only."), _event(), ledger)).reason == "Mods only."
