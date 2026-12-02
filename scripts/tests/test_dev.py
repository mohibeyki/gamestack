"""Exercise the launcher with fake processes only; never start a server."""

import os
import shutil
import signal
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from scripts import dev


class DevLauncherTests(unittest.TestCase):
    commands = [("API", ["fake-api"], dev.ROOT), ("frontend", ["fake-ui"], dev.ROOT)]

    @patch.object(dev.os, "killpg")
    @patch.object(dev.subprocess, "Popen")
    def test_both_start_and_failure_stops_both_groups(self, popen, killpg):
        api, ui = Mock(pid=123), Mock(pid=456)
        api.poll.return_value = None
        ui.poll.return_value = 2
        popen.side_effect = [api, ui]
        self.assertEqual(dev.supervise(self.commands), 2)
        self.assertEqual(popen.call_count, 2)
        self.assertTrue(all(c.kwargs["start_new_session"] for c in popen.call_args_list))
        killpg.assert_any_call(123, signal.SIGTERM)
        killpg.assert_any_call(456, signal.SIGTERM)

    @patch.object(dev.os, "killpg")
    @patch.object(dev.subprocess, "Popen")
    def test_partial_startup_failure_cleans_up(self, popen, killpg):
        api = Mock(pid=123)
        popen.side_effect = [api, OSError("frontend missing")]
        with self.assertRaises(OSError):
            dev.supervise(self.commands)
        killpg.assert_any_call(123, signal.SIGTERM)

    @patch.object(dev.os, "killpg")
    @patch.object(dev.subprocess, "Popen")
    @patch.object(dev.time, "sleep")
    def test_ctrl_c_stops_both_and_restores_handler(self, sleep, popen, killpg):
        api, ui = Mock(pid=123), Mock(pid=456)
        api.poll.return_value = ui.poll.return_value = None
        popen.side_effect = [api, ui]
        original = signal.getsignal(signal.SIGINT)
        sleep.side_effect = lambda _: signal.getsignal(signal.SIGINT)(signal.SIGINT, None)
        self.assertEqual(dev.supervise(self.commands), 130)
        self.assertEqual(signal.getsignal(signal.SIGINT), original)
        killpg.assert_any_call(123, signal.SIGTERM)
        killpg.assert_any_call(456, signal.SIGTERM)

    @unittest.skipUnless(shutil.which("just"), "just is not installed")
    def test_just_dev_dispatches_to_launcher_without_starting_it(self):
        # Execute the actual recipe with a harmless Python shim. This catches
        # unsupported just flags that --dry-run cannot catch in nested recipes.
        with tempfile.TemporaryDirectory() as directory:
            shim = Path(directory) / "python3"
            shim.write_text('#!/bin/sh\nprintf "launcher-args: %s\\n" "$*"\n')
            shim.chmod(0o755)
            env = {**os.environ, "PATH": directory + os.pathsep + os.environ["PATH"]}
            result = subprocess.run(
                [shutil.which("just"), "--justfile", str(dev.ROOT / "justfile"), "dev"],
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("launcher-args: scripts/dev.py", result.stdout)

    @patch.object(dev.os, "killpg")
    def test_stubborn_child_is_killed(self, killpg):
        child = Mock(pid=123)
        child.wait.side_effect = [subprocess.TimeoutExpired("fake", 5), 0]
        dev.stop_children([child])
        self.assertEqual(killpg.call_args_list, [call(123, signal.SIGTERM), call(123, signal.SIGKILL)])

    @patch.object(dev, "start_database", return_value=0)
    @patch.object(dev.subprocess, "Popen")
    @patch.object(dev.subprocess, "run", side_effect=subprocess.CalledProcessError(3, "alembic"))
    @patch.object(dev.shutil, "which", return_value="corepack")
    @patch.object(dev.Path, "exists", return_value=True)
    @patch.object(dev.Path, "is_dir", return_value=True)
    def test_failed_migration_never_starts_servers(self, _is_dir, _exists, _which, _run, popen, _database):
        self.assertEqual(dev.main(), 3)
        popen.assert_not_called()

    @patch.object(dev, "start_database", return_value=0)
    @patch.object(dev.subprocess, "run", side_effect=subprocess.CalledProcessError(3, "alembic"))
    @patch.object(dev.shutil, "which", return_value="corepack")
    @patch.object(dev.Path, "exists", return_value=True)
    @patch.object(dev.Path, "is_dir", return_value=True)
    def test_dev_sign_in_defaults_off_unless_shell_or_dotenv_sets_it(self, _is_dir, _exists, _which, _run, _database):
        with patch.object(dev, "dotenv_keys", return_value=set()):
            with patch.dict(os.environ, {}, clear=True):
                dev.main()
                self.assertEqual(os.environ["GAMESTACK_AUTH"], "none")
                self.assertEqual(os.environ["GAMESTACK_COOKIE_SECURE"], "false")
            with patch.dict(os.environ, {"GAMESTACK_AUTH": "accounts"}, clear=True):
                dev.main()
                self.assertEqual(os.environ["GAMESTACK_AUTH"], "accounts")
        # Set in .env: the backend reads it from there, so the launcher must not override it.
        with patch.object(dev, "dotenv_keys", return_value={"GAMESTACK_AUTH"}), patch.dict(os.environ, {}, clear=True):
            dev.main()
            self.assertNotIn("GAMESTACK_AUTH", os.environ)
            self.assertEqual(os.environ["GAMESTACK_COOKIE_SECURE"], "false")

    @patch.object(dev.shutil, "which", return_value="docker")
    @patch.object(dev.subprocess, "run")
    def test_database_start_says_when_docker_is_not_running(self, run, _which):
        run.return_value = Mock(returncode=1)
        with patch("sys.stderr") as stderr:
            self.assertEqual(dev.start_database(), 1)
        self.assertIn("Docker is not running", "".join(c.args[0] for c in stderr.write.call_args_list))
        run.assert_called_once()

    @patch.object(dev.shutil, "which", return_value="docker")
    @patch.object(dev.subprocess, "run")
    def test_database_start_waits_for_the_compose_service(self, run, _which):
        run.return_value = Mock(returncode=0)
        self.assertEqual(dev.start_database(), 0)
        self.assertEqual(run.call_args_list[-1].args[0], ["docker", "compose", "up", "-d", "--wait", "db"])

    def test_dotenv_keys_reads_names_and_skips_comments(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, ".env").write_text("# GAMESTACK_AUTH=none\nGAMESTACK_AUTH=accounts\n\nX = 1\n", encoding="utf-8")
            with patch.object(dev, "ROOT", Path(tmp)):
                self.assertEqual(dev.dotenv_keys(), {"GAMESTACK_AUTH", "X"})
            with patch.object(dev, "ROOT", Path(tmp, "missing")):
                self.assertEqual(dev.dotenv_keys(), set())


if __name__ == "__main__":
    unittest.main()
