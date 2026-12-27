"""How builds stored releases before `builds.release_declaration`, frozen for the migrations that convert them.

Do not change the results: a new database must convert old rows the way existing ones did.
"""

import re
from collections.abc import Iterable

from squid.core.builds.domain.compatibility import CompatibilityChoice
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims, ReleaseClaim
from squid.core.versions.domain import Edition, MinecraftVersion


def compatibility_from_legacy(
    spec: str | None,
    versions: Iterable[str],
    releases: Iterable[MinecraftVersion],
    *,
    reported_versions: Iterable[str] = (),
    preserve_declared: bool = False,
) -> BuildCompatibility:
    """Recover claims from a build's listed releases and the readable parts of its release text.

    Reports identify an edition without becoming claims. With `preserve_declared`, listed
    releases take precedence over a conflicting text range.
    """
    declared = tuple(versions)
    known = {value.split(" ", 1)[0] for value in (*declared, *reported_versions)}
    if spec:
        text = CompatibilityChoice.parse(spec.strip()).version
        prefix = text.split(" ", 1)[0].casefold()
        if prefix in {"java", "bedrock"}:
            known.add(prefix.title())
        elif re.match(r"^\d+\.\d+", text):
            known.add("Java")
        if preserve_declared:
            # Historical catalogue and record filters also recognized edition names
            # inside freeform text, such as "Java and Bedrock".
            known.update(name for name in ("Java", "Bedrock") if name.casefold() in text.casefold())
    groups: dict[Edition, list[ReleaseClaim]] = {}
    for edition in ("Java", "Bedrock"):
        if edition in known:
            groups[edition] = []
    catalogue = {str(v): v for v in sorted(releases, key=lambda v: v.sort_key)}
    if spec:
        choice = CompatibilityChoice.parse(spec.strip())
        if not choice.server_only:
            prefix = re.match(r"^(Java|Bedrock)\b\s*", choice.version, re.I)
            edition = "Bedrock" if prefix and prefix[1].casefold() == "bedrock" else "Java"
            body = choice.version[prefix.end() :] if prefix else choice.version
            for part in body.split(","):
                claim = _claim(edition, part.strip(), catalogue)
                if claim:
                    groups.setdefault(edition, []).append(claim)
    if not groups:
        groups["Java"] = []
    if preserve_declared:
        saved = set(declared)
        for edition, claims in groups.items():
            reconciled: list[ReleaseClaim] = []
            for item in claims:
                selected = item.select(edition, catalogue)
                if item.exclude and saved.intersection(selected):
                    # A concrete legacy declaration overrode an exclusion at this release.
                    reconciled.extend(
                        ReleaseClaim("exact", catalogue[name].number, exclude=True)
                        for name in selected
                        if name not in saved
                    )
                elif item.exclude or saved.issuperset(selected):
                    reconciled.append(item)
            groups[edition] = reconciled
    provisional = BuildCompatibility(tuple(EditionClaims(edition, tuple(claims)) for edition, claims in groups.items()))
    covered = set(provisional.resolve(catalogue.values()))
    for name in dict.fromkeys(declared):
        release = catalogue.get(name)
        if release and name not in covered:
            groups.setdefault(release.edition, []).append(ReleaseClaim("exact", release.number))
    return BuildCompatibility(tuple(EditionClaims(edition, tuple(claims)) for edition, claims in groups.items()))


def _claim(edition: Edition, part: str, catalogue: dict[str, MinecraftVersion]) -> ReleaseClaim | None:
    excluded = part.startswith("!")
    selection = part.removeprefix("!").strip()
    bounds = re.split(r"\s*[-~\uff5e\u2013\u2014]\s*", selection.removesuffix("+"))
    if not selection or len(bounds) > 2:
        return None

    def matches(bound: str) -> list[MinecraftVersion]:
        if re.fullmatch(r"\d+\.\d+", bound):
            return [v for v in catalogue.values() if v.edition == edition and v.number.startswith(f"{bound}.")]
        return [v for v in catalogue.values() if v.edition == edition and v.number.casefold() == bound.casefold()]

    starts, ends = matches(bounds[0]), matches(bounds[-1])
    if not starts or not ends:
        return None
    first, last = starts[0], ends[-1]
    if first.release_kind != last.release_kind or first.sort_key > last.sort_key:
        return None
    if selection.endswith("+"):
        return ReleaseClaim("from", first.number, exclude=excluded)
    if first != last or len(bounds) > 1:
        return ReleaseClaim("between", first.number, last.number, exclude=excluded)
    return ReleaseClaim("exact", first.number, exclude=excluded)
