"""Polling endpoint for background operations.

One canonical place to ask "how is that going?", whatever started it - creating
a database, preparing one, migrating. See src/core/operations.py.
"""

from fastapi import APIRouter, HTTPException

from src.core.progress import get_progress

router = APIRouter()


@router.get("/{operation_id}")
async def get_operation(operation_id: str):
    """Progress of a background operation.

    Trackers are in-memory, so an operation_id does not survive a server
    restart - a 404 here means "unknown or expired", not "failed".
    """
    tracker = get_progress(operation_id)
    if not tracker:
        raise HTTPException(
            status_code=404,
            detail="Unknown operation (it may have expired or the server restarted)",
        )
    return tracker.to_dict()


@router.post("/{operation_id}/cancel")
async def cancel_operation(operation_id: str):
    """Ask a running operation to stop (only those that support it - see `cancellable`)."""
    tracker = get_progress(operation_id)
    if not tracker:
        raise HTTPException(status_code=404, detail="Unknown operation")
    if not tracker.request_cancel():
        return {"success": False, "error": "This operation cannot be stopped (or has finished)"}
    return {"success": True, "message": "Stopping..."}
