import ast
import sys
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from pytest_archon import archrule

from scripts.squid_ui_release import DISTRIBUTIONS
from tests.support.source_tree import source_nodes, source_tree

# Production Python roots shared by the syntax checks below. Individual rules may narrow this scope.
SCAN_ROOTS = (Path("squid"), *(Path("packages") / name / "src" for name in DISTRIBUTIONS))

COMPILER_PASS_ROOT = Path("packages/squid-ui/src/squid_ui/planning")

FRAMEWORK_DISTRIBUTIONS = {
    "babel": "babel",
    "fluent": "fluent-syntax",
    "fluent_compiler": "fluent-compiler",
    "anyio": "anyio",
    "asyncpg": "asyncpg",
    "discord": "discord-py",
    "loro": "loro",
    "packaging": "packaging",
    "pycrdt": "pycrdt",
    "slack_sdk": "slack-sdk",
    **{module.replace("/", "."): name for name, module in DISTRIBUTIONS.items()},
}

FRAMEWORK_VERSION = "0.1.0a1"
FRAMEWORK_CLASSIFIERS = [
    "Development Status :: 3 - Alpha",
    "Operating System :: OS Independent",
    "Programming Language :: Python :: 3 :: Only",
    "Programming Language :: Python :: 3.14",
    "Typing :: Typed",
]
FRAMEWORK_URLS = {
    "Changelog": "https://github.com/redstone-squid/Redstone-Squid/blob/master/CHANGELOG.md",
    "Documentation": "https://redstone-squid.github.io/Redstone-Squid/squid-ui/",
    "Issues": "https://github.com/redstone-squid/Redstone-Squid/issues",
    "Repository": "https://github.com/redstone-squid/Redstone-Squid",
}
# squid-reactivity is usable without the UI packages, so it links to its own reference page.
FRAMEWORK_DOCUMENTATION = {
    "squid-reactivity": "https://redstone-squid.github.io/Redstone-Squid/reference/squid-reactivity/",
}


def _scanned_files(roots: tuple[Path, ...] = SCAN_ROOTS) -> list[Path]:
    return [path for root in roots for path in root.rglob("*.py")]


def _import_distribution(module: str) -> str | None:
    """Resolve the owning distribution, including extensions under a shared parent."""
    for prefix in sorted(FRAMEWORK_DISTRIBUTIONS, key=len, reverse=True):
        if module == prefix or module.startswith(f"{prefix}."):
            return FRAMEWORK_DISTRIBUTIONS[prefix]
    return None


def _dependency_name(requirement: str) -> str:
    return Requirement(requirement).name.replace("_", "-").lower()


def test_background_tasks_use_owned_anyio_task_groups() -> None:
    """Reject asyncio task creation in framework packages. Application code is outside this scan."""
    banned = {"TaskGroup", "create_task", "ensure_future"}
    violations: list[str] = []
    for path in _scanned_files(SCAN_ROOTS[1:]):
        tree = source_tree(path)
        asyncio_aliases = {
            alias.asname or alias.name
            for node in tree.body
            if isinstance(node, ast.Import)
            for alias in node.names
            if alias.name == "asyncio"
        }
        direct_aliases = {
            alias.asname or alias.name
            for node in tree.body
            if isinstance(node, ast.ImportFrom) and node.module == "asyncio"
            for alias in node.names
            if alias.name in banned
        }
        for node in source_nodes(tree):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Name) and node.func.id in direct_aliases:
                violations.append(f"{path}:{node.lineno}: {node.func.id}")
            elif (
                isinstance(node.func, ast.Attribute)
                and node.func.attr in banned
                and (
                    node.func.attr != "TaskGroup"
                    or (isinstance(node.func.value, ast.Name) and node.func.value.id in asyncio_aliases)
                )
            ):
                violations.append(f"{path}:{node.lineno}: {node.func.attr}")

    assert violations == [], f"use anyio.create_task_group() with an explicit owner: {violations}"


