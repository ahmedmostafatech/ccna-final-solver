"""Exercise progress and the launcher's cooperative Stop and Close paths."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest

import gui


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.app = gui.SolverGUI(smoke_test=True)
        self.app.update()
        self.addCleanup(self.close_if_open)

    def close_if_open(self):
        if not self.app.closing:
            self.app.close_window()

    def test_layout_and_live_totals(self):
        app = self.app
        self.assertEqual(app.title(), "CCNA Final Exam Solver")
        self.assertEqual(app.bank_label.cget("text"), "172 questions loaded")
        self.assertEqual(app.setup_button.cget("text"), "Setup Environment")
        self.assertEqual(app.chrome_button.cget("text"), "Open Chrome (9222)")
        self.assertEqual(app.solver_button.cget("text"), "Start Solver")
        for line in ("EXAM_TOTAL=4", "[Q2] score=100.0 selected=1", "[Q2] score=100.0 selected=1",
                     "[Q3] MANUAL image", "ACTION Q3 submit"):
            app._record_solver_line(line)
        self.assertEqual(app.processed_label.cget("text"), "2 / 4")
        self.assertEqual(app.matched_label.cget("text"), "1")
        self.assertEqual(app.unmatched_label.cget("text"), "1")
        self.assertAlmostEqual(app.progress_bar.get(), .5)

    def verify_stop(self, *, closing):
        # This short-lived child only waits for its private stop file.
        with TemporaryDirectory() as name:
            stop_file = Path(name) / "stop.json"
            child = subprocess.Popen([sys.executable, "-c",
                "import sys,time,pathlib\n"
                "limit=time.monotonic()+5\n"
                "while not pathlib.Path(sys.argv[1]).exists():\n"
                "    if time.monotonic()>limit: sys.exit(1)\n"
                "    time.sleep(.02)\n"
                "sys.exit(130)", str(stop_file)])
            self.app.solver_process = child
            self.app.stop_file = stop_file
            if closing:
                self.app.close_window()
            else:
                self.app.toggle_solver()
            self.assertTrue(self.app.stop_requested.is_set())
            self.assertEqual(child.wait(timeout=6), 130)
            for _ in range(50):
                if not stop_file.exists():
                    break
                time.sleep(.02)
            self.assertFalse(stop_file.exists())

    def test_stop_requests_cooperative_exit(self):
        self.verify_stop(closing=False)

    def test_close_requests_cooperative_exit(self):
        self.verify_stop(closing=True)
