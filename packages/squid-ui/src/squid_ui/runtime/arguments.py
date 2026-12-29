"""The arguments a component class declares with annotations."""

from annotationlib import Format, get_annotations
from collections.abc import Mapping
from dataclasses import KW_ONLY
from inspect import Parameter, Signature
from typing import Any, ClassVar, Self, get_origin

from squid_reactivity import Reactive, state


class Arguments:
    """What a component class takes, in place of a handwritten ``__init__``.

    Each argument is a state field that only the component's creator may assign, so whatever
    read it follows a change.
    """

    def __init__(self, parameters: Mapping[str, Parameter] | None = None) -> None:
        # A subclass may add positional arguments after its base's keyword-only ones.
        self._signature = Signature(sorted((parameters or {}).values(), key=lambda parameter: parameter.kind))

    def __contains__(self, name: str) -> bool:
        return name in self._signature.parameters

    def extended_by(self, cls: type[Reactive]) -> Self:
        """Add the arguments that a subclass annotates, and declare their fields on it.

        As in a dataclass, those after ``_: KW_ONLY`` are passed by name.
        """
        kind = Parameter.POSITIONAL_OR_KEYWORD
        parameters = dict(self._signature.parameters)
        for name, annotation in get_annotations(cls, format=Format.FORWARDREF).items():
            if annotation is KW_ONLY:
                kind = Parameter.KEYWORD_ONLY
                continue
            default = vars(cls).get(name, Parameter.empty)
            if ClassVar in (annotation, get_origin(annotation)) or hasattr(type(default), "__set_name__"):
                # State and other descriptors belong to the component.
                continue
            parameters[name] = Parameter(name, kind, default=default)
            field = state(opaque=True) if default is Parameter.empty else state(default, opaque=True)
            field.__set_name__(cls, name)
            setattr(cls, name, field)
        return type(self)(parameters)

    def bind(self, cls: type[Reactive], args: tuple[Any, ...], kwargs: Mapping[str, Any]) -> dict[str, object]:
        """Match a call to the arguments, filling in defaults."""
        try:
            bound = self._signature.bind(*args, **kwargs)
        except TypeError as error:
            message = f"{cls.__name__}(): {error}"
            raise TypeError(message) from None
        bound.apply_defaults()
        return bound.arguments

    @staticmethod
    def assign(component: Reactive, values: Mapping[str, object]) -> None:
        """Set arguments on behalf of the creator, which plain assignment refuses."""
        for name, value in values.items():
            Reactive.__setattr__(component, name, value)
