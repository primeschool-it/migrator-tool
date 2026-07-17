"""Export/import the migration knowledge base as one portable bundle.

The knowledge of how to migrate an Odoo version pair lives in three places that
were, until now, impossible to move together:

  - table + column mappings  -> the tool's own metadata database (per project)
  - field defaults           -> defaults_library/user_defaults.json (global, gitignored)
  - matching rules           -> defaults_library/user_rules.json    (global, gitignored)

Stand up the tool on another machine and you got an empty database and two
missing JSON files, i.e. none of it. A bundle carries all three, so the work of
mapping a version pair is reusable across machines and across projects.

Deliberately NOT exported: database hosts, users, and passwords. A bundle is
schema knowledge, meant to be committed, shared, and diffed. Credentials and
primary keys are project-specific and stay in the project row.

  GET  /api/knowledge-base/projects/{id}/export  -> bundle JSON
  POST /api/knowledge-base/projects/{id}/import  -> apply bundle to a project
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.session import get_db
from src.models.mapping import ColumnMapping, TableMapping
from src.models.project import Project

router = APIRouter()

BUNDLE_VERSION = 1


class ColumnMappingBundle(BaseModel):
    target_column: str
    source_column: Optional[str] = None
    default_value: Optional[str] = None
    transformation: Optional[str] = None
    skip: bool = False


class TableMappingBundle(BaseModel):
    target_table: str
    source_table: Optional[str] = None
    skip: bool = False
    is_m2m: bool = False
    matching_columns: Optional[List[str]] = None
    columns: List[ColumnMappingBundle] = Field(default_factory=list)


class KnowledgeBundle(BaseModel):
    """A portable, credential-free description of how to migrate a version pair."""

    bundle_version: int = BUNDLE_VERSION
    exported_at: Optional[str] = None
    source_version: Optional[str] = None
    target_version: Optional[str] = None
    description: str = ""
    tables: List[TableMappingBundle] = Field(default_factory=list)
    field_defaults: List[Dict[str, Any]] = Field(default_factory=list)
    matching_rules: List[Dict[str, Any]] = Field(default_factory=list)


class ImportResult(BaseModel):
    tables_created: int = 0
    tables_updated: int = 0
    columns_written: int = 0
    defaults_added: int = 0
    rules_added: int = 0
    warnings: List[str] = Field(default_factory=list)


async def _get_project(db: AsyncSession, project_id: int) -> Project:
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.get("/projects/{project_id}/export", response_model=KnowledgeBundle)
async def export_knowledge_base(
    project_id: int,
    include_libraries: bool = True,
    db: AsyncSession = Depends(get_db),
) -> KnowledgeBundle:
    """Export a project's mappings plus the defaults/matching libraries.

    Contains no credentials - safe to commit and share.
    """
    from defaults_library.field_defaults import defaults_library
    from defaults_library.matching_rules import library as rules_library

    project = await _get_project(db, project_id)

    result = await db.execute(
        select(TableMapping)
        .where(TableMapping.project_id == project_id)
        .order_by(TableMapping.target_table)
    )
    table_mappings = result.scalars().all()

    tables: List[TableMappingBundle] = []
    for tm in table_mappings:
        result = await db.execute(
            select(ColumnMapping)
            .where(ColumnMapping.table_mapping_id == tm.id)
            .order_by(ColumnMapping.target_column)
        )
        columns = [
            ColumnMappingBundle(
                target_column=cm.target_column,
                source_column=cm.source_column,
                default_value=cm.default_value,
                transformation=cm.transformation,
                skip=cm.skip,
            )
            for cm in result.scalars().all()
            # x_legacy_id is managed by the engine, never mapped by hand.
            if cm.target_column != "x_legacy_id"
        ]
        tables.append(
            TableMappingBundle(
                target_table=tm.target_table,
                source_table=tm.source_table,
                skip=tm.skip,
                is_m2m=tm.is_m2m,
                matching_columns=tm.matching_columns,
                columns=columns,
            )
        )

    return KnowledgeBundle(
        exported_at=datetime.now(timezone.utc).isoformat(),
        source_version=project.source_version,
        target_version=project.target_version,
        description=f"Knowledge base exported from project '{project.name}'",
        tables=tables,
        field_defaults=(
            [d.model_dump() for d in defaults_library.list_defaults()]
            if include_libraries
            else []
        ),
        matching_rules=(
            [r.model_dump() for r in rules_library.list_rules()]
            if include_libraries
            else []
        ),
    )


@router.post("/projects/{project_id}/import", response_model=ImportResult)
async def import_knowledge_base(
    project_id: int,
    bundle: KnowledgeBundle,
    overwrite: bool = False,
    db: AsyncSession = Depends(get_db),
) -> ImportResult:
    """Apply a bundle to a project.

    Matches on table/column name, so it works against a target whose ids differ
    entirely from the machine the bundle came from - which is the point.

    By default existing mappings are left alone and only gaps are filled; pass
    overwrite=true to let the bundle win.
    """
    from defaults_library.field_defaults import FieldDefault, defaults_library
    from defaults_library.matching_rules import MatchingRule
    from defaults_library.matching_rules import library as rules_library

    project = await _get_project(db, project_id)
    out = ImportResult()

    if bundle.bundle_version > BUNDLE_VERSION:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Bundle version {bundle.bundle_version} is newer than this tool "
                f"supports ({BUNDLE_VERSION}). Upgrade the tool."
            ),
        )

    # A bundle for a different version pair is usually a mistake, but the
    # operator may know better - warn, don't block.
    if bundle.source_version and bundle.source_version != project.source_version:
        out.warnings.append(
            f"Bundle is for source version {bundle.source_version}, "
            f"project is {project.source_version}"
        )
    if bundle.target_version and bundle.target_version != project.target_version:
        out.warnings.append(
            f"Bundle is for target version {bundle.target_version}, "
            f"project is {project.target_version}"
        )

    result = await db.execute(
        select(TableMapping).where(TableMapping.project_id == project_id)
    )
    existing_tables = {tm.target_table: tm for tm in result.scalars().all()}

    for t in bundle.tables:
        tm = existing_tables.get(t.target_table)
        if tm is None:
            tm = TableMapping(project_id=project_id, target_table=t.target_table)
            db.add(tm)
            await db.flush()  # need tm.id for the column mappings below
            out.tables_created += 1
        else:
            out.tables_updated += 1

        if overwrite or tm.source_table is None:
            tm.source_table = t.source_table
        if overwrite or not tm.matching_columns:
            tm.matching_columns = t.matching_columns
        if overwrite:
            tm.skip = t.skip
            tm.is_m2m = t.is_m2m

        result = await db.execute(
            select(ColumnMapping).where(ColumnMapping.table_mapping_id == tm.id)
        )
        existing_cols = {cm.target_column: cm for cm in result.scalars().all()}

        for c in t.columns:
            cm = existing_cols.get(c.target_column)
            if cm is None:
                cm = ColumnMapping(
                    table_mapping_id=tm.id, target_column=c.target_column
                )
                db.add(cm)
            elif not overwrite:
                # Keep what the operator already decided on this machine.
                continue

            cm.source_column = c.source_column
            cm.default_value = c.default_value
            cm.transformation = c.transformation
            cm.skip = c.skip
            out.columns_written += 1

    for d in bundle.field_defaults:
        try:
            defaults_library.add_default(FieldDefault(**d))
            out.defaults_added += 1
        except Exception as e:
            out.warnings.append(f"Bad field default {d!r}: {e}")

    for r in bundle.matching_rules:
        try:
            rules_library.add_rule(MatchingRule(**r))
            out.rules_added += 1
        except Exception as e:
            out.warnings.append(f"Bad matching rule {r!r}: {e}")

    await db.commit()
    return out
