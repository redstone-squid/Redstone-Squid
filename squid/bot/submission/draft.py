"""Contributions to the editable draft overview."""

from collections.abc import Callable, Iterable

import squid_ui as ui
from squid_ui.ext.discord import ScreenNode

checks = ui.ExtensionPoint[Callable[[], Iterable[ui.TextLike]]]("draft checks")
file_tools = ui.ExtensionPoint[Callable[[], Iterable[ScreenNode]]]("draft file tools")
