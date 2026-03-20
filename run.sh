#!/bin/bash
# Run Odoo Migrator FastAPI Application

cd "$(dirname "$0")"

echo "🚀 Starting Odoo Migrator..."
echo "   URL: http://localhost:5000"
echo "   Press Ctrl+C to stop"
echo ""

python3 -m uvicorn src.api.main:app --host 0.0.0.0 --port 5000 --reload
