# -*- coding: utf-8 -*-
"""Tier-aware task scheduler.

free: one task at a time, a forced gap between task starts, and a
      cross-process lock file so two server instances cannot overlap.
paid: N tasks at a time, no forced gap. A per-scope quota prevents one user
      from occupying every slot.
"""
import os
import sys
import threading
import time
from pathlib import Path

from . import config

try:  # POSIX
    import fcntl

    def _lock_fd(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock_fd(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)

except ImportError:  # Windows
    import msvcrt

    def _lock_fd(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

    def _unlock_fd(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


_STATE_LOCK = threading.Lock()
_SEMAPHORES = {}
_ACTIVE = {}
_LAST_START = 0.0
_WORKERS = 0
_GATE_PATH = None
# The holder refreshes the lock file mtime so a waiter can tell a live
# holder from a crashed one (used only as a last-resort fallback on
# filesystems where OS locks are unreliable).
_GATE_HEARTBEAT = 60.0
_GATE_STALE = 900.0


def _gate_path() -> Path:
    global _GATE_PATH
    if _GATE_PATH is None:
        _GATE_PATH = Path(config.TASKS_DIR) / ".free-tier.lock"
    return _GATE_PATH


def _semaphore(scope: str, quota: int):
    key = (scope, quota)
    with _STATE_LOCK:
        sem = _SEMAPHORES.get(key)
        if sem is None:
            sem = threading.BoundedSemaphore(quota)
            _SEMAPHORES[key] = sem
        return sem


def _start_heartbeat(path: Path, stop: threading.Event):
    def beat():
        while not stop.wait(_GATE_HEARTBEAT):
            try:
                os.utime(str(path))
            except OSError:
                return

    thread = threading.Thread(target=beat, name="pptquiz-gate-heartbeat", daemon=True)
    thread.start()
    return thread


def _acquire_gate(timeout: float = 300.0):
    """Cross-process exclusive lock for the free tier. None means not needed.

    Uses an OS-level lock (flock / msvcrt.locking) so the kernel releases it
    automatically when the holding process dies for any reason, including
    SIGKILL or a crash — no stale lock file can survive.
    Returns the open fd to pass to _release_gate().
    """
    if config.llm_tier() != "free":
        return None
    path = _gate_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + timeout
    while True:
        fd = None
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o644)
            _lock_fd(fd)
        except OSError as exc:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
                fd = None
            # Last-resort fallback for filesystems with broken OS-lock
            # semantics: only reclaim when the mtime has been quiet far
            # beyond the heartbeat interval (a live holder refreshes it).
            try:
                age = time.time() - path.stat().st_mtime
            except OSError:
                age = 0
                if age > _GATE_STALE:
                    try:
                        path.unlink()
                    except OSError:
                        pass
            if time.time() >= deadline:
                raise RuntimeError("免费档跨进程锁等待超时：%s" % path)
            time.sleep(0.1)
            continue
        # Lock acquired: keep the fd open for the whole task; write pid/time
        # for diagnostics only.
        try:
            os.ftruncate(fd, 0)
            os.write(fd, ("%s %.3f\n" % (os.getpid(), time.time())).encode("ascii"))
        except OSError:
            pass
        stop = threading.Event()
        _start_heartbeat(path, stop)
        return (fd, stop)


def _release_gate(gate):
    if gate is None:
        return
    fd, stop = gate
    stop.set()
    try:
        _unlock_fd(fd)
    except OSError:
        pass
    try:
        os.close(fd)
    except OSError:
        pass
    try:
        _gate_path().unlink(missing_ok=True)
    except OSError:
        pass


def _wait_task_gap():
    global _LAST_START
    gap = config.task_gap_seconds()
    if gap <= 0:
        return
    with _STATE_LOCK:
        wait = _LAST_START + gap - time.time()
        if wait > 0:
            time.sleep(wait)
        _LAST_START = time.time()


def _set_active(scope: str, delta: int):
    with _STATE_LOCK:
        value = _ACTIVE.get(scope, 0) + delta
        _ACTIVE[scope] = max(0, value)


def _worker_loop(run_task, task_queue, index: int):
    while True:
        item = task_queue.get()
        if isinstance(item, tuple):
            task_id, scope = item
        else:
            task_id, scope = item, config.DEFAULT_SCOPE
        sem = _semaphore(scope, config.tenant_parallel())
        sem.acquire()
        _set_active(scope, 1)
        gate = None
        try:
            _wait_task_gap()
            gate = _acquire_gate()
        except Exception as exc:
            print("scheduler gate degraded: %s" % exc, file=sys.stderr)
        try:
            run_task(task_id, scope)
        finally:
            _release_gate(gate)
            _set_active(scope, -1)
            sem.release()
            task_queue.task_done()


def start_workers(run_task, task_queue):
    """Start the pool once; callers decide when to recover stale tasks."""
    global _WORKERS
    if _WORKERS:
        return _WORKERS
    for index in range(config.global_parallel()):
        thread = threading.Thread(
            target=_worker_loop,
            args=(run_task, task_queue, index),
            name="pptquiz-worker-%d" % index,
            daemon=True,
        )
        thread.start()
    _WORKERS = config.global_parallel()
    return _WORKERS


def status() -> dict:
    with _STATE_LOCK:
        active = dict(_ACTIVE)
    return {
        "tier": config.llm_tier(),
        "workers": _WORKERS,
        "global_parallel": config.global_parallel(),
        "tenant_parallel": config.tenant_parallel(),
        "min_call_interval": config.min_call_interval(),
        "active_by_scope": active,
        "free_gate": str(_gate_path()) if config.llm_tier() == "free" else "",
    }
