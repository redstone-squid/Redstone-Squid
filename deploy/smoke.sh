#!/usr/bin/env bash
# CI starts empty. Before rollout, restore a consistent dump of the serving Compose database.
set -Eeuo pipefail

if [[ $# != 3 && $# != 4 ]]; then
    echo "Usage: $0 APP_IMAGE WORKER_IMAGE WEB_IMAGE [SOURCE_DB_CONTAINER]" >&2
    exit 2
fi
readonly app="$1" worker="$2" web="$3" source_db="${4:-}"
readonly prefix="squid-smoke-$$-$RANDOM"
readonly db="$prefix-db" api="$prefix-api" site="$prefix-web"
readonly -a common=(
    --env SQUID_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/postgres
    --env SQUID_VERIFICATION_CODE_PEPPER=release-smoke-verification
    --env SQUID_SCHEMATIC_ENABLED=false
)

cleanup() {
    if (( $? != 0 )); then
        docker exec "$db" cat /sys/fs/cgroup/memory.events >&2 || true
    fi
    docker rm -fv "$site" "$api" "$prefix-worker" "$prefix-migrate" "$prefix-redis" "$db" >/dev/null 2>&1 || true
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
trap 'exit 1' TERM INT HUP
postgres=pgvector/pgvector:pg18@sha256:38681dc6eaf55308e2a4c6de392d131652dcfac70e1263e35cd9b5ea3fe39782
redis=redis:8.8.4-alpine@sha256:1273af45b299d2b8b60d0e400d90aa6c2c5b1794f01d6a7ca60ff3ba6e65efb5
if [[ -n "$source_db" ]]; then
    postgres=$(docker inspect --format '{{.Image}}' "$source_db")
fi

# All containers share one loopback-only network namespace. No host ports, live
# credentials, object storage mounts, or outbound access, even during migrations.
docker run -d --name "$db" --network none --add-host api.squid.test:127.0.0.1 \
    --memory 1g --memory-swap 1g --shm-size 256m --env POSTGRES_PASSWORD=postgres \
    "$postgres" postgres -c shared_preload_libraries=pg_stat_statements >/dev/null
wait_for_command PostgreSQL docker exec "$db" pg_isready -h 127.0.0.1 -U postgres
readonly -a isolated=(--network "container:$db" --memory 1g --memory-swap 1g)
if [[ -n "$source_db" ]]; then
    size=$(docker exec "$source_db" sh -ec 'psql -XAt -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT pg_database_size(current_database())"')
    free=$(docker exec "$db" sh -ec 'df -Pk "$PGDATA"' | awk 'END {print $4}')
    # Leave space for index creation, WAL and continued writes on the serving host.
    required=$((size * 3 / 2 / 1024 + 4 * 1024 * 1024))
    if ((free < required)); then
        echo "Rehearsal needs $required KiB free on the Docker volume filesystem, found $free KiB" >&2
        exit 1
    fi
    # COPY and index construction need more memory than the candidate migrations.
    docker update --memory 3g --memory-swap 3g "$db" >/dev/null
    echo "Restoring a fresh snapshot ($size bytes on disk) into isolated PostgreSQL."
    docker exec "$source_db" sh -ec 'exec pg_dump --lock-wait-timeout=5s -Fc -Z0 -U "$POSTGRES_USER" "$POSTGRES_DB"' |
        docker exec -i "$db" pg_restore --exit-on-error --no-owner --no-acl -U postgres -d postgres
    docker exec "$db" vacuumdb --analyze-only -U postgres -d postgres >/dev/null
    # Restart to release restore buffers and measure the migration peak separately.
    docker stop --time 60 "$db" >/dev/null
    docker update --memory 1g --memory-swap 1g "$db" >/dev/null
    docker start "$db" >/dev/null
    wait_for_command PostgreSQL docker exec "$db" pg_isready -h 127.0.0.1 -U postgres
fi

docker run -d --name "$prefix-redis" "${isolated[@]}" "$redis" \
    redis-server --save "" --appendonly no --maxmemory 128mb --maxmemory-policy noeviction >/dev/null
wait_for_command Redis docker exec "$prefix-redis" redis-cli ping
echo 'Applying the release schema and syncing official tags.'
start=$SECONDS
docker run --rm --name "$prefix-migrate" "${isolated[@]}" "${common[@]}" "$app" \
    sh -ec 'alembic upgrade head && python -m squid.core.tags.infrastructure.official sync'
echo "Migration and tag sync took $((SECONDS-start)) seconds."

if [[ -n "$source_db" && -n "${REHEARSE_ATTACHMENT_ARCHIVE:-}" ]]; then
    # Keep the rehearsal objects in this container's disposable writable layer.
    docker run --rm --name "$prefix-migrate" "${isolated[@]}" "${common[@]}" \
        --env SQUID_STORAGE_LOCAL_DIRECTORY=/var/lib/app/objects \
        --volume "$REHEARSE_ATTACHMENT_ARCHIVE/retained-files.jsonl:/archive/retained-files.jsonl:ro" \
        --volume "$REHEARSE_ATTACHMENT_ARCHIVE/retained-files:/archive/retained-files:ro" \
        "$app" sh -ec 'for action in import import verify; do
            python -m squid.import_attachments "$action" /archive
        done'
fi

echo 'Checking API readiness.'
docker run -d --name "$api" "${isolated[@]}" "${common[@]}" \
    --env SQUID_API_PORT=8000 \
    --env SQUID_API_SECRET=release-smoke-api-secret \
    --env SQUID_API_KEY_PEPPER=release-smoke-key-pepper \
    --env SQUID_API_SESSION_PEPPER=release-smoke-session-pepper \
    --env SQUID_API_IDEMPOTENCY_ACTIVE_KEY_ID=release-smoke-v1 \
    --env 'SQUID_API_IDEMPOTENCY_KEYS={"release-smoke-v1":"MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="}' \
    --env SQUID_RATE_LIMIT_REDIS_URL=redis://127.0.0.1:6379/0 \
    "$app" python -m squid.api.app >/dev/null
wait_for_command API docker exec "$api" python -c \
    'import urllib.request; urllib.request.urlopen("http://127.0.0.1:8000/readyz", timeout=5).close()'

echo 'Checking catalogue readiness.'
docker run -d --name "$site" "${isolated[@]}" \
    --env SITE_URL=https://squid.test --env API_BASE_URL=http://api.squid.test:8000 \
    --env DISCORD_COMMUNITY_URL=https://discord.gg/Khj8MyA \
    --env 'BOT_INVITE_URL=https://discord.com/oauth2/authorize?client_id=fixture' "$web" >/dev/null
wait_for_command Website docker exec "$site" bun -e \
    'if (!(await fetch("http://127.0.0.1:4321/about")).ok) process.exit(1)'
docker exec "$site" bun -e '
    for (const url of ["http://api.squid.test:8000/schema/openapi.json",
                       "http://127.0.0.1:4321/", "http://127.0.0.1:4321/records/java"]) {
        const response = await fetch(url, {signal: AbortSignal.timeout(20000)});
        if (!response.ok) throw new Error(url + " returned " + response.status);
        if (url.endsWith(".json") && !response.headers.has("ratelimit")) throw new Error("Missing quota headers");
        await response.arrayBuffer();
    }'

# Never process a copy of the live delivery queues.
if [[ -z "$source_db" ]]; then
    echo 'Checking worker readiness.'
    docker run -d --name "$prefix-worker" "${isolated[@]}" "${common[@]}" \
        --env SQUID_WORKER_HEALTH_PORT=8002 \
        --env SQUID_WORKER_EVENT_INTERVAL_SECONDS=0.1 \
        --env SQUID_WORKER_MAINTENANCE_INTERVAL_SECONDS=0.1 \
        "$worker" python -m squid.worker.app >/dev/null
    wait_for_command Worker docker exec "$prefix-worker" python -c \
        'import urllib.request; urllib.request.urlopen("http://127.0.0.1:8002/readyz", timeout=5).close()'
    docker stop --time 20 "$prefix-worker" >/dev/null
fi
docker stop --time 20 "$api" >/dev/null
docker exec "$db" sh -ec 'if test -f /sys/fs/cgroup/memory.peak; then echo "PostgreSQL peak bytes: $(cat /sys/fs/cgroup/memory.peak)"; fi'
echo 'Release image smoke test passed.'
