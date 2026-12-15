"""Named palette selection."""

import squid_ui as ui
from squid_ui import Palette, PaletteRegistry
from squid_ui.planning.structure import resolve_accent


def test_registry_copies_its_input_and_resolves_the_default() -> None:
    original = Palette(brand=0x111111)
    source = {"first": original}
    registry = PaletteRegistry(source, default="first")

    source["first"] = Palette(brand=0x222222)

    assert registry.resolve() is original


def test_custom_roles_resolve_overrides_fallbacks_and_explicit_absence() -> None:
    pending = ui.Role("build.pending", base=ui.Tone.WARNING, marker="⏳ ")
    overrides: dict[str, int | None] = {pending.name: 0x123456}
    palette = ui.Palette(warning=0x654321, roles=overrides)
    overrides[pending.name] = 0

    assert resolve_accent(pending, palette) == 0x123456
    assert ui.Palette(warning=0x654321).tone(pending) == 0x654321
    assert ui.Palette(roles={pending.name: None}).tone(pending) is None
    assert ui.Palette(roles={pending.name: 0}).tone(pending) == 0
