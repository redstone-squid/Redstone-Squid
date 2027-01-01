set windows-shell := ["powershell.exe", "-NoLogo", "-Command"]

python_dir := if os_family() == "windows" { "./.venv/Scripts" } else { "./.venv/bin" }
python := python_dir + if os_family() == "windows" { "/python.exe" } else { "/python3" }

default:
  just --list

# Check GHCR and deploy the latest tested release.
[unix]
deploy:
    python3 deploy/release.py deploy

# Rehearse this checkout against a disposable copy of the running Compose database.
[unix]
rehearse:
    python3 deploy/release.py rehearse

# Build this checkout and deploy it to production without CI.
[unix]
deploy-local:
    python3 deploy/release.py deploy-local

# Restore the previous release without contacting GHCR.
[unix]
rollback:
    python3 deploy/release.py rollback

# Show active containers, health and recent deployments.
[unix]
status:
    python3 deploy/release.py status

# Follow the active api, web, bot or worker.
[unix]
logs service:
    python3 deploy/release.py logs {{quote(service)}}

# Run the configured bot, API and worker together. Ctrl-C stops this checkout.
run:
    uv run --locked python app.py

# Install Python dependencies and Git hooks.
init: sync
    uv run --locked prek install

alias s := sync
sync:
    uv sync --locked

alias up := upgrade
upgrade *packages:
    uv sync {{ if packages == "" { "--upgrade" } else { prepend("--upgrade-package ", packages) } }}

compile:
    uv export --locked --no-dev --no-emit-workspace -o requirements/base.txt --quiet
    uv export --locked --only-dev -o requirements/dev.txt --quiet

# Check Python lint and formatting without rewriting files.
lint:
    uv run --locked ruff check
    uv run --locked ruff format --check

# Apply safe Python fixes and formatting.
fix:
    uv run --locked ruff check --fix-only
    uv run --locked ruff format
    uv run --locked ruff check

typecheck:
    uv run --locked pyrefly check --config pyproject.toml

# Check local changes or compare the working tree with a revision.
check base="HEAD":
    uv run --locked python -m scripts.check_changes {{quote(base)}}

# Show Python maintenance candidates and the last test profile.
health base="HEAD":
    uv run --locked python -m scripts.health {{quote(base)}}

# Compare test call time and unique coverage within a selection.
[unix]
[positional-arguments]
profile +args:
    uv run --locked pytest -p scripts.pytest_profile --no-cov "$@"

[windows]
profile +args:
    uv run --locked pytest -p scripts.pytest_profile --no-cov {{args}}

# Run the full Python and catalogue checks locally. Requires Docker, Node and Bun.
check-all: init-web lint typecheck i18n-check check-contracts test-all
    bun run --cwd web format:check
    bun run --cwd web lint
    bun run --cwd web check
    bun run --cwd web test
    bun run --cwd web build
    bun run --cwd web check:bundle

# Browse sample builds with Astro and the fixture API. Requires Bun and Node.
dev-web: init-web
    bun run --cwd web dev:fixtures

# Install the locked catalogue dependencies.
init-web:
    bun install --cwd web --frozen-lockfile

# Start a sample API with a disposable database. Requires Docker.
dev-api port="8000":
    uv run --locked python -m scripts.dev_api --port {{quote(port)}}

# Run the catalogue against disposable PostgreSQL alongside the offline Discord preview.
dev: init-web
    uv run --locked python app.py --demo

alias ui-preview := dev-bot
# Preview an interactive Discord screen with sample data.
dev-bot screen="BuildEditScreen" port="8003":
    uv run --locked python -m scripts.ui_preview {{quote(screen)}} --port {{quote(port)}}

# Render every Discord screen the selected tests open into ui-gallery/index.html.
[unix]
[positional-arguments]
ui-gallery paths="tests/unit/bot" *flags:
    uv run --locked pytest -p tests.support.ui_gallery --ui-gallery=ui-gallery --no-cov -q "$@"

[windows]
ui-gallery paths="tests/unit/bot" *flags:
    uv run --locked pytest -p tests.support.ui_gallery --ui-gallery=ui-gallery --no-cov -q {{paths}} {{flags}}

build:
    docker build --build-arg GIT_COMMIT_HASH=$(git rev-parse HEAD) --build-arg GIT_COMMIT_MESSAGE="$(git log -1 --pretty=%s)" -t rssquid .

docker-run: build
    docker run --env-file .env --rm -p 8000:8000 rssquid

# Rebuild schema/schema_dump.sql and schema/structure/ from the migrations, the same way CI does. Needs docker.
[unix]
schema-docs:
    scripts/export_schema.sh

# Export a CycloneDX SBOM from the locked dependency graph.
dependency-report output="dependency-report.json":
    uv export --locked --format cyclonedx1.5 --output-file "{{output}}"

# Rebuild both catalogue contracts and their TypeScript consumers.
generate: generate-i18n generate-api

# Refresh OpenAPI and the catalogue SDK.
generate-api: export-openapi
    bun run --cwd web sdk:generate

# Refresh changed Fluent catalogs, domain labels and web messages.
generate-i18n:
    uv run --locked squid-i18n check --fix
    just export-vocabulary
    bun run --cwd web i18n:generate

export-openapi:
    uv run --locked python -m scripts.export_contracts openapi

export-vocabulary:
    uv run --locked python -m scripts.export_contracts vocabulary

# Check API contracts, generated TypeScript and web messages without writing files.
check-contracts:
    uv run --locked python -m scripts.export_contracts --check
    bun run --cwd web sdk:check
    bun run --cwd web i18n:check

gha-analysis:
    uvx zizmor --gh-token $(gh auth token) --persona=pedantic .

visualize-dependencies output="docs/dependencies.svg":
    uv tool run pipdeptree --python {{python}} --graph-output svg > "{{output}}"

db-upgrade:
    uv run alembic upgrade head
    uv run python -m squid.core.tags.infrastructure.official sync

db-current:
    uv run alembic current

db-check:
    uv run alembic check

db-revision name:
    uv run alembic revision --autogenerate -m "{{name}}"

# Run the offline suite in parallel, or pass paths and pytest options for a focused run.
[unix]
[positional-arguments]
test *args:
    uv run --locked pytest {{if args == "" { "-n auto" } else { '"$@"' }}}

[windows]
test *args:
    uv run --locked pytest {{if args == "" { "-n auto" } else { args }}}

# Run both PostgreSQL suites with Docker.
test-integration:
    uv run --locked pytest tests/integration -n 2 --dist=loadfile
    uv run --locked pytest packages/squid-storage/tests -m storage_postgres --storage-postgres

fuzz-api:
    uv run --locked pytest tests/integration/api/test_draft_properties.py --no-cov

# Run all Python suites, including deployment and fuzz tests.
test-all: test test-integration
    uv run --locked pytest tests/deployment tests/fuzz

framework-dist output="dist":
    uv run --locked python -m scripts.build_squid_ui_dist "{{output}}"
    uv run --locked python -m scripts.check_squid_ui_dist "{{output}}"

fuzz-parsers:
    uv run --locked pytest tests/fuzz/test_parsers.py --no-cov

i18n-extract:
    uv run --locked squid-i18n extract

i18n-init locale:
    uv run --locked squid-i18n init --locale {{locale}}

i18n-check:
    uv run --locked squid-i18n check