def test_framework_runtime_imports_are_declared_in_package_metadata() -> None:
    """Imports listed in FRAMEWORK_DISTRIBUTIONS need a direct dependency or a named extra."""
    violations: list[tuple[str, str]] = []
    for package in sorted(Path("packages").iterdir()):
        metadata_path = package / "pyproject.toml"
        source = package / "src"
        if not metadata_path.exists() or not source.exists():
            continue
        project = tomllib.loads(metadata_path.read_text(encoding="utf-8"))["project"]
        declared = {_dependency_name(value) for value in project.get("dependencies", ())}
        declared.update(
            _dependency_name(value) for values in project.get("optional-dependencies", {}).values() for value in values
        )
        own_distribution = project["name"]
        for path in source.rglob("*.py"):
            for node in source_nodes(source_tree(path)):
                if isinstance(node, ast.Import):
                    modules = (alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module is not None:
                    modules = (f"{node.module}.{alias.name}" for alias in node.names)
                else:
                    continue
                for module in modules:
                    distribution = _import_distribution(module)
                    if distribution is not None and distribution not in {own_distribution, *declared}:
                        violations.append((str(path), distribution))

    assert violations == []


def test_framework_distributions_share_publishable_alpha_metadata() -> None:
    """Every independently built member carries the same public release contract."""
    root_license = Path("LICENSE").read_text(encoding="utf-8")
    found: set[str] = set()
    for package in sorted(Path("packages").iterdir()):
        metadata_path = package / "pyproject.toml"
        if not metadata_path.exists():
            continue
        project = tomllib.loads(metadata_path.read_text(encoding="utf-8"))["project"]
        name = project["name"]
        found.add(name)
        assert project["version"] == FRAMEWORK_VERSION
        assert project["requires-python"] == ">=3.14"
        assert project["readme"] == "README.md"
        assert project["license"] == "MIT"
        assert project["license-files"] == ["LICENSE"]
        assert project["authors"] == [{"name": "Redstone Squid contributors"}]
        assert project["classifiers"] == FRAMEWORK_CLASSIFIERS
        documentation = FRAMEWORK_DOCUMENTATION.get(name, FRAMEWORK_URLS["Documentation"])
        assert project["urls"] == FRAMEWORK_URLS | {"Documentation": documentation}
        assert (package / "README.md").is_file()
        assert (package / "LICENSE").read_text(encoding="utf-8") == root_license
        metadata = tomllib.loads(metadata_path.read_text(encoding="utf-8"))
        module = (
            metadata.get("tool", {}).get("uv", {}).get("build-backend", {}).get("module-name", name.replace("-", "_"))
        )
        assert module.replace(".", "/") == DISTRIBUTIONS[name]
        assert (package / "src" / DISTRIBUTIONS[name] / "py.typed").is_file()

        requirements = list(project.get("dependencies", ()))
        requirements.extend(
            requirement for extra in project.get("optional-dependencies", {}).values() for requirement in extra
        )
        for raw_requirement in requirements:
            requirement = Requirement(raw_requirement)
            if requirement.name in DISTRIBUTIONS:
                assert str(requirement.specifier) == f"=={FRAMEWORK_VERSION}"

    assert found == DISTRIBUTIONS.keys()


def test_generic_planning_modules_do_not_depend_on_the_discord_backend() -> None:
    """The public target seam must not acquire Discord's IR or layout solver types."""
    generic = tuple(COMPILER_PASS_ROOT / name for name in ("planner.py", "target.py"))
    # The core squid_ui.target_types is portable vocabulary; Discord's markers live under ext.discord.
    blocked_modules = ("squid_ui.ext.discord",)
    violations: list[tuple[Path, int, str]] = []
    for path in generic:
        for node in source_nodes(source_tree(path)):
            if isinstance(node, ast.Import):
                imported = (alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                imported = (node.module,)
            else:
                continue
            violations.extend(
                (path, node.lineno, module)
                for module in imported
                if any(module == blocked or module.startswith(f"{blocked}.") for blocked in blocked_modules)
            )

    assert violations == []


def test_layouts_package_stays_standalone() -> None:
    """The UI framework package must remain publishable: no host-project or adapter imports."""
    (
        archrule("squid-ui stays independent from the host application")
        .match("squid_ui*")
        .exclude("squid_ui.ext*")
        .should_not_import("squid")
        .should_not_import("squid.*")
        .should_not_import("sqlalchemy*")
        .should_not_import("fastapi*")
        .should_not_import("litestar*")
        .should_not_import("nucleation*")
        .should_not_import("squid_ui.ext.discord*")
        .should_not_import("squid_ui.ext.slack*")
        .should_not_import("squid_ui.ext.html*")
        .should_not_import("squid_ui_widgets*")
        .check("squid_ui", only_direct_imports=True)
    )


def test_discord_package_stays_a_leaf() -> None:
    """Keep Discord adapter imports independent of the host application and its frameworks."""
    (
        archrule("squid-ui-discord depends on the engine, not on the host")
        .match("squid_ui.ext.discord*")
        .should_not_import("squid")
        .should_not_import("squid.*")
        .should_not_import("sqlalchemy*")
        .should_not_import("fastapi*")
        .should_not_import("litestar*")
        .should_not_import("nucleation*")
        .check("squid_ui.ext.discord", only_direct_imports=True)
    )


def test_slack_package_stays_a_leaf() -> None:
    """The Slack SDK renderer depends on the engine, never a host or sibling adapter."""
    (
        archrule("squid-ui-slack depends on the engine, not on runtimes or the host")
        .match("squid_ui.ext.slack*")
        .should_not_import("squid")
        .should_not_import("squid.*")
        .should_not_import("squid_ui.ext.discord*")
        .should_not_import("squid_ui_widgets*")
        .should_not_import("squid_storage*")
        .should_not_import("anyio*")
        .check("squid_ui.ext.slack", only_direct_imports=True)
    )


def test_reactive_package_has_no_hard_dependencies() -> None:
    """The extracted runtime may import only itself and Python's standard library."""
    allowed = sys.stdlib_module_names | {"squid_reactivity"}
    violations: list[tuple[Path, int, str]] = []
    for path in Path("packages/squid-reactivity/src").rglob("*.py"):
        for node in source_nodes(source_tree(path)):
            if isinstance(node, ast.Import):
                imported = ((node.lineno, alias.name) for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                imported = ((node.lineno, node.module),)
            else:
                continue
            violations.extend(
                (path, line, module) for line, module in imported if module.partition(".")[0] not in allowed
            )

    assert violations == []


def test_patterns_package_is_transport_free() -> None:
    """Keep widget state machines independent of the host, transport, and storage runtimes."""
    (
        archrule("squid-ui-widgets is frontend-neutral")
        .match("squid_ui_widgets*")
        .should_not_import("discord*")
        .should_not_import("anyio*")
        .should_not_import("squid_ui.ext.discord*")
        .should_not_import("squid_storage*")
        .should_not_import("squid")
        .should_not_import("squid.*")
        .check("squid_ui_widgets", only_direct_imports=True)
    )


def test_only_the_bot_transport_uses_the_ui_packages() -> None:
    """Presentation is `squid.bot`'s business; deferred text lives in squid-i18n."""
    violations: list[str] = []
    for path in Path("squid").rglob("*.py"):
        if path.parts[:2] == ("squid", "bot"):
            continue
        for node in source_nodes(source_tree(path)):
            if isinstance(node, ast.Import):
                imports = (alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                imports = (node.module,)
            else:
                continue
            violations.extend(
                f"{path}:{node.lineno}: {imported}" for imported in imports if imported.startswith("squid_ui")
            )

    assert violations == []


def test_core_features_are_independent_of_process_entry_points() -> None:
    (
        archrule("shared features stay independent of the processes that run them")
        .match("squid.core*")
        .should_not_import("squid.api*")
        .should_not_import("squid.bot*")
        .should_not_import("squid.worker*")
        .should_not_import("squid.bootstrap*")
        .should_not_import("squid.runtime")
        .check("squid", only_direct_imports=True)
    )


def test_builds_do_not_depend_on_records() -> None:
    (
        archrule("records compute from builds, so builds never read records")
        .match("squid.core.builds*")
        .should_not_import("squid.core.records*")
        .check("squid", only_direct_imports=True)
    )


def test_migration_revisions_only_import_frozen_sql_entities() -> None:
    registry = "squid.core.persistence.alembic_entities"
    violations: list[str] = []
    for path in sorted(Path("squid/core/persistence/migrations/versions").glob("*.py")):
        for node in source_nodes(source_tree(path)):
            if isinstance(node, ast.ImportFrom) and node.module == registry:
                forbidden = [alias.name for alias in node.names if alias.name != "alembic_util_entities"]
            elif isinstance(node, ast.Import):
                forbidden = [alias.name for alias in node.names if alias.name == registry]
            elif isinstance(node, ast.ImportFrom) and node.module == "squid.core.persistence":
                forbidden = [alias.name for alias in node.names if alias.name == "alembic_entities"]
            else:
                continue
            if forbidden:
                violations.append(f"{path}:{node.lineno}: {', '.join(forbidden)}")

    assert not violations, "Embed SQL in the revision instead of importing the live registry:\n" + "\n".join(violations)


def test_domain_layers_are_framework_and_persistence_independent() -> None:
    (
        archrule("domain layers stay independent from frameworks and outer layers")
        .match("squid.core.*.domain*")
        .should_not_import("sqlalchemy*")
        .should_not_import("discord*")
        .should_not_import("fastapi*")
        .should_not_import("litestar*")
        .should_not_import("nucleation*")
        .should_not_import("opentelemetry*")
        .should_not_import("squid.core.*.application*")
        .should_not_import("squid.core.*.infrastructure*")
        .check("squid", only_direct_imports=True)
    )


def test_application_layers_are_framework_and_infrastructure_independent() -> None:
    (
        archrule("application layers depend on ports rather than adapters")
        .match("squid.core.*.application*")
        .should_not_import("sqlalchemy*")
        .should_not_import("discord*")
        .should_not_import("fastapi*")
        .should_not_import("litestar*")
        .should_not_import("nucleation*")
        .should_not_import("opentelemetry*")
        .should_not_import("squid.core.*.infrastructure*")
        .check("squid", only_direct_imports=True)
    )


def test_transports_do_not_import_persistence_adapters() -> None:
    for transport in ("squid.bot*", "squid.api*"):
        (
            archrule("transports invoke application services")
            .match(transport)
            .should_not_import("sqlalchemy*")
            .should_not_import("nucleation*")
            .should_not_import("squid.core.persistence*")
            .should_not_import("squid.core.*.infrastructure*")
            .check("squid", only_direct_imports=True)
        )
