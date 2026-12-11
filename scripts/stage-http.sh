#!/usr/bin/env bash
# Stage a manual HTTP release on the shared edge network.
set -Eeuo pipefail

release=${1:?Usage: bash scripts/stage-http.sh UNIQUE_RELEASE [API_PORT]}
port=${2:-8000}
[[ "$release" =~ ^[a-z0-9][a-z0-9-]*$ && "$port" =~ ^[0-9]+$ ]] || exit 2
api="redstone-api-$release"
web="redstone-web-$release"

docker compose build migrate api web
docker compose run --rm --no-deps migrate

# One-off containers get their own names without claiming the live service aliases.
docker compose run -dT --no-deps --name "$api" api
docker compose run -dT --no-deps --name "$web" -e "API_INTERNAL_URL=http://$api:$port" web
docker update --restart unless-stopped "$api" "$web" >/dev/null

deadline=$((SECONDS + 300))
while (( SECONDS < deadline )); do
    status=$(docker inspect --format '{{.State.Status}} {{.State.Health.Status}}' "$api" "$web")
    if [[ "$status" == $'running healthy\nrunning healthy' ]]; then
        docker exec "$web" bun -e 'const r = await fetch(process.env.API_INTERNAL_URL + "/readyz"); process.exit(r.ok ? 0 : 1)'
        printf 'Ready for Caddy: API %s:%s, website %s:4321\n' "$api" "$port" "$web"
        exit 0
    fi
    sleep 2
done
printf 'Readiness timed out. Inspect docker logs for %s and %s.\n' "$api" "$web" >&2
exit 1
