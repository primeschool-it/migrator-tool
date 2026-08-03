"""Odoo Migrator Pro - FastAPI Application."""

import os

import uvicorn

if __name__ == "__main__":
    # Auto-reload is OFF by default and must be opted into with RELOAD=1.
    #
    # It is not a harmless dev convenience here: a migration runs as a background
    # task inside this process, so saving any file mid-run makes uvicorn begin a
    # graceful shutdown and then refuse every new request until that migration
    # finishes - the whole UI freezes with no explanation. Editing code during a
    # long run is exactly when that happens.
    reload = os.getenv("RELOAD", "").lower() in ("1", "true", "yes")

    uvicorn.run(
        "src.api.main:app",
        host="127.0.0.1",
        port=5000,
        reload=reload,
        log_level="info",
    )
