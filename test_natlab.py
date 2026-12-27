"""CI must distinguish an unavailable router lab from a successful run."""
import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import natlab


class Prerequisites(unittest.TestCase):
    def test_missing_tools(self):
        with patch.object(natlab.sys, "platform", "linux"), \
                patch.object(natlab.os, "geteuid", return_value=0, create=True), \
                patch.object(natlab.shutil, "which", return_value=None):
            with redirect_stdout(io.StringIO()) as out:
                natlab.main([])
            self.assertIn("SKIPPED", out.getvalue())
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as failure:
                natlab.main(["--required"])
            self.assertNotEqual(failure.exception.code, 0)
