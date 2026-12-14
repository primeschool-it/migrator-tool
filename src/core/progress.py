"""Simple in-memory progress tracking for long-running operations."""

import asyncio
import time
from typing import Dict, Optional, List
from dataclasses import dataclass, field


@dataclass
class ProgressStep:
    """A single progress step."""
    message: str
    status: str = "pending"  # pending, running, complete, error
    timestamp: float = field(default_factory=time.time)


@dataclass
class ProgressTracker:
    """Tracks progress of a long-running operation."""
    operation_id: str
    status: str = "pending"  # pending, running, complete, error
    current_step: str = ""
    steps: List[ProgressStep] = field(default_factory=list)
    percent: int = 0
    message: str = ""
    error: Optional[str] = None
    result: Optional[dict] = None  # operation-specific payload for the caller
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    #: Stop asked by the operator. Only work that checks it (and registers its child
    #: processes) can stop - `cancellable` says whether this operation does.
    cancellable: bool = False
    cancel_requested: bool = False
    _procs: list = field(default_factory=list, repr=False)

    def request_cancel(self) -> bool:
        """Ask the work to stop; ends its running child processes (SIGTERM - rsync then
        removes its half-written file). False if this operation cannot be stopped."""
        if not self.cancellable or self.status in ("complete", "error"):
            return False
        self.cancel_requested = True
        self.message = "Stopping..."
        for p in list(self._procs):
            try:
                p.terminate()
            except ProcessLookupError:
                pass
        self.updated_at = time.time()
        return True

    def watch(self, proc) -> None:
        self._procs.append(proc)

    def unwatch(self, proc) -> None:
        if proc in self._procs:
            self._procs.remove(proc)
    
    def add_step(self, message: str, status: str = "pending"):
        """Add a new step."""
        step = ProgressStep(message=message, status=status)
        self.steps.append(step)
        self.current_step = message
        self.updated_at = time.time()
        
    def update_step(self, message: str, status: str):
        """Update an existing step."""
        for step in self.steps:
            if step.message == message:
                step.status = status
                step.timestamp = time.time()
                break
        self.updated_at = time.time()
        
    def set_status(self, status: str, message: str = ""):
        """Set overall status."""
        self.status = status
        if message:
            self.message = message
        self.updated_at = time.time()
        
    def set_result(self, result: dict):
        """Attach the operation's return value for the poller to pick up."""
        self.result = result
        self.updated_at = time.time()

    def set_error(self, error: str):
        """Set error state.

        Also overwrites `message` and marks the in-flight step failed: otherwise
        `message` keeps whatever step was running, so a UI showing `message`
        reports "Checking template database..." as the outcome of a failure
        instead of the error itself.
        """
        self.status = "error"
        self.error = error
        self.message = error
        for step in self.steps:
            if step.status == "running":
                step.status = "error"
                step.timestamp = time.time()
        self.updated_at = time.time()
        
    def to_dict(self) -> dict:
        """Convert to dictionary."""
        return {
            "operation_id": self.operation_id,
            "status": self.status,
            "current_step": self.current_step,
            "steps": [
                {"message": s.message, "status": s.status, "time": s.timestamp}
                for s in self.steps
            ],
            "percent": self.percent,
            "message": self.message,
            "error": self.error,
            "result": self.result,
            "cancellable": self.cancellable,
            "cancel_requested": self.cancel_requested,
        }


# In-memory storage for progress trackers
_progress_store: Dict[str, ProgressTracker] = {}


def create_progress(operation_id: str) -> ProgressTracker:
    """Create a new progress tracker."""
    tracker = ProgressTracker(operation_id=operation_id)
    _progress_store[operation_id] = tracker
    return tracker


def running(prefix: str) -> Optional[ProgressTracker]:
    """A not-finished operation whose id starts with `prefix-` (one copy at a time)."""
    for op_id, t in _progress_store.items():
        if op_id.startswith(prefix + "-") and t.status not in ("complete", "error"):
            return t
    return None


def get_progress(operation_id: str) -> Optional[ProgressTracker]:
    """Get a progress tracker."""
    return _progress_store.get(operation_id)


def cleanup_old_progress(max_age_seconds: float = 3600):
    """Remove old progress trackers."""
    now = time.time()
    to_remove = [
        op_id for op_id, tracker in _progress_store.items()
        if now - tracker.updated_at > max_age_seconds
    ]
    for op_id in to_remove:
        del _progress_store[op_id]
