"""Reverse committed cell and participant changes in one fresh transaction."""

from collections.abc import Callable
from dataclasses import dataclass, field, replace

from squid_reactivity._errors import ReactiveConflictError
from squid_reactivity.transactions._context import TransactionContext
from squid_reactivity.transactions._results import (
    ChangeToken,
    ConditionalCellPatch,
    ConflictDetail,
    HistoryLease,
    RetainsHistory,
    TransactionCommit,
    TransactionContribution,
)
from squid_reactivity.transactions._scope import apply_conditional_patches, fresh_transaction


@dataclass(slots=True)
class _ParticipantLeases:
    leases: list[HistoryLease] = field(default_factory=list)

    def release(self) -> None:
        while self.leases:
            self.leases.pop().release()


@dataclass(frozen=True, slots=True)
class ReversalPlan:
    """The conditional inverse of a commit. Retain it while it is available for use."""

    cells: tuple[ConditionalCellPatch, ...]
    participants: tuple[TransactionContribution, ...] = ()

    @classmethod
    def from_commit(cls, commit: TransactionCommit) -> ReversalPlan:
        return cls(commit.patches.inverse(), commit.participant_changes)

    def retain(self) -> HistoryLease:
        """Keep participant resources alive until the returned lease is released."""
        retained = _ParticipantLeases()
        try:
            for change in self.participants:
                if isinstance(change.token, RetainsHistory):
                    retained.leases.append(change.token.retain())
        except BaseException:
            retained.release()
            raise
        return retained

    def apply(
        self,
        *,
        transaction_context: TransactionContext,
        after_commit: Callable[[ReversalResult], None] | None = None,
    ) -> ReversalResult:
        """Publish the inverse atomically or raise on conflict.

        Use after_commit to update retained plans before change listeners run.
        """
        result: ReversalResult | None = None

        def committed(commit: TransactionCommit) -> None:
            nonlocal result
            result = ReversalResult.from_commit(self, commit)
            if after_commit is not None:
                after_commit(result)

        with fresh_transaction(transaction_context=transaction_context) as tx:
            planned: list[tuple[ChangeToken, object]] = []
            for change in self.participants:
                inverse = change.token.plan_inverse()
                if isinstance(inverse, ConflictDetail):
                    raise ReactiveConflictError(inverse, f"{change.participant_id} cannot be inverted safely")
                planned.append((change.token, inverse))
            apply_conditional_patches(self.cells)
            for token, inverse in planned:
                token.stage_inverse(inverse)
            tx.after_commit(committed)
        assert result is not None
        return result


@dataclass(frozen=True, slots=True)
class ReversalResult:
    """The committed reversal and the inverse of what it actually wrote."""

    commit: TransactionCommit
    inverse: ReversalPlan
    _restored: dict[tuple[str, int], int]

    @classmethod
    def from_commit(cls, plan: ReversalPlan, commit: TransactionCommit) -> ReversalResult:
        # A participant may write the same cell again. Only a single write
        # can be identified with the historical value restored by the patch.
        installed = {
            patch.target.identity: patch.after_version
            for patch in commit.patches
            if patch.after_version == patch.before_version + 1 and patch.reversible
        }
        restored = {
            (patch.target.identity, patch.restored_version): installed[patch.target.identity]
            for patch in plan.cells
            if patch.restored_version is not None and patch.target.identity in installed
        }
        return cls(commit, ReversalPlan.from_commit(commit), restored)

    def rebase(self, plan: ReversalPlan) -> ReversalPlan:
        """Follow restored versions in another plan retained by the same history."""
        if not self._restored:
            return plan
        cells = tuple(
            replace(patch, expected_version=version)
            if (version := self._restored.get((patch.target.identity, patch.expected_version))) is not None
            else patch
            for patch in plan.cells
        )
        return replace(plan, cells=cells)
