"""Drive the poller under a real lock with a simulated Docker daemon and public gateway."""

import fcntl
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from squid import PROJECT_ROOT


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    Path(".deploy/gateway").mkdir(parents=True)
    Path(".deploy/gateway/active.caddy").write_text("legacy")
    # Keep the real cutover and recovery paths, skipping only the drain delay.
    Path("python3").write_text(
        f"#!{sys.executable}\nimport runpy, sys, time\ntime.sleep = lambda _: None\n"
        "sys.argv.pop(0)\nrunpy.run_path(sys.argv[0], run_name='__main__')\n"
    )
    Path("python3").chmod(0o755)
    Path("docker").write_text(
        f"#!{sys.executable}\n"
        + r"""
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
failure = os.environ.get("FAIL")
routes = Path(".deploy/gateway/active.caddy").read_text()
with open("log", "a") as log:
    print(*args, file=log)
if sys.argv[0].endswith("curl"):
    print("200", "stale" if failure == "public" else routes.split("X-Squid-Slot ")[1].split()[0])
elif args[0] == "exec" and "http://127.0.0.1:4321/" in args[-1]:
    if failure == "homepage" or (failure == "cold" and Path("log").read_text().count("127.0.0.1:4321/") == 1):
        sys.exit(1)
elif args[:2] == ["image", "inspect"]:
    version = os.environ["VERSION"]
    labels = {"org.opencontainers.image.revision": version * 40}
    for service in ("app", "worker", "web"):
        digest = "a" if service == "web" and version == "b" else version
        labels["squid." + service] = f"ghcr.io/redstone-squid/redstone-squid/{service}@sha256:{digest * 64}"
    if failure == "unpinned":
        labels["squid.app"] = "app:latest"
    print(json.dumps(labels))
elif args[:2] == ["compose", "ps"]:
    print("custom-" + args[-1])
elif args[:2] == ["ps", "--filter"]:
    print("proxy")
elif args[:2] == ["compose", "config"]:
    print("COMPOSE_FILE=compose.yml:host.yml:deploy/compose.edge.yml\nSITE_URL=https://test.local\nSQUID_API_PORT=8080")
elif args[0] == "compose":
    assert os.environ["COMPOSE_FILE"] == "compose.yml:host.yml:deploy/compose.edge.yml:deploy/compose.production.yml"
    if args[1] == "up":
        with open("log", "a") as log:
            print("singletons", os.environ["SQUID_WORKER_IMAGE"], file=log)
        if failure == "worker" and os.environ["SQUID_WORKER_IMAGE"].endswith("b"):
            sys.exit(1)
    if "squid.core.persistence.migration_mode" in args:
        print("maintenance" if failure in ("migration", "rehearsal") else "current")
    if args[-1] == "migrate" and failure == "migration":
        sys.exit(1)
    if "--name" in args:
        with open("containers", "a") as file:
            print(args[args.index("--name") + 1], file=file)
elif args[0] == "run":
    if failure == "rehearsal":
        sys.exit(1)
elif args[0] == "exec" and "pg_database_size" in args[-1]:
    print("1024")
elif args[0] == "exec" and "df -Pk" in args[-1]:
    print("disk 20000000 0 20000000")
elif args[0] == "ps":
    print("custom-api\ncustom-web")
    if Path("containers").exists():
        print(Path("containers").read_text())
elif args[0] == "inspect":
    if ".Name" in args[2]:
        print("/" + args[-1])
    elif ".Image" in args[2]:
        print("local")
    else:
        print("running healthy\nrunning unhealthy" if failure == "health" else "running healthy\nrunning healthy")
"""
    )
    Path("docker").chmod(0o755)
    Path("curl").symlink_to("docker")
    return Path(".deploy/edge.json")


