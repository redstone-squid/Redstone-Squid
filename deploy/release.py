"""Operate the production Compose stack from the checkout root on Linux."""

import argparse
import dataclasses
import fcntl
import json
import os
import re
import secrets
import subprocess
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Self

STATE = Path(".deploy")
REPOSITORY = "ghcr.io/redstone-squid/redstone-squid"
CHANNEL = f"{REPOSITORY}/release:production"
HISTORY = STATE / "edge.json"
ROUTES = STATE / "gateway" / "active.caddy"


def docker(*args: str, **environment: str) -> str:
    return subprocess.run(
        ["docker", *args], env={**os.environ, **environment}, check=True, stdout=subprocess.PIPE, text=True
    ).stdout.strip()


def gateway() -> str:
    containers = docker("ps", "--filter", "label=redstone.gateway", "--format", "{{.ID}}").splitlines()
    if len(containers) != 1:
        msg = "Expected one running Caddy container with the redstone.gateway label"
        raise RuntimeError(msg)
    return containers[0]


def compose_container(service: str) -> str:
    container = docker("compose", "ps", "-q", service)
    if not container or "\n" in container:
        msg = f"Expected one running {service} container"
        raise RuntimeError(msg)
    return container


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
    revision: str
    api_container: str
    web_container: str
    local_channel: list[str] | None = None

    @property
    def containers(self) -> tuple[str, str]:
        return self.api_container, self.web_container

    @classmethod
    def published(cls, current: Self, port: int) -> Self:
        docker("pull", CHANNEL)
        labels = json.loads(docker("image", "inspect", "--format", "{{json .Config.Labels}}", CHANNEL))
        revision = labels["org.opencontainers.image.revision"]
        if not re.fullmatch("[a-f0-9]{40}", revision):
            msg = "Invalid revision in production release"
            raise ValueError(msg)
        images = {}
        for service in ("app", "worker", "web"):
            image = labels[f"squid.{service}"]
            repository, _, digest = image.partition("@")
            if repository != f"{REPOSITORY}/{service}" or not re.fullmatch("sha256:[a-f0-9]{64}", digest):
                msg = f"Invalid {service} image in production release"
                raise ValueError(msg)
            images[service] = image
        color = "green" if current.slot.startswith("blue-") else "blue"
        slot = f"{color}-{secrets.token_hex(4)}"
        return cls(
            slot,
            images["app"],
            images["worker"],
            images["web"],
            port,
            revision,
            f"redstone-api-{slot}",
            f"redstone-web-{slot}",
        )

    def from_checkout(self) -> Self:
        """Reuse the candidate slot and remember which channel images it supersedes."""
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        # The same checkout can produce different images, even at the same commit.
        tag = f"{revision}-{self.slot}"
        return dataclasses.replace(
            self,
            app=f"squid-local-app:{tag}",
            worker=f"squid-local-worker:{tag}",
            web=f"squid-local-web:{tag}",
            revision=revision,
            local_channel=self.images,
        )

    @property
    def images(self) -> list[str]:
        return [self.app, self.worker, self.web]

    def configure(self) -> None:
        os.environ.update(SQUID_APP_IMAGE=self.app, SQUID_WORKER_IMAGE=self.worker, WEB_IMAGE=self.web)

    def singletons(self, *, restore: bool) -> None:
        self.configure()
        overrides = {"SQUID_STRICT_UNKNOWN_KEYS": "false"} if restore else {}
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
            **overrides,
        )

    def prepare(self, *, rehearsal_only: bool = False) -> None:
        """Pull published images or build the checkout under unique tags."""
        self.configure()
        if self.local_channel is None:
            docker("compose", "pull", "api", "worker", "web")
        else:
            subject = subprocess.check_output(["git", "log", "-1", "--pretty=%s", self.revision], text=True).strip()
            subprocess.run(
                [
                    "docker",
                    "compose",
                    "build",
                    "--build-arg",
                    f"GIT_COMMIT_HASH={self.revision}",
                    "--build-arg",
                    f"GIT_COMMIT_MESSAGE={subject}",
                    "api",
                    *([] if rehearsal_only else ["worker"]),
                    "web",
                ],
                check=True,
            )

    def migration_mode(self) -> str:
        # The production overlay otherwise pulls even when the image exists locally.
        run = ("compose", "run", "--pull", "never", "--no-deps")
        mode = docker(
            *run, "--rm", "migrate", "python", "-m", "squid.core.persistence.migration_mode", "--include-current"
        )
        if mode not in {"current", "online", "maintenance"}:
            msg = f"Unexpected migration mode: {mode!r}"
            raise RuntimeError(msg)
        return mode

    def rehearse(self) -> None:
        """Exercise the candidate on a fresh isolated snapshot before touching live services."""
        subprocess.run(
            [
                "timeout",
                "--kill-after=30s",
                "30m",
                "bash",
                str(Path(__file__).with_name("smoke.sh")),
                *self.images,
                compose_container("db"),
            ],
            check=True,
        )

    def start_web(self) -> None:
        # The website needs only the target API name until it receives traffic.
        api, web = self.containers
        docker(
            "compose",
            "run",
            "--pull",
            "never",
            "--no-deps",
            "-dT",
            "--name",
            web,
            "-e",
            f"API_INTERNAL_URL=http://{api}:{self.port}",
            "web",
        )

    def stage(self) -> None:
        run = ("compose", "run", "--pull", "never", "--no-deps")
        docker(*run, "--rm", "migrate")
        docker(*run, "-dT", "--name", self.api_container, "api")
        docker("update", "--restart", "unless-stopped", *self.containers)

    def check(self) -> None:
        api, web = self.containers
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            status = docker("inspect", "--format", "{{.State.Status}} {{.State.Health.Status}}", api, web)
            if status.splitlines() == ["running healthy"] * 2:
                # Cold catalogue queries can exceed the website's API timeout.
                for attempt in range(3):
                    try:
                        docker(
                            "exec",
                            web,
                            "bun",
                            "-e",
                            """
                            for (const url of [process.env.API_INTERNAL_URL + "/readyz", "http://127.0.0.1:4321/"]) {
                                const response = await fetch(url, {signal: AbortSignal.timeout(20000), redirect: "manual"});
                                if (response.status !== 200) throw new Error(url + " returned " + response.status);
                                await response.arrayBuffer();
                            }
                            """,
                        )
                    except subprocess.CalledProcessError:
                        if attempt == 2:
                            raise
                        time.sleep(2)
                    else:
                        return
            if "exited" in status or "unhealthy" in status:
                break
            time.sleep(2)
        msg = f"Check docker logs for {api} and {web}"
        raise RuntimeError(msg)

    def route(self, *, maintenance: bool = False) -> None:
        api, web = self.containers
        routes = f"""reverse_proxy @api {api}:{self.port} {{
    header_down X-Squid-Slot {self.slot}
}}
reverse_proxy {web}:4321 {{
    header_down X-Squid-Slot {self.slot}
}}
"""
        if maintenance:
            routes = """header Retry-After 60
header Cache-Control "no-store"
respond "Database maintenance in progress. Please retry in a minute." 503
"""
        replace(ROUTES, routes)
        docker("exec", gateway(), "caddy", "reload", "--config", "/etc/caddy/Caddyfile")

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
    maintenance: bool = False
    events: list[str] = field(default_factory=list)

    def record(self, action: str, release: Release) -> None:
        now = datetime.now(UTC).isoformat(timespec="seconds")
        self.events = [*self.events[-19:], f"{now} {action} {release.slot} {release.revision}"]

    @classmethod
    def load(cls, port: int) -> Self:
        if HISTORY.exists():
            data = json.loads(HISTORY.read_text())
            for key in ("current", "previous", "pending", "retired"):
                if data[key]:
                    data[key] = Release(**data[key])
            return cls(**data)
        # One-time adoption keeps the running HTTP pair available for rollback.
        api, web = (
            docker("inspect", "--format", "{{.Name}}", compose_container(service)).lstrip("/")
            for service in ("api", "web")
        )
        return cls(
            Release(
                "initial",
                "squid-bootstrap-bot:rollback",
                "squid-bootstrap-worker:rollback",
                "local",
                port,
                "local",
                api,
                web,
            )
        )

    def show(self, service: str | None) -> None:
        containers = {"api": self.current.api_container, "web": self.current.web_container}
        if service:
            container = containers.get(service) or compose_container(service)
            os.execlp("docker", "docker", "logs", "--tail", "100", "--follow", container)
        print(f"Serving {self.current.slot} {self.current.revision} ({self.phase})")
        if self.previous:
            print(f"Rollback {self.previous.slot} {self.previous.revision}")
        if self.current.local_channel:
            print("Local build active until the production channel changes")
        if self.blocked:
            print("Holding a reverted release until the production channel changes")
        for event in reversed(self.events):
            print(event)
        for name in ("api", "web", "bot", "worker"):
            container = containers.get(name) or docker("compose", "ps", "-q", name)
            health = (
                docker("inspect", "--format", "{{.State.Status}} {{.State.Health.Status}}", container)
                if container
                else "missing"
            )
            print(name, health)

    def discard(self, release: Release) -> None:
        existing = docker("ps", "-a", "--format", "{{.Names}}").splitlines()
        if created := [name for name in release.containers if name in existing]:
            docker("rm", "-f", *created)
        keep = set(self.current.images)
        if self.previous:
            keep.update(self.previous.images)
        for image in release.images:
            if image not in keep and image != "local":
                # Never prune shared Docker storage or force removal of a referenced image.
                subprocess.run(["docker", "image", "rm", image], check=False)

    def save(self) -> None:
        replace(HISTORY, json.dumps(asdict(self), indent=2) + "\n")

    def recover(self) -> None:
        if self.pending:
            print("Restoring the last known good release", self.current.slot)
            if self.maintenance:
                docker("start", self.current.api_container)
                if self.phase != "singletons":
                    self.current.configure()
                    docker("compose", "start", "bot", "worker")
            routed = self.phase in ("routing", "singletons")
            if self.maintenance or routed:
                self.current.route()
                self.maintenance = False
            # Avoid cutting traffic back to a known broken release every five minutes.
            if routed and self.pending != self.previous and self.pending.local_channel is None:
                self.blocked = self.pending.images
            if self.phase == "singletons":
                self.current.singletons(restore=True)
            if self.pending == self.previous:
                docker("stop", *self.pending.containers)
            else:
                self.discard(self.pending)
            self.record("reverted", self.pending)
            self.pending = None
            self.phase = "idle"
            self.save()
        if self.phase == "draining" and self.previous:
            time.sleep(30)
            docker("stop", *self.previous.containers)
            self.phase = "idle"
            self.save()
        if self.retired:
            self.discard(self.retired)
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
                target.prepare()
                mode = target.migration_mode()
                if mode != "current":
                    try:
                        target.rehearse()
                    except subprocess.CalledProcessError:
                        # Repeated snapshot restores would consume the host between polls.
                        if target.local_channel is None:
                            self.blocked = target.images
                        raise
                target.start_web()
                if mode == "maintenance":
                    print("Stopping database clients for incompatible migrations", flush=True)
                    self.maintenance = True
                    self.save()
                    docker("compose", "stop", "bot", "worker")
                    self.current.route(maintenance=True)
                    docker("stop", self.current.api_container)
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

        self.maintenance = False
        old = self.current
        self.retired = None if rollback else self.previous
        self.previous = old
        self.current = target
        self.pending = None
        self.record("rollback" if rollback else "deployed", target)
        self.phase = "draining"
        # A local build may have replaced a release that was already held.
        channel = old.local_channel or old.images
        self.blocked = channel if rollback and channel != target.images else None
        self.save()
        print("Serving", target.slot)
        self.recover()


