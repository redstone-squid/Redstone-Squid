import ast
import subprocess
import sys
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from pytest_archon import archrule

from tests.support.source_tree import source_nodes, source_tree

# Production Python roots shared by the syntax checks below. Individual rules may narrow this scope.
SCAN_ROOTS = (
    Path("squid"),
    Path("packages/squid-reactivity/src"),
    Path("packages/squid-i18n/src"),
    Path("packages/squid-ui/src"),
    Path("packages/squid-ui-discord/src"),
    Path("packages/squid-ui-slack/src"),
    Path("packages/squid-ui-html/src"),
    Path("packages/squid-ui-widgets/src"),
    Path("packages/squid-replication/src"),
    Path("packages/squid-storage/src"),
)

COMPILER_PASS_ROOT = Path("packages/squid-ui/src/squid_ui/planning")

FRAMEWORK_DISTRIBUTIONS = {
    "babel": "babel",
    "fluent": "fluent-syntax",
    "fluent_compiler": "fluent-compiler",
    "squid_i18n": "squid-i18n",
    "anyio": "anyio",
    "asyncpg": "asyncpg",
    "discord": "discord-py",
    "loro": "loro",
    "packaging": "packaging",
    "pycrdt": "pycrdt",
    "slack_sdk": "slack-sdk",
    "squid_reactivity": "squid-reactivity",
    "squid_replication": "squid-replication",
    "squid_storage": "squid-storage",
    "squid_ui": "squid-ui",
    "squid_ui.ext.discord": "squid-ui-discord",
    "squid_ui.ext.slack": "squid-ui-slack",
    "squid_ui.ext.html": "squid-ui-html",
    "squid_ui_widgets": "squid-ui-widgets",
}

FRAMEWORK_VERSION = "0.1.0a1"
FRAMEWORK_PACKAGE_NAMES = frozenset(
    {
        "squid-i18n",
        "squid-reactivity",
        "squid-replication",
        "squid-storage",
        "squid-ui",
        "squid-ui-discord",
        "squid-ui-slack",
        "squid-ui-html",
        "squid-ui-widgets",
    }
)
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


def test_process_entry_points_use_concrete_runtime_constructors() -> None:
    """Production startup may not inject an arbitrary service factory into bootstrap."""
    expected_runtimes = {
        Path("squid/bot/app.py"): ("_run_bot", "create_bot_runtime"),
        Path("squid/worker/app.py"): ("_run_worker", "create_worker_runtime"),
    }
    for path, (function_name, constructor_name) in expected_runtimes.items():
        tree = source_tree(path)
        bootstrap_imports = {
            alias.name
            for node in tree.body
            if isinstance(node, ast.ImportFrom) and node.module == "squid.bootstrap"
            for alias in node.names
        }
        assert bootstrap_imports == {constructor_name}
        function = next(
            node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == function_name
        )
        runtime_contexts = [
            item.context_expr
            for node in ast.walk(function)
            if isinstance(node, ast.AsyncWith)
            for item in node.items
            if isinstance(item.optional_vars, ast.Name) and item.optional_vars.id == "runtime"
        ]
        assert len(runtime_contexts) == 1
        runtime_call = runtime_contexts[0]
        assert isinstance(runtime_call, ast.Call)
        assert isinstance(runtime_call.func, ast.Name)
        assert runtime_call.func.id == constructor_name
        assert len(runtime_call.args) == 1
        assert ast.unparse(runtime_call.args[0]) == "config.runtime"
        assert runtime_call.keywords == []

    api_tree = source_tree(Path("squid/api/app.py"))
    assert {
        alias.name
        for node in api_tree.body
        if isinstance(node, ast.ImportFrom) and node.module == "squid.bootstrap"
        for alias in node.names
    } == {"create_api_runtime"}
    api_factory = next(
        node for node in api_tree.body if isinstance(node, ast.FunctionDef) and node.name == "create_api_app"
    )
    assert isinstance(api_factory.args.defaults[0], ast.Name)
    assert api_factory.args.defaults[0].id == "create_api_runtime"

    production_calls = [
        call
        for owner in api_tree.body
        if not isinstance(owner, ast.FunctionDef) or owner.name != "create_api_app"
        for call in ast.walk(owner)
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "create_api_app"
    ]
    assert len(production_calls) == 1
    assert all(call.args == [] for call in production_calls)
    assert all({keyword.arg for keyword in call.keywords} <= {"config"} for call in production_calls)


