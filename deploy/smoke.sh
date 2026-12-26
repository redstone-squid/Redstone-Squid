#!/usr/bin/env bash
# Exercise the exact published release images against a clean pgvector database.

set -Eeuo pipefail

usage() {
    printf 'Usage: %s APP_IMAGE@sha256:DIGEST WORKER_IMAGE@sha256:DIGEST WEB_IMAGE@sha256:DIGEST\n' "$0" >&2
    exit 2
}

[[ $# -eq 3 ]] || usage
readonly APP_IMAGE="$1"
readonly WORKER_IMAGE="$2"
readonly WEB_IMAGE="$3"
readonly WEB_CONTAINER="squid-release-web-${GITHUB_RUN_ID:-local}-$$"
readonly DATABASE_CONTAINER="squid-release-db-${GITHUB_RUN_ID:-local}-$$"
readonly REDIS_CONTAINER="squid-release-redis-${GITHUB_RUN_ID:-local}-$$"
readonly API_CONTAINER="squid-release-api-${GITHUB_RUN_ID:-local}-$$"
readonly WORKER_CONTAINER="squid-release-worker-${GITHUB_RUN_ID:-local}-$$"
readonly DATABASE_PORT="${SQUID_RELEASE_DATABASE_PORT:-55432}"
readonly REDIS_PORT="${SQUID_RELEASE_REDIS_PORT:-56379}"
readonly API_PORT="${SQUID_RELEASE_API_PORT:-18000}"
readonly WORKER_PORT="${SQUID_RELEASE_WORKER_PORT:-18002}"
readonly DATABASE_URL="postgresql://postgres:postgres@127.0.0.1:${DATABASE_PORT}/postgres"
readonly -a COMMON_ENV=(
    --env "SQUID_DATABASE_URL=$DATABASE_URL"
    --env SQUID_VERIFICATION_CODE_PEPPER=release-smoke-verification
    --env SQUID_SCHEMATIC_ENABLED=false
)

cleanup() {
    docker rm -f "$WEB_CONTAINER" "$API_CONTAINER" "$WORKER_CONTAINER" "$REDIS_CONTAINER" "$DATABASE_CONTAINER" \
        >/dev/null 2>&1 || true
}

wait_for_command() {
    local description="$1"
    shift
    for _ in {1..60}; do
        if "$@" >/dev/null 2>&1; then
            return 0
        fi
        sleep 1
    done
    printf '%s did not become ready.\n' "$description" >&2
    return 1
}

trap cleanup EXIT
docker run --detach --name "$DATABASE_CONTAINER" --publish "127.0.0.1:${DATABASE_PORT}:5432" \
    --env POSTGRES_PASSWORD=postgres \
    pgvector/pgvector:pg18@sha256:38681dc6eaf55308e2a4c6de392d131652dcfac70e1263e35cd9b5ea3fe39782 \
    >/dev/null
wait_for_command "PostgreSQL" docker exec "$DATABASE_CONTAINER" pg_isready --host 127.0.0.1 --username postgres
docker run --detach --name "$REDIS_CONTAINER" --publish "127.0.0.1:${REDIS_PORT}:6379" \
    redis:8.8.4-alpine@sha256:1273af45b299d2b8b60d0e400d90aa6c2c5b1794f01d6a7ca60ff3ba6e65efb5 \
    redis-server --save "" --appendonly no --maxmemory 128mb --maxmemory-policy noeviction >/dev/null
wait_for_command "Redis" docker exec "$REDIS_CONTAINER" redis-cli ping

printf 'Applying the release schema.\n'
docker run --rm --network host "${COMMON_ENV[@]}" "$APP_IMAGE" alembic upgrade head

printf 'Checking API readiness.\n'
docker run --detach --name "$API_CONTAINER" --network host "${COMMON_ENV[@]}" \
    --env SQUID_API_PORT="$API_PORT" \
    --env SQUID_API_SECRET=release-smoke-api-secret \
    --env SQUID_API_KEY_PEPPER=release-smoke-key-pepper \
    --env SQUID_API_SESSION_PEPPER=release-smoke-session-pepper \
    --env SQUID_API_IDEMPOTENCY_ACTIVE_KEY_ID=release-smoke-v1 \
    --env 'SQUID_API_IDEMPOTENCY_KEYS={"release-smoke-v1":"MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="}' \
    --env "SQUID_RATE_LIMIT_REDIS_URL=redis://127.0.0.1:${REDIS_PORT}/0" \
    "$APP_IMAGE" python -m squid.api.app >/dev/null
wait_for_command "API readiness" curl --fail --silent --show-error "http://127.0.0.1:${API_PORT}/readyz"
rate_limit_headers=$(curl --fail --silent --show-error --dump-header - --output /dev/null \
    "http://127.0.0.1:${API_PORT}/schema/openapi.json")
if ! grep -qi '^ratelimit:' <<< "$rate_limit_headers"; then
    printf 'API response did not include rate-limit quota headers.\n' >&2
    exit 1
fi

printf 'Checking catalogue readiness.\n'
# Production requires public URLs. Resolve the API name inside the host-networked container.
docker run --detach --name "$WEB_CONTAINER" --network host \
    --add-host api.squid.test:127.0.0.1 \
    --env SITE_URL=https://squid.test \
    --env API_BASE_URL="http://api.squid.test:$API_PORT" \
    --env DISCORD_COMMUNITY_URL=https://discord.gg/Khj8MyA \
    --env 'BOT_INVITE_URL=https://discord.com/oauth2/authorize?client_id=fixture' \
    "$WEB_IMAGE" >/dev/null
if ! wait_for_command "catalogue readiness" curl --fail --silent --show-error http://127.0.0.1:4321/about; then
    docker logs --tail 20 "$WEB_CONTAINER" >&2
    exit 1
fi

printf 'Checking worker readiness.\n'
docker run --detach --name "$WORKER_CONTAINER" --network host "${COMMON_ENV[@]}" \
    --env SQUID_WORKER_HEALTH_PORT="$WORKER_PORT" \
    --env SQUID_WORKER_EVENT_INTERVAL_SECONDS=0.1 \
    --env SQUID_WORKER_MAINTENANCE_INTERVAL_SECONDS=0.1 \
    "$WORKER_IMAGE" python -m squid.worker.app >/dev/null
wait_for_command "worker readiness" curl --fail --silent --show-error "http://127.0.0.1:${WORKER_PORT}/readyz"

docker stop --time 20 "$API_CONTAINER" "$WORKER_CONTAINER" >/dev/null
printf 'Release image smoke test passed.\n'
