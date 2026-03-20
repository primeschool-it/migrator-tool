#!/usr/bin/env python3
"""Simple script to run the Odoo Migrator FastAPI application."""

import os
import sys
import argparse

# Add src to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main():
    parser = argparse.ArgumentParser(description='Run Odoo Migrator')
    parser.add_argument('--host', default='0.0.0.0', help='Host to bind to')
    parser.add_argument('--port', type=int, default=5000, help='Port to bind to')
    parser.add_argument('--reload', action='store_true', help='Enable auto-reload')
    parser.add_argument('--debug', action='store_true', help='Enable debug mode')
    args = parser.parse_args()
    
    # Set environment variables
    if args.debug:
        os.environ['DEBUG'] = 'true'
    
    try:
        import uvicorn
        print(f"🚀 Starting Odoo Migrator on http://{args.host}:{args.port}")
        print(f"   Press Ctrl+C to stop")
        print()
        
        uvicorn.run(
            'src.api.main:app',
            host=args.host,
            port=args.port,
            reload=args.reload,
            log_level='info'
        )
    except ImportError:
        print("❌ Error: uvicorn not installed")
        print("   Run: pip install -r requirements.txt")
        sys.exit(1)
    except KeyboardInterrupt:
        print("\n👋 Stopping server...")
        sys.exit(0)


if __name__ == '__main__':
    main()