def test_submission_domain_does_not_import_pydantic() -> None:
    """Manifest policy stays independent of application command and transport schemas."""
    violations = [
        f"{path}:{node.lineno}"
        for path in Path("squid/core/submissions/domain").rglob("*.py")
        for node in source_nodes(source_tree(path))
        if (isinstance(node, ast.Import) and any(alias.name == "pydantic" for alias in node.names))
        or (isinstance(node, ast.ImportFrom) and node.module == "pydantic")
    ]

    assert violations == []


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
        assert (package / "src" / module.replace(".", "/") / "py.typed").is_file()

        requirements = list(project.get("dependencies", ()))
        requirements.extend(
            requirement for extra in project.get("optional-dependencies", {}).values() for requirement in extra
        )
        for raw_requirement in requirements:
            requirement = Requirement(raw_requirement)
            if requirement.name in FRAMEWORK_PACKAGE_NAMES:
                assert str(requirement.specifier) == f"=={FRAMEWORK_VERSION}"

    assert found == FRAMEWORK_PACKAGE_NAMES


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


def test_private_names_do_not_cross_distribution_boundaries() -> None:
    """Reject leading-underscore names imported from sibling distributions.

    Modules within one distribution may share private names. Sibling packages use public
    exports, including the supported exports in `squid_reactivity.internals`.
    """
    violations: list[tuple[str, int, str]] = []
    for root in SCAN_ROOTS:
        if root == Path("squid"):
            continue
        own = root.parent.name
        for path in root.rglob("*.py"):
            for node in source_nodes(source_tree(path)):
                if not isinstance(node, ast.ImportFrom) or node.module is None or node.level:
                    continue
                source = _import_distribution(node.module)
                if source is None or source == own:
                    continue
                violations.extend(
                    (str(path), node.lineno, f"{node.module}.{alias.name}")
                    for alias in node.names
                    if alias.name.startswith("_")
                )

    assert violations == []


def test_application_does_not_import_reactivity_internals() -> None:
    """Keep `squid_reactivity.internals` for the framework packages that integrate with storage.

    The application builds on the public API. A need for an internal name there means the
    public API is missing something.
    """
    violations = [
        (str(path), node.lineno)
        for path in Path("squid").rglob("*.py")
        for node in source_nodes(source_tree(path))
        if isinstance(node, ast.ImportFrom) and node.module == "squid_reactivity.internals"
    ]

    assert violations == []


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


def test_tr_is_the_only_direct_translation_entry_point() -> None:
    """Translation spelling stays uniform across the application and UI packages."""
    retired = {"_", "t", "translate", "ntranslate", "L"}
    violations = [
        f"{path}:{node.lineno}: {node.func.id}"
        for path in _scanned_files()
        for node in source_nodes(source_tree(path))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in retired
    ]

    assert violations == []


