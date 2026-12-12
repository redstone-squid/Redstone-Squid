"""Roll out the shared gateway stack under pull-release.sh's deployment lock."""

import json
import os
import re
import secrets
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Self

STATE = Path(os.environ.get("SQUID_DEPLOYMENT_STATE_DIRECTORY", ".deploy"))
HISTORY = STATE / "edge.json"
ROUTES = STATE / "gateway" / "active.caddy"
CADDY = "vps-gateway-caddy-1"


def docker(*args: str) -> str:
    return subprocess.run(["docker", *args], check=True, stdout=subprocess.PIPE, text=True).stdout.strip()


def replace(path: Path, content: str) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(content)
    temporary.replace(path)


@dataclass
class Release:
    slot: str
    app: str
    worker: str
    web: str
    port: int

    @property
    def containers(self) -> tuple[str, str]:
        if self.slot == "legacy":
            return "redstone-squid-api", "redstone-squid-web-1"
        return f"redstone-api-{self.slot}", f"redstone-web-{self.slot}"

    @property
    def images(self) -> list[str]:
        return [self.app, self.worker, self.web]

    def configure(self) -> None:
        os.environ.update(SQUID_APP_IMAGE=self.app, SQUID_WORKER_IMAGE=self.worker, WEB_IMAGE=self.web)

    def singletons(self, *, restore: bool) -> None:
        self.configure()
        if restore:
            os.environ["SQUID_STRICT_UNKNOWN_KEYS"] = "false"
        docker(
            "compose",
            "up",
            "-d",
            "--no-deps",
            "--no-build",
            "--pull",
            "never",
            "--wait",
            "--wait-timeout",
            "180",
            "bot",
            "worker",
        )

    def stage(self) -> None:
        self.configure()
        docker("compose", "pull", "api", "worker", "web")
        docker("compose", "run", "--rm", "--no-deps", "migrate")
        api, web = self.containers
        docker("compose", "run", "-dT", "--no-deps", "--name", api, "api")
        docker(
            "compose",
            "run",
            "-dT",
            "--no-deps",
            "--name",
            web,
            "-e",
            f"API_INTERNAL_URL=http://{api}:{self.port}",
            "web",
        )
        docker("update", "--restart", "unless-stopped", api, web)

    def check(self) -> None:
        api, web = self.containers
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            status = docker("inspect", "--format", "{{.State.Status}} {{.State.Health.Status}}", api, web)
            if status.splitlines() == ["running healthy"] * 2:
                docker(
                    "exec",
                    web,
                    "bun",
                    "-e",
                    "const r = await fetch(process.env.API_INTERNAL_URL + '/readyz', {signal: AbortSignal.timeout(10000)});"
                    "process.exit(r.ok ? 0 : 1)",
                )
                return
            if "exited" in status or "unhealthy" in status:
                break
            time.sleep(2)
        msg = f"Check docker logs for {api} and {web}"
        raise RuntimeError(msg)

    def route(self) -> None:
        api, web = self.containers
        replace(
            ROUTES,
            f"""reverse_proxy @api {api}:{self.port} {{
    header_down X-Squid-Slot {self.slot}
}}
reverse_proxy {web}:4321 {{
    header_down X-Squid-Slot {self.slot}
}}
""",
        )
        docker("exec", CADDY, "caddy", "reload", "--config", "/etc/caddy/Caddyfile")

    def verify(self, site: str) -> None:
        # A stale proxy or cache can return 200 from the old pair.
        for path in ("/readyz", "/"):
            result = subprocess.run(
                [
                    "curl",
                    "-fsS",
                    "--max-time",
                    "20",
                    "-o",
                    "/dev/null",
                    "-w",
                    "%{http_code} %header{x-squid-slot}",
                    f"{site}{path}?deploy={self.slot}",
                ],
                stdout=subprocess.PIPE,
                text=True,
                check=True,
            )
            if result.stdout.strip() != f"200 {self.slot}":
                msg = f"Unexpected gateway response on {path}: {result.stdout}"
                raise RuntimeError(msg)


