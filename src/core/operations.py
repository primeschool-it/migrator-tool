"""Run a long-running job in the background and report progress.

Anything that drops a database, ALTERs 200 tables, or copies a template takes
long enough that a blocking request just looks frozen. The shape is always the
same: make a tracker, run the work detached, hand back an operation_id, let the
UI poll it.

That shape was written out by hand three times (create-database, prepare, and
the older /api/migrations/prepare), each subtly different - and one of them
closed over the request-scoped session, which is destroyed the moment the
response is sent. It lives here once instead.

    @router.post("/projects/{project_id}/do-something")
    async def do_something(project_id: int, background_tasks: BackgroundTasks):
        async def work(progress, db):
            progress.add_step("Working", "running")
            ...
            progress.set_result({"whatever": 1})
            progress.set_status("complete", "Done")

        return start_operation(background_tasks, f"something-{project_id}", work)

Poll it at GET /api/operations/{operation_id}.
"""

from typing import Any, Awaitable, Callable, Dict
from uuid import uuid4

from src.core.progress import ProgressTracker, create_progress

# work(progress, db) -> None. `db` is a session owned by the task.
OperationWork = Callable[[ProgressTracker, Any], Awaitable[None]]


def start_operation(
    background_tasks,
    prefix: str,
    work: OperationWork,
    start_message: str = "Starting...",
) -> Dict[str, Any]:
    """Queue `work` in the background and return an operation to poll.

    `work` is handed its own database session: the request-scoped one from
    Depends(get_db) is closed as soon as the response is sent, which happens
    before a background task runs.

    Any exception escaping `work` is recorded on the tracker rather than lost -
    nothing is watching a background task's return value.
    """
    operation_id = f"{prefix}-{uuid4().hex[:8]}"
    tracker = create_progress(operation_id)
    tracker.set_status("pending", start_message)

    async def run() -> None:
        from src.db.session import get_db_context

        try:
            async with get_db_context() as db:
                await work(tracker, db)
        except Exception as e:  # noqa: BLE001 - must not escape a background task
            tracker.set_error(str(e))

    background_tasks.add_task(run)

    return {
        "success": True,
        "started": True,
        "operation_id": operation_id,
        "message": start_message,
    }
