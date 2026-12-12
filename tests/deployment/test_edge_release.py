"""Drive the poller under a real lock with a simulated Docker daemon and public gateway."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from squid import PROJECT_ROOT


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SQUID_DEPLOYMENT_STATE_DIRECTORY", raising=False)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    Path("scripts").mkdir()
    for name in ("edge_release.py", "pull-release.sh"):
        shutil.copy(PROJECT_ROOT / "scripts" / name, "scripts")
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
import os, sys
from pathlib import Path
args = sys.argv[1:]
failure = os.environ.get("FAIL")
routes = Path(".deploy/gateway/active.caddy").read_text()
with open("log", "a") as log:
    print(*args, file=log)
if sys.argv[0].endswith("curl"):
    print("200", "stale" if failure == "public" else routes.split("X-Squid-Slot ")[1].split()[0])
elif args[0] == "create":
    print("manifest")
elif args[0] == "cp":
    web = args[1].endswith("/web")
    images = ["web"] if web else ["app", "worker"]
    Path(args[2]).write_text("".join(f"ghcr.io/test/{i}@sha256:{os.environ['VERSION'] * 64}\n" for i in images))
elif args[:2] == ["compose", "config"]:
    print("COMPOSE_FILE=compose.yml:host.yml:deploy/compose.edge.yml\nSITE_URL=https://test.local\nSQUID_API_PORT=8080")
elif args[0] == "compose":
    assert os.environ["COMPOSE_FILE"] == "compose.yml:host.yml:deploy/compose.edge.yml:deploy/compose.production.yml"
    if args[1] == "up":
        with open("log", "a") as log:
            print("singletons", os.environ["SQUID_WORKER_IMAGE"], file=log)
        if failure == "worker" and os.environ["SQUID_WORKER_IMAGE"].endswith("b"):
            sys.exit(1)
    if args[-1] == "migrate" and failure == "migration":
        sys.exit(1)
    if "--name" in args:
        with open("containers", "a") as file:
            print(args[args.index("--name") + 1], file=file)
elif args[0] == "ps" and Path("containers").exists():
    print(Path("containers").read_text())
elif args[0] == "inspect":
    if ".Image" in args[2]:
        print("local")
    else:
        print("running healthy\nrunning unhealthy" if failure == "health" else "running healthy\nrunning healthy")
"""
    )
    Path("docker").chmod(0o755)
    Path("curl").symlink_to("docker")
    return Path(".deploy/edge.json")


def poll(version: str, *, failure: str = "", rollback: bool = False) -> str:
    Path("log").write_text("")
    args = ["--rollback"] if rollback else ["registry/release:production", "--edge"]
    result = subprocess.run(
        ["bash", "scripts/pull-release.sh", *args],
        env={**os.environ, "VERSION": version, "FAIL": failure},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert bool(result.returncode) == bool(failure), result.stderr
    return Path("log").read_text()


def test_release_switches_both_routes_and_rollback_survives_polling(host: Path) -> None:
    log = poll("a")
    blue = json.loads(host.read_text())["current"]["slot"]
    assert blue.startswith("blue-")
    assert f"API_INTERNAL_URL=http://redstone-api-{blue}:8080" in log
    assert log.index("migrate") < log.index("bun -e") < log.index("caddy reload")
    assert log.index("/readyz?deploy=") < log.index("https://test.local/?deploy=") < log.index("singletons")
    assert log.index("singletons") < log.index("stop redstone-squid-api")
    assert "migrate" not in poll("a")
    assert "rm -f redstone-squid-api redstone-squid-web-1" in poll("b")
    assert json.loads(host.read_text())["current"]["slot"].startswith("green-")
    log = poll("b", rollback=True)
    assert "pull registry" not in log
    assert "migrate" not in log
    assert f"start redstone-api-{blue}" in log
    assert json.loads(host.read_text())["current"]["slot"] == blue
    assert "migrate" not in poll("b")
    assert "migrate" in poll("c")


@pytest.mark.parametrize("failure", ["migration", "health", "public", "worker"])
def test_failed_rollout_preserves_serving_release(host: Path, failure: str) -> None:
    poll("a")
    before = json.loads(host.read_text())["current"]
    routes = Path(".deploy/gateway/active.caddy")
    original = routes.read_text()
    log = poll("b", failure=failure)
    assert json.loads(host.read_text())["current"] == before
    assert routes.read_text() == original
    assert "stop redstone-api-blue" not in log
    assert log.count("caddy reload") == (2 if failure in {"public", "worker"} else 0)
    if failure == "worker":
        assert f"singletons {before['worker']}" in log
    else:
        assert "singletons" not in log
    if failure != "migration":
        assert "rm -f redstone-api-green" in log
    assert ("migrate" in poll("b")) == (failure in {"migration", "health"})


def test_interrupted_switch_recovers_before_registry_access(host: Path) -> None:
    poll("a")
    state = json.loads(host.read_text())
    state.update(phase="routing", pending={**state["current"], "slot": "green-abandoned"})
    host.write_text(json.dumps(state))
    Path(".deploy/gateway/active.caddy").write_text("broken")
    log = poll("a")
    assert log.index("caddy reload") < log.index("pull registry")
    assert json.loads(host.read_text())["phase"] == "idle"
