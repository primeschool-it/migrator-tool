# Odoo Database Migration Tool

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/framework-FastAPI-green.svg)](https://fastapi.tiangolo.com/)
[![PostgreSQL](https://img.shields.io/badge/database-PostgreSQL-blue.svg)](https://www.postgresql.org/)

> High-performance database migration tool for PostgreSQL databases, specifically designed for Odoo version upgrades. Built with FastAPI, async SQLAlchemy, and modern Python.

## 🎯 Overview

This tool provides a complete solution for migrating PostgreSQL databases between versions, with a focus on Odoo upgrades (e.g., v12 to v16). It features a modern web interface for interactive table/column mapping, real-time progress tracking, and high-performance data migration using Polars.

### ✨ Key Features

- **🚀 FastAPI Backend**: Modern async Python framework for high performance
- **🔄 Async Database Operations**: SQLAlchemy 2.0 with asyncpg for concurrent operations
- **🗺️ Visual Table Mapping**: Target-first workflow - see v16 structure, map v12 data
- **⚡ High-Performance Migration**: Uses Polars for fast data processing
- **📊 Real-time Progress**: Live progress tracking for long operations
- **🔒 Secure Password Storage**: PostgreSQL credentials stored securely
- **🎨 Modern UI**: HTMX + Tailwind CSS for interactive experience
- **📱 Responsive Design**: Works on desktop and mobile
- **🔧 Bulk Operations**: Skip/enable multiple tables at once

## 🏗️ Architecture

```
migrator-tool/
├── src/                      # Application source code
│   ├── api/                 # FastAPI routes and main app
│   │   ├── main.py          # Application factory
│   │   └── routes/          # API endpoints
│   │       ├── projects.py  # Project CRUD
│   │       ├── mappings.py  # Table/column mapping
│   │       └── migrations.py # Migration execution
│   ├── core/                # Core utilities
│   │   ├── config.py        # Settings management
│   │   ├── logging.py       # Logging configuration
│   │   └── progress.py      # Progress tracking
│   ├── db/                  # Database layer
│   │   ├── base.py          # SQLAlchemy base
│   │   └── session.py       # Async session management
│   ├── models/              # SQLAlchemy models
│   │   ├── project.py       # Project model
│   │   └── mapping.py       # Table/column mapping models
│   ├── repositories/        # Repository pattern
│   │   └── project.py       # Project repository
│   ├── schemas/             # Pydantic schemas
│   │   ├── project.py       # Project schemas
│   │   └── mapping.py       # Mapping schemas
│   ├── services/            # Business logic
│   │   ├── database.py      # Database operations
│   │   └── migration.py     # Migration engine
│   └── web/                 # Web interface (if any)
├── templates/               # Jinja2 HTML templates
│   ├── base.html           # Base layout
│   ├── index.html          # Dashboard
│   ├── projects.html       # Project list
│   ├── project_detail.html # Project view
│   ├── project_edit.html   # Edit project
│   ├── project_form.html   # Create project
│   ├── tables.html         # Table mapping
│   ├── table_mapping_edit.html # Edit table mapping
│   ├── 404.html            # Error page
│   └── partials/           # Reusable components
├── defaults_library/        # Default transformations
├── run.py                   # Simple run script
├── run.sh                   # Shell run script
├── requirements.txt         # Python dependencies
└── .env                     # Environment variables
```

### 🔧 Technology Stack

- **Backend**: FastAPI 0.109+, async SQLAlchemy 2.0
- **Database**: PostgreSQL with asyncpg driver
- **ORM**: SQLAlchemy 2.0 with async support
- **Data Processing**: Polars for high-performance migrations
- **Frontend**: HTMX + Tailwind CSS
- **Configuration**: Pydantic Settings
- **Server**: Uvicorn with auto-reload

## 🚀 Quick Start

### Prerequisites

- Python 3.10+
- PostgreSQL 12+ running locally or remotely
- Source and target PostgreSQL databases to migrate

### Installation

1. **Clone the repository**:
```bash
git clone https://github.com/primeschool-it/migrator-tool.git
cd migrator-tool
```

2. **Create virtual environment** (recommended):
```bash
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
```

3. **Install dependencies**:
```bash
pip install -r requirements.txt
```

4. **Configure environment**:

Create `.env` file:
```env
DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/postgres
DEBUG=true
```

### Running the Application

**Option 1: Using the run script (Recommended)**
```bash
# Basic run
./run.py

# With auto-reload for development
./run.py --reload

# Custom port
./run.py --port 8080

# Debug mode
./run.py --debug --reload
```

**Option 2: Using shell script**
```bash
./run.sh
```

**Option 3: Direct Uvicorn**
```bash
uvicorn src.api.main:app --host 0.0.0.0 --port 5000 --reload
```

Access the web interface at **http://localhost:5000**

## 💻 Usage Guide

### 1. Create a Migration Project

1. Go to **http://localhost:5000/projects**
2. Click **"New Project"**
3. Fill in the form:
   - **Project Name**: e.g., "Odoo v12 to v16 Migration"
   - **Source**: v12 database connection details
   - **Target**: v16 database connection details
   - **Template**: Template database for v16 structure
   - **Admin**: PostgreSQL superuser credentials
4. Click **"Create Project"**

### 2. Test Connections

On the project detail page:
1. Click **"Test Connections"** button
2. Verify all three databases are accessible:
   - ✅ Source (v12)
   - ✅ Target (v16)
   - ✅ Template

### 3. Prepare Target Database

1. Click **"Prepare Database"** button
2. Watch real-time progress:
   - Recreating database from template
   - Setting up foreign keys with CASCADE
   - Creating legacy ID columns
3. Wait for completion

### 4. Map Tables (Target-First Workflow)

Go to **"Map Tables"** page:

1. Click **"Map Sync Tables"** to load both databases
2. View the comparison:
   - **Target Tables**: 367 tables from v16
   - **With Source**: 242 tables have matching names
   - **Need Mapping**: 125 tables need manual mapping
3. Use filter tabs:
   - **All**: View all tables
   - **With Source**: Tables with automatic mapping
   - **Need Mapping**: Target tables without source
   - **Skipped**: Tables you've chosen to skip

### 5. Edit Table Mappings

Click the **pencil icon** on any table:

```
Target Table (16.0) ← Destination: account_move
Source Table (12.0) ← Origin: [account_invoice ▼]
```

1. Select source table from dropdown
2. Click **"Auto-Map Columns"** to match by name
3. Review column mappings:
   - Target column ← Source column
   - Set default values for columns with no source
   - Skip columns you don't want to migrate
4. Click **"Save Mapping"**

### 6. Bulk Skip Tables

To skip multiple tables at once:
1. Check the checkboxes next to tables
2. Or click **"Select All"**
3. Click **"Skip Selected"** button

### 7. Execute Migration

After mapping is complete, use the migration engine to execute the actual data transfer. (See Migration Service documentation)

## 📊 Database Models

### Project
- Stores database connection details
- Source, target, and template database configs
- PostgreSQL superuser credentials

### TableMapping
- Maps source tables to target tables
- Tracks skip status
- Links to column mappings

### ColumnMapping
- Maps individual columns
- Supports default values
- Tracks skip status per column

### MigrationLog
- Tracks migration execution history
- Records success/failure status
- Stores row counts and timing

## 🔧 Configuration

### Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `DATABASE_URL` | PostgreSQL connection for app | `postgresql+asyncpg://postgres:postgres@localhost:5432/postgres` |
| `DEBUG` | Enable debug mode | `false` |
| `APP_NAME` | Application name | `Odoo Migrator` |
| `APP_VERSION` | Application version | `2.0.0` |

### Database URL Format

```
postgresql+asyncpg://username:password@host:port/database
```

## 🛠️ Development

### Running in Development Mode

```bash
# With auto-reload and debug
./run.py --reload --debug

# Or with uvicorn directly
uvicorn src.api.main:app --reload --log-level debug
```

### Project Structure Notes

- **Repository Pattern**: All database operations go through repositories
- **Service Layer**: Business logic in services (database, migration)
- **Async Everything**: Full async/await support for performance
- **Type Hints**: Fully typed with Pydantic models

## 🚨 Troubleshooting

### Common Issues

**"Module not found" errors:**
```bash
# Ensure you're in the project directory
cd /home/ubuntu/migrator-tool

# Reinstall dependencies
pip install -r requirements.txt
```

**Database connection fails:**
- Verify PostgreSQL is running: `sudo systemctl status postgresql`
- Check credentials in `.env` file
- Ensure databases exist: `psql -l`

**Port already in use:**
```bash
# Kill existing process
fuser -k 5000/tcp

# Or use different port
./run.py --port 8080
```

**Permission denied on run scripts:**
```bash
chmod +x run.py run.sh
```

## 📝 Migration Workflow for Odoo

### Typical Odoo v12 → v16 Migration

1. **Prepare v16 Template**
   - Install Odoo 16 with your modules
   - Create template database with structure
   - This becomes your "Template" database

2. **Create Project**
   - Source: v12 production database
   - Target: Will be recreated from template
   - Template: v16 structure database

3. **Prepare Database**
   - Recreates target from template
   - Sets up foreign keys with CASCADE
   - Adds x_legacy_id columns for ID tracking

4. **Map Tables**
   - Use "Map Sync Tables" to auto-match
   - Manually map renamed tables (e.g., account_invoice → account_move)
   - Skip tables that don't need migration

5. **Execute Migration**
   - Run migration service
   - Monitor progress
   - Verify data integrity

## 📄 License

This project is available for use under standard open-source terms.

## 🙏 Acknowledgments

Built with:
- [FastAPI](https://fastapi.tiangolo.com/) - Modern web framework
- [SQLAlchemy](https://www.sqlalchemy.org/) - Database toolkit
- [Polars](https://pola.rs/) - Fast DataFrame library
- [HTMX](https://htmx.org/) - Modern HTML interactions
- [Tailwind CSS](https://tailwindcss.com/) - Utility-first CSS

---

**Made for the Odoo migration community** 🚀
