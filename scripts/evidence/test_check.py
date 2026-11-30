"""The normal npm entry point refuses an incomplete or candidate-owned installation."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class ReleaseCheckTest(unittest.TestCase):
    def test_malformed_installation_fails_closed(self):
        for path in ("relative.json", str(Path("package.json").resolve())):
            with self.subTest(path=path):
                result = subprocess.run(["npm", "run", "check"], env={**os.environ, "LOGGIFY_ALIGN_INSTALLATION":path},
                                        capture_output=True, timeout=20)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"installation", result.stderr.lower())

    def test_unknown_option_refused_before_dispatch(self):
        with tempfile.TemporaryDirectory() as temp:
            config=Path(temp)/"config.json"
            config.write_text('{"command":"candidate"}')
            result=subprocess.run(["npm","run","check"],env={**os.environ,"LOGGIFY_ALIGN_INSTALLATION":str(config)},
                                  capture_output=True,timeout=20)
            self.assertNotEqual(result.returncode,0)
            self.assertIn(b"Invalid release installation",result.stderr)