def test_static_layout_rendering_stays_behind_the_host_wrapper() -> None:
    violations: list[str] = []
    for path in Path("squid").rglob("*.py"):
        if path == Path("squid/bot/ui.py"):
            continue
        tree = source_tree(path)
        aliases: dict[str, str] = {}
        for node in source_nodes(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    aliases[alias.asname or alias.name] = alias.name
            elif isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
        for node in source_nodes(tree):
            if not isinstance(node, ast.Call):
                continue
            parts: list[str] = []
            target = node.func
            while isinstance(target, ast.Attribute):
                parts.append(target.attr)
                target = target.value
            if not isinstance(target, ast.Name):
                continue
            resolved = ".".join((aliases.get(target.id, target.id), *reversed(parts)))
            # Resolve the spelling used at the call site through its import alias.
            # This checks the public facade paths, not the function's defining module.
            if resolved in {"squid_ui.ext.discord.render_message", "squid_ui.ext.discord.render_static"}:
                violations.append(f"{path}:{node.lineno}")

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


def test_persistence_imports_no_feature_package() -> None:
    # The model registry collects every table for metadata, and migrations replay old feature code.
    features = [
        f"squid.core.{package.name}*"
        for package in Path("squid/core").iterdir()
        if (package / "__init__.py").exists() and package.name != "persistence"
    ]
    (
        archrule("persistence holds what every feature shares; the composition root assembles repositories")
        .match("squid.core.persistence*")
        .exclude("squid.core.persistence.model_registry")
        .exclude("squid.core.persistence.migrations*")
        .should_not_import(*features)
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


def test_exception_model_imports_no_transport() -> None:
    (
        archrule("application exceptions stay independent from transport adapters")
        .match("squid.core.errors")
        .should_not_import("discord*")
        .should_not_import("fastapi*")
        .should_not_import("litestar*")
        .should_not_import("squid.bot*")
        .check("squid", only_direct_imports=True)
    )


def test_i18n_core_imports_no_transport() -> None:
    (
        archrule("translation lookup stays independent from transport adapters")
        .match("squid.core.i18n")
        .should_not_import("discord*")
        .should_not_import("fastapi*")
        .should_not_import("litestar*")
        .should_not_import("squid.bot*")
        .should_not_import("squid.api*")
        .check("squid", only_direct_imports=True)
    )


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


def test_production_modules_do_not_import_fuzz_engines() -> None:
    """Keep generators, native instrumentation, and their runtime costs test-only."""
    fuzz_packages = ("atheris", "hypothesis", "schemathesis")
    violations: list[tuple[Path, int, str]] = []
    for path in _scanned_files():
        for node in source_nodes(source_tree(path)):
            if isinstance(node, ast.Import):
                violations.extend(
                    (path, node.lineno, alias.name) for alias in node.names if alias.name.startswith(fuzz_packages)
                )
            elif isinstance(node, ast.ImportFrom) and node.module and node.module.startswith(fuzz_packages):
                violations.append((path, node.lineno, node.module))

    assert violations == []


# The adapter modules are allowed to name the engine; everything else must not, including via
# a string handed to importlib, which an import-graph rule would not see.
ENGINE_REFERENCE_ALLOWLIST = frozenset(
    {
        Path("squid/core/schematics/infrastructure/capability.py"),
        Path("squid/core/schematics/infrastructure/nucleation_adapter.py"),
        Path("squid/core/schematics/infrastructure/worker_main.py"),
    }
)


def test_no_module_outside_the_adapter_names_the_native_engine() -> None:
    violations: list[tuple[Path, int, str]] = []
    for path in _scanned_files():
        if path in ENGINE_REFERENCE_ALLOWLIST:
            continue
        for node in source_nodes(source_tree(path)):
            if isinstance(node, ast.Import):
                violations.extend(
                    (path, node.lineno, alias.name)
                    for alias in node.names
                    if alias.name == "nucleation" or alias.name.startswith("nucleation.")
                )
            elif isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("nucleation"):
                violations.append((path, node.lineno, node.module))
            elif (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and (node.value == "nucleation" or node.value.startswith("nucleation."))
            ):
                violations.append((path, node.lineno, f"string {node.value!r}"))

    assert violations == []


ENVIRONMENT_ALLOWLIST = frozenset(
    {
        # Settings are read from the environment here and nowhere else.
        Path("squid/config.py"),
        # Only forwards interpreter search paths to a sanitized subprocess environment.
        Path("squid/core/door_ranges/infrastructure/analyzer.py"),
        # Passes the worker's environment on to the native video helper with thread limits
        # added; it reads no setting from it.
        Path("squid/core/schematics/infrastructure/nucleation_adapter.py"),
    }
)


def test_application_modules_do_not_read_process_environment_directly() -> None:
    violations: list[tuple[Path, int, str]] = []
    for path in _scanned_files():
        if path in ENVIRONMENT_ALLOWLIST:
            continue
        for node in source_nodes(source_tree(path)):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os":
                if node.attr in {"environ", "getenv"}:
                    violations.append((path, node.lineno, f"os.{node.attr}"))
            elif (isinstance(node, ast.Import) and any(alias.name == "dotenv" for alias in node.names)) or (
                isinstance(node, ast.ImportFrom) and node.module == "dotenv"
            ):
                violations.append((path, node.lineno, "dotenv import"))

    assert violations == []


def test_logging_calls_keep_message_templates_stable() -> None:
    """Keep log messages lazily formatted so aggregators can group by template."""
    violations: list[tuple[Path, int]] = []
    log_methods = {"debug", "info", "warning", "error", "exception", "critical", "log"}
    for path in _scanned_files():
        for node in source_nodes(source_tree(path)):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if node.func.attr not in log_methods:
                continue
            message_index = 1 if node.func.attr == "log" else 0
            if len(node.args) > message_index and any(
                isinstance(item, ast.JoinedStr) for item in ast.walk(node.args[message_index])
            ):
                violations.append((path, node.lineno))

    assert violations == []


def test_development_launcher_supervises_separate_process_entry_points() -> None:
    """Production entry points stay isolated even when launched together for development."""
    path = Path("app.py")
    source = path.read_text(encoding="utf-8")

    assert "multiprocessing" not in source
    assert '"squid.api.app"' in source
    assert '"squid.bot.app"' in source
    assert '"squid.worker.app"' in source
    assert "process.terminate()" in source
    assert "process.wait" in source


def test_the_api_layer_names_a_discord_id_only_where_it_reads_one_off_an_account() -> None:
    """Reserve API references to `discord_id` for the account identity response schema.

    HTTP callers use account identities rather than Discord permission subjects. This
    check inspects names, attributes, parameters, and keyword arguments; comments and
    string contents are outside its scope.
    """
    allowed = Path("squid/api/v1/schemas/me.py")
    offenders: list[str] = []
    for path in sorted(Path("squid/api").rglob("*.py")):
        if path == allowed:
            continue
        tree = source_tree(path)
        for node in source_nodes(tree):
            match node:
                case ast.Name(id="discord_id") | ast.Attribute(attr="discord_id"):
                    offenders.append(f"{path}:{node.lineno}")
                case ast.keyword(arg="discord_id") | ast.arg(arg="discord_id"):
                    offenders.append(f"{path}:{node.lineno}")
                case _:
                    pass

    assert offenders == [], f"squid/api/ must not name discord_id outside {allowed}: {offenders}"


BUILTIN_EXCEPTIONS = frozenset(
    {
        "ArithmeticError",
        "AttributeError",
        "BufferError",
        "EOFError",
        "EnvironmentError",
        "Exception",
        "FloatingPointError",
        "IOError",
        "IndexError",
        "KeyError",
        "LookupError",
        "MemoryError",
        "NameError",
        "OSError",
        "OverflowError",
        "RecursionError",
        "ReferenceError",
        "RuntimeError",
        "StopIteration",
        "SyntaxError",
        "SystemError",
        "TimeoutError",
        "TypeError",
        "UnboundLocalError",
        "UnicodeError",
        "ValueError",
        "ZeroDivisionError",
    }
)

# `AssertionError` and `NotImplementedError` stay legal: they mark a programming error or an
# unimplemented Protocol stub, neither of which is a failure a caller is meant to catch, present,
# or translate.
# Pydantic validators require ValueError to produce field validation errors.
BARE_RAISE_ALLOWLIST = {
    "squid/core/door_ranges/application/analysis.py": 3,
    "squid/core/records/application/doors/live.py": 2,
}


def _raises_application_layer_paths() -> list[Path]:
    """Application and domain modules, including the packages that flatten a layer into one file."""
    return sorted(
        path
        for path in Path("squid").rglob("*.py")
        if "application" in path.parts or "domain" in path.parts or path.stem in {"application", "domain", "services"}
    )


def test_application_and_domain_layers_raise_only_structured_errors() -> None:
    """Reject direct raises of the listed builtin exceptions in application and domain code.

    Transports use exception types to select user-facing responses. Expected failures
    therefore need a structured application error, or they can appear as unexpected
    server errors. Assertions and unimplemented stubs remain allowed.

    The allowlist pins existing counts per file: both new violations and stale entries
    fail. This syntax check does not resolve aliases or infer exception types.
    """
    counts: dict[str, int] = {}
    locations: dict[str, list[int]] = {}
    for path in _raises_application_layer_paths():
        for node in source_nodes(source_tree(path)):
            if not isinstance(node, ast.Raise) or node.exc is None:
                continue
            raised = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
            if isinstance(raised, ast.Name) and raised.id in BUILTIN_EXCEPTIONS:
                key = path.as_posix()
                counts[key] = counts.get(key, 0) + 1
                locations.setdefault(key, []).append(node.lineno)

    new_offenders = sorted(key for key in counts if key not in BARE_RAISE_ALLOWLIST)
    assert new_offenders == [], (
        "raise a squid.core.errors class instead of a builtin exception in "
        f"{ {key: locations[key] for key in new_offenders} }"
    )

    grown = {
        key: (BARE_RAISE_ALLOWLIST[key], count) for key, count in counts.items() if count > BARE_RAISE_ALLOWLIST[key]
    }
    assert grown == {}, f"these files gained bare raises (allowed, found): {grown}"

    stale = {
        key: (allowed, counts.get(key, 0))
        for key, allowed in BARE_RAISE_ALLOWLIST.items()
        if counts.get(key, 0) < allowed
    }
    assert stale == {}, f"lower or drop these BARE_RAISE_ALLOWLIST entries (allowed, found): {stale}"


def test_minecraft_authorization_does_not_import_account_persistence() -> None:
    """Minecraft authorization consumes the account-owned application port, never its tables."""
    violations: list[str] = []
    for path in Path("squid/core/minecraft_auth").rglob("*.py"):
        for node in source_nodes(source_tree(path)):
            if isinstance(node, ast.Import):
                imports = (alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                imports = (node.module,)
            else:
                continue
            violations.extend(
                f"{path}:{node.lineno}: {imported}"
                for imported in imports
                if imported.startswith("squid.core.accounts.infrastructure")
            )

    assert violations == []


def test_the_engine_needs_no_transport_install() -> None:
    """Reject transport and storage imports throughout the portable UI engine.

    The scan includes function bodies and TYPE_CHECKING blocks. Only the two execution
    backend modules may import AnyIO; a separate subprocess test checks that importing
    the engine works when AnyIO is unavailable.
    """
    root = Path("packages/squid-ui/src/squid_ui")
    blocked = {
        "anyio",
        "discord",
        "slack_sdk",
        "squid_storage",
        "squid_ui.ext.discord",
        "squid_ui.ext.slack",
        "squid_ui.ext.html",
        "squid_ui_widgets",
    }
    violations: list[str] = []
    for path in root.rglob("*.py"):
        for node in source_nodes(source_tree(path)):
            if isinstance(node, ast.Import):
                imported = {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                imported = {node.module}
            else:
                continue
            if found := {
                prefix
                for prefix in blocked
                for module in imported
                if module == prefix or module.startswith(f"{prefix}.")
            }:
                # Owned services are an optional execution extra. Its backend imports AnyIO
                # optionally; ordinary authoring and rendering must still import without it.
                if path in {root / "runtime" / "services.py", root / "runtime" / "tasks.py"} and found == {"anyio"}:
                    continue
                violations.append(f"{path}:{node.lineno}: {sorted(found)}")

    assert violations == []


def test_service_execution_is_optional_for_engine_imports() -> None:
    """Importing the portable engine must not import its optional AnyIO service backend."""
    script = """
import sys
class BlockAnyIO:
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'anyio' or fullname.startswith('anyio.'):
            raise ImportError('AnyIO is not installed')
sys.meta_path.insert(0, BlockAnyIO())
import squid_ui
from squid_ui.runtime import ManagedService, UIExecutionHost, ServiceOwner
assert 'anyio' not in sys.modules
"""
    subprocess.run([sys.executable, "-c", script], check=True, capture_output=True, text=True)


def test_shared_models_do_not_import_services_or_adapters() -> None:
    (
        archrule("shared entities depend on values and mapping infrastructure")
        .match("squid.core.*.models*")
        .exclude("squid.core.*.application.*")
        .exclude("squid.core.*.domain.*")
        .should_not_import("squid.core.*.application*")
        .should_not_import("squid.core.*.infrastructure*")
        .should_not_import("squid.bot*")
        .should_not_import("squid.api*")
        .should_not_import("squid.bootstrap*")
        .should_not_import("squid.core.persistence.engine*")
        .should_not_import("nucleation*")
        .check("squid", only_direct_imports=True)
    )


def test_build_and_submission_review_writers_access_their_own_review_state() -> None:
    (
        archrule("build status writes reach submission decisions and vote state through their owners")
        .match("squid.core.builds.infrastructure.repository")
        .should_not_import("squid.core.submissions.models*")
        .should_not_import("squid.core.voting.models*")
        .check("squid", only_direct_imports=True)
    )
    (
        archrule("submission review persistence leaves target locks and status changes to builds and votes")
        .match("squid.core.submissions.infrastructure.reviews")
        .should_not_import("squid.core.builds*")
        .should_not_import("squid.core.voting*")
        .check("squid", only_direct_imports=True)
    )
