# -*- coding: utf-8 -*-
"""Regression tests for the free-tier cross-process gate.

The historical bug: the gate used an O_EXCL lock file whose release depended
on the holder process calling unlink() on graceful exit. A crashed/killed
process left the file behind and every new task stalled ~5 minutes until the
mtime-based stale reclaim (900 s) kicked in.

The fix uses an OS-level lock (flock / msvcrt.locking) that the kernel
releases automatically when the holder dies, plus a mtime heartbeat so the
legacy stale-file fallback can never evict a live holder.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

from pptquiz import config, scheduler


class GateTestBase(unittest.TestCase):
    def setUp(self):
        self._old_tier = os.environ.get("PPTVS_LLM_TIER")
        os.environ["PPTVS_LLM_TIER"] = "free"
        self.tasks_dir = Path(tempfile.mkdtemp(prefix="pptquiz-gate-"))
        self._old_tasks_dir = config.TASKS_DIR
        config.TASKS_DIR = self.tasks_dir
        self._old_gate_path = scheduler._GATE_PATH
        scheduler._GATE_PATH = None
        self.lock_path = self.tasks_dir / ".free-tier.lock"

    def tearDown(self):
        scheduler._GATE_PATH = self._old_gate_path
        config.TASKS_DIR = self._old_tasks_dir
        if self._old_tier is None:
            os.environ.pop("PPTVS_LLM_TIER", None)
        else:
            os.environ["PPTVS_LLM_TIER"] = self._old_tier
        shutil.rmtree(self.tasks_dir, ignore_errors=True)


class GateBehaviourTest(GateTestBase):
    def test_gate_none_when_paid(self):
        os.environ["PPTVS_LLM_TIER"] = "paid"
        self.assertIsNone(scheduler._acquire_gate(timeout=1.0))
        self.assertFalse(self.lock_path.exists())

    def test_gate_acquires_and_releases(self):
        gate = scheduler._acquire_gate(timeout=5.0)
        self.assertIsNotNone(gate)
        self.assertTrue(self.lock_path.exists())
        scheduler._release_gate(gate)
        deadline = time.time() + 2.0
        while self.lock_path.exists() and time.time() < deadline:
            time.sleep(0.05)
        self.assertFalse(self.lock_path.exists())

    def test_second_acquire_within_same_process_blocked(self):
        gate = scheduler._acquire_gate(timeout=5.0)
        try:
            with self.assertRaises(RuntimeError):
                scheduler._acquire_gate(timeout=0.3)
        finally:
            scheduler._release_gate(gate)
        gate2 = scheduler._acquire_gate(timeout=5.0)
        self.assertIsNotNone(gate2)
        scheduler._release_gate(gate2)

    def test_heartbeat_keeps_lock_fresh(self):
        old_interval = scheduler._GATE_HEARTBEAT
        scheduler._GATE_HEARTBEAT = 0.2
        try:
            gate = scheduler._acquire_gate(timeout=5.0)
            self.assertIsNotNone(gate)
            before = self.lock_path.stat().st_mtime
            time.sleep(1.0)
            after = self.lock_path.stat().st_mtime
            self.assertGreater(after, before)
        finally:
            scheduler._GATE_HEARTBEAT = old_interval
            scheduler._release_gate(gate)

    def test_stale_reclaim_only_after_quiet_period(self):
        self.lock_path.write_text("999999 0.0\n")
        old = time.time() - (scheduler._GATE_STALE + 60)
        os.utime(str(self.lock_path), (old, old))
        gate = scheduler._acquire_gate(timeout=5.0)
        self.assertIsNotNone(gate)
        scheduler._release_gate(gate)


class CrashedHolderTest(GateTestBase):
    """The actual incident: holder dies hard, next task must not stall."""

    _CHILD = textwrap.dedent(
        """
        import os, sys
        sys.path.insert(0, {root!r})
        from pptquiz import config, scheduler
        config.TASKS_DIR = {tasks!r}
        scheduler._GATE_PATH = None
        gate = scheduler._acquire_gate(timeout=5.0)
        assert gate is not None, "child failed to acquire the gate"
        # Simulate a hard crash: no cleanup, no atexit, no GC.
        os._exit(1)
        """
    )

    def test_gate_survives_hard_crash(self):
        repo_root = str(Path(scheduler.__file__).parent.parent)
        child = self._CHILD.format(root=repo_root, tasks=str(self.tasks_dir))
        proc = subprocess.run(
            [sys.executable, "-c", child],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 1, proc.stderr)  # died holding the gate
        self.assertTrue(self.lock_path.exists())  # crash leaves the file behind
        # Kernel released the OS lock when the child died, so acquiring
        # must succeed immediately instead of stalling minutes.
        gate = scheduler._acquire_gate(timeout=10.0)
        self.assertIsNotNone(gate, "crashed holder left the gate locked")
        scheduler._release_gate(gate)


if __name__ == "__main__":
    unittest.main()
