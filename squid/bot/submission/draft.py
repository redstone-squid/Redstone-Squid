"""Contributions to the editable draft overview."""

from collections.abc import Callable, Iterable

import squid_ui as sl
import squid_ui.ext.discord as sd

checks = sl.ExtensionPoint[Callable[[], Iterable[sl.TextLike]]]("draft checks")
file_tools = sl.ExtensionPoint[Callable[[], Iterable[sd.ScreenNode]]]("draft file tools")
