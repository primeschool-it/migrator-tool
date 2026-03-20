"""Odoo Migrator Pro - FastAPI Application."""

import uvicorn

if __name__ == "__main__":
    uvicorn.run(
        "src.api.main:app",
        host="127.0.0.1",
        port=5000,
        reload=True,
        log_level="info"
    )
