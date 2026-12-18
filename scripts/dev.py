import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".venv/bin/python"


def dotenv_keys():
    try:
        lines = (ROOT / ".env").read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    return {
        line.split("=", 1)[0].strip()
        for line in lines
        if "=" in line and not line.lstrip().startswith("#")
    }


def stop_children(children):

    for child in children:
        try:
            os.killpg(child.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + 5
    for child in children:
        try:
            child.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            pass
    for child in children:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        child.wait()


def supervise(commands):
    children = []
    stopping = False

    def request_stop(_signum, _frame):
        nonlocal stopping
        stopping = True

    previous = {
        sig: signal.signal(sig, request_stop) for sig in (signal.SIGINT, signal.SIGTERM)
    }
    try:
        for name, command, cwd in commands:
            if stopping:
                return 130
            print(f"Starting {name}…", flush=True)
            children.append(subprocess.Popen(command, cwd=cwd, start_new_session=True))
        print(
            "\nGamestack → http://localhost:5173\nAPI → http://127.0.0.1:8000\nCtrl-C stops both servers.\n",
            flush=True,
        )
        while not stopping:
            for (name, _, _), child in zip(commands, children):
                code = child.poll()
                if code is not None:
                    print(
                        f"{name} exited ({code}); stopping both servers.",
                        file=sys.stderr,
                    )
                    return code if code > 0 else 1
            time.sleep(0.1)
        return 130
    finally:
        stop_children(children)
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def start_database():
    if not shutil.which("docker"):
        print(
            "Docker is not installed. Gamestack needs it for its PostgreSQL database.",
            file=sys.stderr,
        )
        return 1
    if subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        print(
            "Docker is not running. Start Docker, then run this again: the database runs in a container.",
            file=sys.stderr,
        )
        return 1
    return subprocess.run(
        ["docker", "compose", "up", "-d", "--wait", "db"], cwd=ROOT
    ).returncode


def main():
    if sys.argv[1:] == ["db"]:
        return start_database()
    if not PYTHON.exists() or not shutil.which("corepack"):
        print(
            "Missing dev dependencies. Install uv, Node/Corepack, then run `just setup`.",
            file=sys.stderr,
        )
        return 1
    if not (ROOT / "frontend/node_modules").is_dir():
        print(
            "Frontend dependencies are missing. Run `just setup` first.",
            file=sys.stderr,
        )
        return 1

    for key, default in (
        ("GAMESTACK_AUTH", "none"),
        ("GAMESTACK_COOKIE_SECURE", "false"),
    ):
        if key not in os.environ and key not in dotenv_keys():
            os.environ[key] = default
    if code := start_database():
        return code
    try:
        subprocess.run(
            [str(PYTHON), "-m", "app.migrate"], cwd=ROOT / "backend", check=True
        )
        return supervise(
            [
                (
                    "API",
                    [
                        str(PYTHON),
                        "-m",
                        "uvicorn",
                        "app.main:app",
                        "--host",
                        "127.0.0.1",
                        "--port",
                        "8000",
                        "--reload",
                    ],
                    ROOT / "backend",
                ),
                ("frontend", ["corepack", "pnpm", "dev"], ROOT / "frontend"),
            ]
        )
    except subprocess.CalledProcessError as exc:
        return exc.returncode
    except OSError as exc:
        print(f"Could not start development servers: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
