"""Tell test doubles who they act for, as production services learn it when an application opens."""

from dataclasses import fields, is_dataclass

from squid.core.actors import ActingContext, Actor, current_acting_context


def acting() -> ActingContext:
    """The acting context the HTTP middleware or Discord ingress bound for this invocation."""
    context = current_acting_context.get()
    assert context is not None, "the test must run the double inside an invocation"
    return context


class ActorBound:
    """A double shared by every opened application that records or checks who called it.

    `FakeClient` sets `actor` when a screen opens an application for one. Otherwise the double
    acts for the bound invocation, as the API's per-request applications do.
    """

    actor: Actor | None = None

    def acting_actor(self) -> Actor:
        return self.actor if self.actor is not None else acting().effective


class FollowsOpener(ActorBound):
    """A real service shared by every opened application, acting for whoever last opened it.

    Each opened application would hold its own service; sharing one keeps a test's state in one place.
    """

    @property
    def _actor(self) -> Actor:
        return self.acting_actor()

    @_actor.setter
    def _actor(self, actor: Actor) -> None:
        self.actor = actor


def bind_actor(application: object, actor: Actor) -> None:
    """Point every `ActorBound` double in `application` at `actor`."""
    if not is_dataclass(application):
        return
    for field in fields(application):
        double = getattr(application, field.name, None)
        if isinstance(double, ActorBound):
            double.actor = actor