def operate(command: str, service: str | None) -> None:
    settings = dict(
        line.split("=", 1) for line in docker("compose", "config", "--environment").splitlines() if "=" in line
    )
    port = int(settings.get("SQUID_API_PORT", "8000"))
    deployment = Deployment.load(port)
    if command in ("logs", "status"):
        deployment.show(service)
        return
    files = settings.get("COMPOSE_FILE", "")
    separator = settings.get("COMPOSE_PATH_SEPARATOR", ":")
    if "deploy/compose.edge.yml" not in files.split(separator) or not ROUTES.exists():
        msg = "Install the edge overlay and gateway mount before enabling deployments"
        raise RuntimeError(msg)
    if not HISTORY.exists() and command in ("deploy", "deploy-local"):
        for name, image in (("bot", deployment.current.app), ("worker", deployment.current.worker)):
            source = docker("inspect", "--format", "{{.Image}}", compose_container(name))
            docker("tag", source, image)
    os.environ["COMPOSE_FILE"] = files + separator + "deploy/compose.production.yml"
    if command == "rehearse":
        target = dataclasses.replace(deployment.current, slot=f"rehearse-{secrets.token_hex(4)}").from_checkout()
        try:
            target.prepare(rehearsal_only=True)
            target.rehearse()
        finally:
            subprocess.run(["docker", "image", "rm", target.app, target.web], check=False)
        return
    site = settings["SITE_URL"].rstrip("/")
    # Recover interrupted deployments even if the registry is unavailable.
    deployment.recover()
    if command == "rollback":
        if not deployment.previous:
            msg = "No previous release"
            raise RuntimeError(msg)
        target = deployment.previous
    else:
        target = Release.published(deployment.current, port)
        if command == "deploy-local":
            target = target.from_checkout()
        elif command == "retry" and target.images != deployment.blocked:
            msg = "The production channel no longer matches a held release"
            raise RuntimeError(msg)
        elif target.images == deployment.current.images or (
            command == "deploy" and target.images in (deployment.blocked, deployment.current.local_channel)
        ):
            print("Keeping", deployment.current.revision)
            return
    docker("exec", gateway(), "test", "-f", "/etc/caddy/squid/active.caddy")
    deployment.deploy(target, site, rollback=command == "rollback")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("deploy", "deploy-local", "rehearse", "retry", "rollback", "status"):
        commands.add_parser(command)
    commands.add_parser("logs").add_argument("service", choices=("api", "web", "bot", "worker"))
    args = parser.parse_args()
    if args.command in ("status", "logs"):
        operate(args.command, getattr(args, "service", None))
        return
    STATE.mkdir(exist_ok=True)
    with (STATE / "pull.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            # Scheduled polls may overlap a manual deployment or gateway restart.
            parser.exit(0 if args.command == "deploy" else 1, "Deployment in progress\n")
        operate(args.command, None)


if __name__ == "__main__":
    main()
