# Database Migration Mapping Tool

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/framework-FastAPI-teal.svg)](https://fastapi.tiangolo.com/)
[![PostgreSQL](https://img.shields.io/badge/database-PostgreSQL-blue.svg)](https://www.postgresql.org/)

> Simple and efficient database migration mapping tool for PostgreSQL databases with dynamic schema discovery and interactive mapping interface.

## 🎯 Overview

This tool provides a straightforward solution for mapping database migrations between PostgreSQL databases, designed for migration scenarios like Odoo version upgrades. It offers a web interface for interactive table and column mapping.

### ✨ Key Features

- **🔄 Dynamic Schema Discovery**: Automatically scans and discovers tables/columns from source and target databases
- **🗺️ Interactive Mapping**: Web-based UI for mapping tables and columns between databases
- **💾 Persistent Storage**: All mappings stored in PostgreSQL database
- **🔒 Secure**: Input validation and secure password storage
- **⚡ Simple Setup**: Minimal dependencies and easy configuration

## 🏗️ Architecture

```
migrator-tool/
├── src/                     # Application source code
│   ├── api/                # FastAPI routes
│   │   ├── main.py         # Main FastAPI app
│   │   └── routes/         # API route modules
│   ├── models/             # SQLAlchemy 2.0 models
│   ├── services/           # Business logic services
│   ├── transformations/    # Migration transformations
│   └── db/                 # Database configuration
├── templates/              # HTML templates
├── app.py                  # Application entry point
└── requirements.txt        # Python dependencies
```

### 🔧 Technology Stack

- **Backend**: FastAPI 0.100+
- **ORM**: SQLAlchemy 1.4.46
- **Database**: PostgreSQL (psycopg2-binary)
- **Configuration**: python-dotenv
- **Utilities**: click

## 🚀 Quick Start

### Prerequisites

- Python 3.10+
- PostgreSQL database for storing mappings
- Source and target PostgreSQL databases to map

### Setup

1. **Clone the repository**:
```bash
git clone <repository-url>
cd migrator-tool
```

2. **Create virtual environment**:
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
FLASK_ENV=development
DATABASE_URL=postgresql://username:password@localhost:5432/migration_mappings
SECRET_KEY=your-secret-key-here
```

5. **Initialize database**:
```bash
python -c "from src.app import create_app; from src.models import db; app = create_app(); app.app_context().push(); db.create_all()"
```

6. **Run the application**:
```bash
python app.py
```

Access the web interface at `http://localhost:5000`

## 💻 Usage

### Web Interface

1. **Setup Database Connections**
   - Navigate to the Setup page
   - Configure source database connection (host, port, database, user, password)
   - Configure target database connection
   - Test connections to verify connectivity

2. **Create Migration Project**
   - Click "New Project" from the home page
   - Enter project details (name, description)
   - The tool scans both databases for tables

3. **Map Tables**
   - View the project detail page
   - Click "Map All Tables" to map all tables at once
   - Or map tables individually

4. **Map Columns**
   - For each table mapping, map columns from source to target
   - Mappings are automatically saved to the database

### Database Models

The tool uses the following data model:

- **MigrationProject**: Top-level project container
- **DatabaseConfig**: Stores source and target database connection details
- **SourceTable/TargetTable**: Catalog of available tables
- **MigrationTableMap**: Maps source tables to target tables
- **MigrationColumnMap**: Maps individual columns between tables

## 🔧 Configuration

### Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `FLASK_ENV` | Application environment | `production` |
| `DATABASE_URL` | PostgreSQL connection string | Required |
| `SECRET_KEY` | Flask session secret | Required |

### Database URL Format

```
postgresql://username:password@host:port/database
```

## 📁 Project Structure

```
src/
├── api/
│   ├── routes.py           # Blueprint registration
│   └── views/              # Route handlers
│       ├── index.py        # Home page
│       ├── setup.py        # Database configuration
│       ├── project.py      # Project management
│       ├── table.py        # Table mapping
│       └── column.py       # Column mapping
├── models/
│   └── __init__.py         # SQLAlchemy models
├── services/
│   ├── database_service.py # Database operations
│   └── migration_service.py # Migration logic
├── utils/
│   ├── validators.py       # Input validation
│   └── decorators.py       # Custom decorators
├── app.py                  # Flask app factory
└── config.py               # Configuration
```

## 🤝 Contributing

Contributions are welcome! This is a simplified tool focused on core migration mapping functionality.

## 📄 License

This project is available for use under standard open-source terms.

## 🛠️ Troubleshooting

### Common Issues

**Database connection fails:**
- Verify PostgreSQL is running
- Check connection credentials in `.env`
- Ensure database exists

**Import errors:**
- Verify virtual environment is activated
- Reinstall dependencies: `pip install -r requirements.txt`

**Session errors:**
- Check SECRET_KEY is set in `.env`
- Clear browser cookies


## 📝 Development Notes

This tool was simplified for ease of use and maintenance. It focuses on core migration mapping functionality without the overhead of complex deployment infrastructure or testing frameworks.
1. Fork the repository
2. Create a feature branch
3. Write tests for new functionality
4. Ensure all tests pass
5. Submit a pull request

### Development Setup

```bash
# Install development dependencies
pip install -r requirements-dev.txt

# Run pre-commit checks
black src tests
flake8 src tests
mypy src
pytest
```

## 📄 License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## 🆘 Support

- **Issues**: [GitHub Issues](https://github.com/your-org/migrator-tool/issues)
- **Discussions**: [GitHub Discussions](https://github.com/your-org/migrator-tool/discussions)
- **Documentation**: [Project Wiki](https://github.com/your-org/migrator-tool/wiki)

---

**Made with ❤️ for the database migration community**

Built-in transformations include:

- Data type conversions (boolean to enum, etc.)
- String manipulations (title case, etc.)
- Custom transformations can be added to the registry

## Odoo-Specific Features

- Handles table/column renames between versions
- Manages Odoo-specific required fields (create_uid, company_id, active)
- Supports foreign key ID remapping
- Skips system tables that shouldn't be migrated

## Development

The tool follows a declarative mapping approach - mappings describe what to migrate, while Python code performs the actual migration logic.

### Key Principles

- Declarative over imperative
- Explicit SQL over dynamic code
- Validation in UI, execution in Python
- Metadata stored separately from migration logic

4. Configure environment variables (optional):
   - `DATABASE_URL`: PostgreSQL connection for mappings
   - `SOURCE_DB_URL`: Source database for migration
   - `DEST_DB_URL`: Target database for migration
   - `SECRET_KEY`: Flask secret key
   - `DEBUG`: Enable debug mode

5. Run the application:
   ```bash
   python app.py
   ```

## Usage

1. Access the web UI at `http://localhost:5000`
2. Create a new migration project
3. Map tables and columns between source and target databases
4. Select transformations for data conversion
5. Execute the migration using the Python engine

## Transformations

Transformations are predefined functions referenced by symbolic codes:

- `boolean_to_enum`: Convert boolean to enum
- `string.title`: Title case string
- Custom transformations can be added to the registry

## Odoo Migration Notes

- Handles table/column renames between versions
- Supports skipping tables
- Manages default values for required fields
- Handles foreign key remapping

## Development

### Rules for Contributors

- Keep mappings declarative, not executable
- Store logic in Python, not in database fields
- Use explicit SQL over dynamic code
- Validate mappings in the UI
- Separate concerns: UI edits, Python executes

### Design Philosophy

- Declarative over imperative
- Explicit over clever
- Reproducible over magical

## License

[Add license information]
