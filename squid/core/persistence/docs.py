"""Extract attribute docstrings for SQLAlchemy column comments.

Python does not attach bare string literals following an attribute assignment to
anything at runtime (unlike class/function docstrings), so we recover them by
parsing the class's own source with `ast`.
"""

import ast
import inspect
import textwrap
from itertools import pairwise
from typing import Any


def extract_attribute_docstrings(cls: type[Any]) -> dict[str, str]:
    """Return docstrings following annotated attributes declared directly in `cls`.

    Ignore inherited attributes and nested statements. Return an empty mapping
    when the class source is unavailable.
    """
    try:
        source = inspect.getsource(cls)
    except OSError, TypeError:
        return {}

    tree = ast.parse(textwrap.dedent(source))
    class_def = tree.body[0]
    if not isinstance(class_def, ast.ClassDef):
        return {}

    docstrings = {}
    for declaration, following in pairwise(class_def.body):
        if not isinstance(declaration, ast.AnnAssign) or not isinstance(declaration.target, ast.Name):
            continue
        if isinstance(following, ast.Expr) and isinstance(following.value, ast.Constant):
            value = following.value.value
            if isinstance(value, str):
                docstrings[declaration.target.id] = inspect.cleandoc(value)
    return docstrings
