import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]


class InstanceGuardTests(unittest.TestCase):
    def test_second_bot_process_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            env = os.environ.copy()
            env["HOME"] = str(home)
            env["PYTHONPATH"] = str(REPO)
            code = (
                "from instance_guard import acquire_bot_lock; acquire_bot_lock(); "
                "import time; print('LOCKED', flush=True); time.sleep(10)"
            )
            first = subprocess.Popen(
                [sys.executable, "-c", code], env=env,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            try:
                self.assertEqual(first.stdout.readline().strip(), "LOCKED")
                second = subprocess.run(
                    [sys.executable, "-c", code], env=env,
                    capture_output=True, text=True, timeout=5,
                )
                self.assertEqual(second.returncode, 73)
                self.assertIn("Другой экземпляр", second.stderr)
            finally:
                first.terminate()
                first.wait(timeout=5)
                first.stdout.close()
                first.stderr.close()


if __name__ == "__main__":
    unittest.main()
