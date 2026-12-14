"""Development supervisor for the API, bot, and database worker processes."""

import argparse
import signal
import subprocess
import sys
import time
from collections.abc import Sequence
from types import FrameType

PROCESS_MODULES = ("squid.api.app", "squid.bot.app", "squid.worker.app")


def _interrupt(_signum: int, _frame: FrameType | None) -> None:
    # A launcher may forward the terminal's interrupt a second time during cleanup.
    for process_signal in (signal.SIGINT, signal.SIGTERM):
        signal.signal(process_signal, signal.SIG_IGN)
    raise KeyboardInterrupt


def supervise(commands: Sequence[Sequence[str]]) -> int:
    """Run child commands together and stop every sibling when one exits.

    Return the first exit code observed, or 130 if interrupted. During shutdown,
    terminate each live child, then wait up to ten seconds per child before
    killing it. Commands must contain an executable and its separate arguments.
    """
    processes: list[subprocess.Popen[bytes]] = []
    try:
        # On Unix only the supervisor receives the terminal's Ctrl-C.
        processes.extend(subprocess.Popen(command, start_new_session=sys.platform != "win32") for command in commands)
        while True:
            for process in processes:
                exit_code = process.poll()
                if exit_code is not None:
                    return exit_code
            time.sleep(0.2)
    except KeyboardInterrupt:
        return 130
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            if process.poll() is None:
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", help="Run the sample API, catalogue and Discord preview")
    args = parser.parse_args()
    for process_signal in (signal.SIGINT, signal.SIGTERM):
        signal.signal(process_signal, _interrupt)
    if args.demo:
        return supervise(
            (
                (sys.executable, "-m", "scripts.dev_api"),
                (sys.executable, "-m", "scripts.ui_preview"),
                ("bun", "--cwd", "web", "scripts/dev.ts", "--api"),
            )
        )
    return supervise(tuple((sys.executable, "-m", module) for module in PROCESS_MODULES))


if __name__ == "__main__":
    raise SystemExit(main())
