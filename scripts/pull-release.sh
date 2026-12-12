#!/usr/bin/env bash
# Poll the production channel from the Compose project directory.
set -Eeuo pipefail
image=${1:?pass the GHCR release image}
state=${SQUID_DEPLOYMENT_STATE_DIRECTORY:-.deploy}
mkdir -p "$state"
exec 9>"$state/pull.lock"
if [[ "$image" == --rollback ]]; then
    flock -n 9 || { echo "Deployment in progress" >&2; exit 1; }
    exec python3 scripts/edge_release.py --rollback
fi
flock -n 9 || exit 0
if [[ -f "$state/edge.json" ]]; then
    [[ "${2:-}" == --edge ]] || { echo "Managed gateway requires --edge" >&2; exit 1; }
    python3 scripts/edge_release.py --recover
fi
docker pull "$image"
container=$(docker create "$image")
release=$(mktemp "$state/pull.XXXXXX")
trap 'docker rm "$container" >/dev/null; rm -f "$release" "$release.web"' EXIT
docker cp "$container:/release" "$release"
if [[ "${2:-}" == --edge ]]; then
    docker cp "$container:/web" "$release.web"
    mapfile -t images < "$release"
    python3 scripts/edge_release.py "${images[@]}" "$(cat "$release.web")"
elif ! cmp -s "$release" "$state/current-release"; then
    mapfile -t images < "$release"
    bash scripts/deploy.sh "${images[@]}"
fi
