"""Functions for parsing user input."""

import re


def parse_dimensions(dim_str: str) -> tuple[int | None, int | None, int | None]:
    """Read width x height with optional depth. A question mark means unknown."""
    parts = re.split(r"[xX\N{MULTIPLICATION SIGN}*]", dim_str)
    if len(parts) not in (2, 3):
        msg = "Enter width x height, optionally followed by x depth."
        raise ValueError(msg)
    try:
        dimensions = [None if part.strip() == "?" else int(part) for part in parts]
    except ValueError as error:
        msg = "Each dimension must be an integer or ?."
        raise ValueError(msg) from error
    return dimensions[0], dimensions[1], dimensions[2] if len(dimensions) == 3 else None


def format_dimensions(dims: tuple[int | None, ...]) -> str:
    """Join dimensions with x, displaying None as ?."""
    return " x ".join(str(i) if i is not None else "?" for i in dims)


def parse_hallway_dimensions(dim_str: str) -> tuple[int | None, int | None, int | None]:
    """Parse a door opening as width, height, and depth.

    None means unknown; -1 means not applicable for a width-only or height-only opening.

    Examples:
        "5x5x5" -> (5, 5, 5)
        "5x5" -> (5, 5, None)
        "5 wide" -> (5, -1, -1)
        "5 high" -> (-1, 5, -1)

    References:
        https://docs.google.com/document/d/1kDNXIvQ8uAMU5qRFXIk6nLxbVliIjcMu1MjHjLJrRH4/edit

    Returns:
        A tuple of the dimensions (width, height, depth).
    """
    if match := re.match(r"^(\d+)\s*(wide|high)$", dim_str):
        size, direction = match.groups()
        if direction == "wide":
            return int(size), -1, -1
        return -1, int(size), -1

    try:
        return parse_dimensions(dim_str)
    except ValueError as err:
        msg = "Invalid hallway size. Must be in the format 'width x height [x depth]' or '<width> wide' or '<height> high'"
        raise ValueError(msg) from err