def poll(version: str, *, failure: str = "", command: str = "deploy") -> str:
    Path("log").write_text("")
    result = subprocess.run(
        ["python3", str(PROJECT_ROOT / "deploy/release.py"), command],
        env={**os.environ, "VERSION": version, "FAIL": failure},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert bool(result.returncode) == bool(failure and failure != "cold"), result.stderr
    return Path("log").read_text()


def test_release_switches_both_routes_and_rollback_survives_polling(host: Path) -> None:
    log = poll("a")
    blue = json.loads(host.read_text())["current"]["slot"]
    assert blue.startswith("blue-")
    assert f"API_INTERNAL_URL=http://redstone-api-{blue}:8080" in log
    assert log.index("migrate") < log.index("http://127.0.0.1:4321/") < log.index("caddy reload")
    assert log.index("/readyz?deploy=") < log.index("https://test.local/?deploy=") < log.index("singletons")
    assert log.index("singletons") < log.index("stop custom-api")
    assert "migrate" not in poll("a")
    assert "rm -f custom-api custom-web" in poll("b")
    assert json.loads(host.read_text())["current"]["slot"].startswith("green-")
    log = poll("b", command="rollback")
    assert "pull ghcr.io" not in log
    assert "migrate" not in log
    assert f"start redstone-api-{blue}" in log
    assert json.loads(host.read_text())["current"]["slot"] == blue
    assert "migrate" not in poll("b")
    assert "migrate" in poll("c")


@pytest.mark.parametrize("failure", ["rehearsal", "migration", "health", "homepage", "public", "worker"])
def test_failed_rollout_preserves_serving_release(host: Path, failure: str) -> None:
    poll("a")
    before = json.loads(host.read_text())["current"]
    routes = Path(".deploy/gateway/active.caddy")
    original = routes.read_text()
    log = poll("b", failure=failure)
    assert json.loads(host.read_text())["current"] == before
    assert routes.read_text() == original
    if failure == "rehearsal":
        assert "--network none" in log
        assert "compose stop" not in log
        assert "--rm migrate\n" not in log
        assert "migrate" not in poll("b")
        return
    if failure == "migration":
        assert log.index("--network none") < log.index("API_INTERNAL_URL=") < log.index("compose stop bot worker")
        assert log.index("caddy reload") < log.index("stop redstone-api-blue")
        assert log.index("compose stop bot worker") < log.index("stop redstone-api-blue") < log.index("--rm migrate\n")
        assert (
            log.index("--rm migrate\n") < log.index("start redstone-api-blue") < log.index("compose start bot worker")
        )
    else:
        assert "stop redstone-api-blue" not in log
    assert log.count("caddy reload") == (2 if failure in {"migration", "public", "worker"} else 0)
    if failure == "worker":
        assert f"singletons {before['worker']}" in log
    else:
        assert "singletons" not in log
    if failure != "migration":
        assert "rm -f redstone-api-green" in log
    assert ("migrate" in poll("b")) == (failure in {"migration", "health", "homepage"})


def test_retry_warms_the_held_release_before_routing(host: Path) -> None:
    poll("a")
    poll("b", failure="public")
    assert "migrate" not in poll("b")
    log = poll("b", failure="cold", command="retry")
    assert log.count("127.0.0.1:4321/") == 2
    assert log.rindex("127.0.0.1:4321/") < log.index("caddy reload")
    assert json.loads(host.read_text())["blocked"] is None


def test_interrupted_switch_recovers_before_registry_access(host: Path) -> None:
    poll("a")
    state = json.loads(host.read_text())
    pending = dict(state["current"], slot="green-abandoned", api_container="new-api", web_container="new-web")
    state.update(phase="routing", pending=pending)
    Path("containers").write_text("new-api\nnew-web\n")
    host.write_text(json.dumps(state))
    Path(".deploy/gateway/active.caddy").write_text("broken")
    log = poll("a")
    assert log.index("caddy reload") < log.index("rm -f new-api new-web") < log.index("pull ghcr.io")
    assert json.loads(host.read_text())["phase"] == "idle"


def test_cleanup_preserves_shared_images_and_rollback(host: Path) -> None:
    poll("a")
    first = json.loads(host.read_text())["current"]
    poll("b")
    log = poll("c")
    assert f"image rm {first['app']}" in log
    assert f"image rm {first['worker']}" in log
    assert f"image rm {first['web']}" not in log
    assert "prune" not in log


def test_status_and_logs_follow_the_active_pair_without_pulling(host: Path) -> None:
    poll("a")
    poll("b")
    poll("b", command="rollback")
    state = json.loads(host.read_text())
    program = [sys.executable, str(PROJECT_ROOT / "deploy/release.py")]
    Path("log").write_text("")
    status = subprocess.check_output([*program, "status"], text=True)
    assert f"rollback {state['current']['slot']} {'a' * 40}" in status
    assert "api running healthy" in status
    for service in ("api", "web", "worker", "bot"):
        subprocess.run([*program, "logs", service], check=True)
        container = state["current"].get(f"{service}_container", f"custom-{service}")
        assert f"logs --tail 100 --follow {container}" in Path("log").read_text()
    assert "pull ghcr.io" not in Path("log").read_text()


def test_unpinned_release_never_reaches_migrations(host: Path) -> None:
    assert "migrate" not in poll("a", failure="unpinned")
    assert not host.exists()


def test_busy_gateway_skips_poll_and_refuses_rollback(host: Path) -> None:
    with host.with_name("pull.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert not poll("a")
        assert not poll("a", failure="busy", command="rollback")
