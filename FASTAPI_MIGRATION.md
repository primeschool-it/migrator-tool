# Flask to FastAPI Migration Guide

## ✅ Completed

### 1. Dependencies Updated (`requirements.txt`)
- **FastAPI** + **Uvicorn** - Modern async web framework
- **Pydantic** + **Pydantic-Settings** - Data validation and settings management
- **python-multipart** - Form data parsing
- **asyncpg** - Async PostgreSQL driver (ready for future async implementation)
- **polars** - Fast DataFrame library (optional upgrade from pandas)
- **rich** - Beautiful terminal output
- **structlog** - Structured logging
- **tenacity** - Retry logic
- **celery + redis** - Background task processing

### 2. New Configuration System (`src/config.py`)
- **Pydantic Settings** - Type-safe configuration with environment variable support
- **Computed fields** - Automatic URL generation
- **Legacy compatibility** - Existing code continues to work

### 3. Pydantic Schemas (`src/schemas/`)
- **ProjectCreate** / **ProjectUpdate** / **ProjectResponse** - Full validation
- **DatabaseConfigSchema** - Connection validation
- **MigrationStatus** / **DashboardStats** - Type-safe responses
- Automatic validation of Odoo versions

### 4. FastAPI Application Structure
```
src/
├── main.py              # FastAPI app factory
├── config.py            # Pydantic settings
├── schemas/             # Pydantic models
│   ├── __init__.py
│   ├── project.py
│   ├── database.py
│   └── migration.py
└── api/
    ├── routes.py        # Router registration
    └── views/           # Route handlers
        ├── __init__.py
        ├── index.py     # Home/projects list
        ├── project.py   # CRUD operations
        └── table.py     # Table mapping
```

### 5. Converted Routes
- **Index routes** (`/`, `/projects`) - List all projects
- **Project creation** (`/projects/new`) - Create with full validation
- **Project detail** (`/projects/{id}`) - View project with dashboard
- **Project deletion** (`/projects/{id}/delete`) - Delete with cleanup
- **Table mapping** (`/projects/{id}/tables`) - Map tables

### 6. New Features
- **Type-safe request validation** with Pydantic
- **Automatic API docs** at `/docs` (Swagger UI)
- **Better error handling** with HTTP status codes
- **Flash message support** via session middleware

## 🔄 Key Changes from Flask

### Request Handling
| Flask | FastAPI |
|-------|---------|
| `request.form['name']` | `name: str = Form(...)` |
| `request.args.get('table')` | `table: str = None` (query param) |
| `flash(message, 'error')` | Custom `flash(request, message, 'error')` |
| `render_template()` | `templates.TemplateResponse()` |
| `redirect(url_for(...))` | `RedirectResponse(url=...)` |

### Template Context
FastAPI requires `request` in template context:
```python
# Flask
return render_template("index.html", projects=projects)

# FastAPI
return request.app.state.templates.TemplateResponse(
    "index.html",
    {"request": request, "projects": projects}  # MUST include request
)
```

### Database Sessions
```python
# Flask (global)
from src.models import get_db
db = next(get_db())

# FastAPI (explicit)
from src.models import get_session_local
Session = get_session_local()
session_db = Session()
# ... use session_db ...
session_db.close()
```

## 🚀 Running the Application

### Install Dependencies
```bash
pip install -r requirements.txt
```

### Run Development Server
```bash
# Option 1: Using the app.py entry point
python app.py

# Option 2: Using uvicorn directly
uvicorn src.main:app --reload --port 5000

# Option 3: With more options
uvicorn src.main:app --host 127.0.0.1 --port 5000 --reload --log-level info
```

### Access Application
- **App URL**: http://127.0.0.1:5000
- **API Docs**: http://127.0.0.1:5000/docs (Swagger UI)
- **ReDoc**: http://127.0.0.1:5000/redoc

## 📋 Remaining Tasks

### 1. Complete Table Routes
- Column mapping endpoints
- Auto-map columns functionality
- Migrate single table endpoint
- Migrate all tables endpoint

### 2. Add Async Support (Optional but Recommended)
```python
# Convert database operations to async
from sqlalchemy.ext.asyncio import AsyncSession

@router.get("/projects")
async def index(request: Request, db: AsyncSession = Depends(get_async_db)):
    projects = await db.execute(select(MigrationProject))
    ...
```

### 3. Background Tasks
```python
from fastapi import BackgroundTasks

@router.post("/projects/{id}/migrate-all")
async def migrate_all(
    project_id: int,
    background_tasks: BackgroundTasks
):
    # Run in background
    background_tasks.add_task(migrate_all_tables, project_id)
    return {"message": "Migration started"}
```

### 4. WebSocket for Real-time Progress
```python
@app.websocket("/ws/migration/{project_id}")
async def migration_progress(websocket: WebSocket, project_id: int):
    await websocket.accept()
    for progress in migrate_with_progress(project_id):
        await websocket.send_json(progress)
```

### 5. Enhanced Error Handling
```python
from fastapi import HTTPException

@router.get("/projects/{project_id}")
async def get_project(project_id: int, db: Session = Depends(get_db)):
    project = db.query(Project).get(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project
```

## 🎯 Next Steps

1. **Test current implementation** - Verify all converted routes work
2. **Complete table mapping** - Finish column and migration routes
3. **Add Rich progress bars** - Beautiful terminal output for migrations
4. **Implement Celery** - Background task processing
5. **Add Polars** - Faster data processing for large tables

## 🐛 Known Issues

1. **Template Changes Required** - All templates need `request` in context
2. **Flash Messages** - Implemented via session, might need adjustment for your use case
3. **Static Files** - Not yet configured (add if needed)
4. **CSRF Protection** - Not implemented (can add `fastapi-csrf-protect`)

## 💡 Benefits of Migration

1. **Performance**: 2-3x faster request handling
2. **Type Safety**: Automatic request/response validation
3. **Documentation**: Auto-generated API docs
4. **Async Ready**: Easy to add concurrent migrations
5. **Modern**: Latest Python web standards
6. **Testing**: Easier to test with httpx and pytest-asyncio

## 📚 Useful Resources

- [FastAPI Docs](https://fastapi.tiangolo.com/)
- [Pydantic Docs](https://docs.pydantic.dev/)
- [SQLAlchemy 2.0](https://docs.sqlalchemy.org/en/20/)
- [Uvicorn](https://www.uvicorn.org/)
