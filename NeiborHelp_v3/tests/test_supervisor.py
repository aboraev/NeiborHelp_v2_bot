import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
SUPERVISOR = REPO / "supervisor.py"


class SupervisorIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.log = self.root / "child.log"
        self.project = self.root / "project"
        self.project.mkdir()
        (self.project / "supervisor.py").write_bytes(SUPERVISOR.read_bytes())

    def tearDown(self):
        self.temp.cleanup()

    def env(self):
        env = os.environ.copy()
        env["HOME"] = str(self.home)
        return env

    def launch(self, *args):
        return subprocess.Popen(
            [sys.executable, str(self.project / "supervisor.py"), *args],
            cwd=self.project,
            env=self.env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

    def test_restarts_exited_child_and_obeys_test_limit(self):
        (self.project / "bot.py").write_text(
            "from pathlib import Path\n"
            f"p=Path({str(self.log)!r})\n"
            "with p.open('a') as f: f.write('start\\n')\n"
            "raise SystemExit(1)\n",
            encoding="utf-8",
        )
        proc = self.launch("--retry-delay", "0", "--max-retry-delay", "0", "--max-restarts", "2")
        output, _ = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 1, output)
        self.assertEqual(self.log.read_text().splitlines(), ["start", "start", "start"])

    def test_ctrl_c_stops_child_without_restarting(self):
        (self.project / "bot.py").write_text(
            "import signal, time\n"
            "from pathlib import Path\n"
            f"p=Path({str(self.log)!r})\n"
            "def stop(sig, frame):\n"
            "    with p.open('a') as f: f.write('child-stop\\n')\n"
            "    raise SystemExit(0)\n"
            "signal.signal(signal.SIGINT, stop)\n"
            "with p.open('a') as f: f.write('start\\n')\n"
            "while True: time.sleep(.05)\n",
            encoding="utf-8",
        )
        proc = self.launch("--retry-delay", "0.05")
        deadline = time.time() + 5
        while time.time() < deadline and not self.log.exists():
            time.sleep(.03)
        self.assertTrue(self.log.exists(), "child did not start")
        proc.send_signal(2)  # SIGINT to supervisor; supervisor forwards it to child.
        output, _ = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 0, output)
        lines = self.log.read_text().splitlines()
        self.assertEqual(lines.count("start"), 1, output)
        self.assertIn("child-stop", lines)

    def test_child_termination_is_restarted(self):
        pid_file = self.root / "child.pid"
        (self.project / "bot.py").write_text(
            "import os, time\n"
            "from pathlib import Path\n"
            f"log=Path({str(self.log)!r}); pid=Path({str(pid_file)!r})\n"
            "with log.open('a') as f: f.write('start\\n')\n"
            "pid.write_text(str(os.getpid()))\n"
            "while True: time.sleep(.05)\n",
            encoding="utf-8",
        )
        proc = self.launch("--retry-delay", "0.05")
        try:
            deadline = time.time() + 5
            while time.time() < deadline and not pid_file.exists():
                time.sleep(.03)
            self.assertTrue(pid_file.exists(), "child did not start")
            os.kill(int(pid_file.read_text()), 9)  # SIGKILL only the bot child.
            deadline = time.time() + 5
            while time.time() < deadline and len(self.log.read_text().splitlines()) < 2:
                time.sleep(.03)
            self.assertGreaterEqual(len(self.log.read_text().splitlines()), 2, "watchdog did not restart child")
        finally:
            proc.send_signal(2)
            proc.communicate(timeout=10)


if __name__ == "__main__":
    unittest.main()