@dataclass
class Deployment:
    current: Release
    previous: Release | None = None
    pending: Release | None = None
    retired: Release | None = None
    blocked: list[str] | None = None
    phase: str = "idle"

    @classmethod
    def load(cls, port: int) -> Self:
        if HISTORY.exists():
            data = json.loads(HISTORY.read_text())
            for key in ("current", "previous", "pending", "retired"):
                if data[key]:
                    data[key] = Release(**data[key])
            return cls(**data)
        # Preserve the locally built images across the first singleton replacement.
        for service in ("bot", "worker"):
            image = docker("inspect", "--format", "{{.Image}}", f"redstone-squid-{service}")
            docker("tag", image, f"redstone-legacy-{service}:rollback")
        return cls(
            Release(
                "legacy",
                "redstone-legacy-bot:rollback",
                "redstone-legacy-worker:rollback",
                "redstone-squid-web:local",
                port,
            )
        )

    def save(self) -> None:
        replace(HISTORY, json.dumps(asdict(self), indent=2) + "\n")

    def recover(self) -> None:
        if self.pending:
            print("Restoring the last known good release", self.current.slot)
            if self.phase in ("routing", "singletons"):
                self.current.route()
                # Avoid cutting traffic back to a known broken release every five minutes.
                if self.pending != self.previous:
                    self.blocked = self.pending.images
            if self.phase == "singletons":
                self.current.singletons(restore=True)
            if self.pending == self.previous:
                docker("stop", *self.pending.containers)
            else:
                # Pull, migration or either container start may have failed.
                existing = docker("ps", "-a", "--format", "{{.Names}}").splitlines()
                if created := [name for name in self.pending.containers if name in existing]:
                    docker("rm", "-f", *created)
            self.pending = None
            self.phase = "idle"
            self.save()
        if self.phase == "draining" and self.previous:
            time.sleep(30)
            docker("stop", *self.previous.containers)
            self.phase = "idle"
            self.save()
        if self.retired:
            docker("rm", "-f", *self.retired.containers)
            self.retired = None
            self.save()

    def deploy(self, target: Release, site: str, *, rollback: bool) -> None:
        # Journal before starting containers so a killed poll can be recovered.
        self.phase = "staging"
        self.pending = target
        self.save()
        try:
            if rollback:
                docker("start", *target.containers)
            else:
                target.stage()
            target.check()
            self.phase = "routing"
            self.save()
            target.route()
            target.verify(site)
            self.phase = "singletons"
            self.save()
            target.singletons(restore=rollback)
        except BaseException:
            self.recover()
            raise

        old = self.current
        self.retired = None if rollback else self.previous
        self.previous = old
        self.current = target
        self.pending = None
        self.phase = "draining"
        self.blocked = old.images if rollback else None
        self.save()
        print("Serving", target.slot)
        self.recover()


def main(args: list[str]) -> None:
    settings = dict(
        line.split("=", 1) for line in docker("compose", "config", "--environment").splitlines() if "=" in line
    )
    files = settings["COMPOSE_FILE"]
    separator = settings.get("COMPOSE_PATH_SEPARATOR", ":")
    if "deploy/compose.edge.yml" not in files.split(separator) or not ROUTES.exists():
        msg = "Install the edge overlay and gateway mount before enabling deployments"
        raise RuntimeError(msg)
    os.environ["COMPOSE_FILE"] = files + separator + "deploy/compose.production.yml"
    site = settings["SITE_URL"].rstrip("/")
    port = int(settings.get("SQUID_API_PORT", "8000"))
    if args not in (["--rollback"], ["--recover"]) and (
        len(args) != 3 or not all(re.fullmatch(r"[a-z0-9._/-]+@sha256:[a-f0-9]{64}", image) for image in args)
    ):
        msg = "Expected three immutable GHCR images"
        raise ValueError(msg)
    deployment = Deployment.load(port)
    if args == ["--recover"]:
        deployment.recover()
        return
    if args == ["--rollback"]:
        deployment.recover()
        if not deployment.previous:
            msg = "No previous release"
            raise RuntimeError(msg)
        deployment.deploy(deployment.previous, site, rollback=True)
        return
    current = deployment.current
    if args == current.images or args == deployment.blocked:
        return
    docker("exec", CADDY, "test", "-f", "/etc/caddy/squid/active.caddy")
    color = "green" if current.slot.startswith("blue-") else "blue"
    target = Release(f"{color}-{secrets.token_hex(4)}", args[0], args[1], args[2], port)
    deployment.deploy(target, site, rollback=False)


if __name__ == "__main__":
    main(sys.argv[1:])
