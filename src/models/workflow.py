"""Migration workflow state management."""

from datetime import datetime
from enum import Enum
from typing import Optional, List, Dict, Any
from sqlalchemy import String, Text, DateTime, Integer, ForeignKey, JSON, Enum as SQLEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship
from src.db.base import Base


class MigrationStep(str, Enum):
    """Migration workflow steps."""
    NOT_STARTED = "not_started"
    DB_CREATED = "db_created"           # Database created from template
    DB_PREPARED = "db_prepared"         # x_legacy_id added + FK order computed (no id shuffle)
    MIGRATING = "migrating"             # Migration in progress
    COMPLETED = "completed"             # All done
    FAILED = "failed"                   # Error occurred


class MigrationWorkflow(Base):
    """Tracks the state of a migration project through workflow steps."""
    
    __tablename__ = "migration_workflows"
    
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), unique=True)
    
    # Current step
    current_step: Mapped[str] = mapped_column(String(20), default=MigrationStep.NOT_STARTED)
    
    # Step timestamps
    db_created_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    db_prepared_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    migration_started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    migration_completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    
    # Step details
    source_db_name: Mapped[Optional[str]] = mapped_column(String(255), default=None)
    template_db_used: Mapped[Optional[str]] = mapped_column(String(255), default=None)
    prepared_tables: Mapped[Optional[List[str]]] = mapped_column(JSON, default=None)
    migrated_tables: Mapped[Optional[List[str]]] = mapped_column(JSON, default=None)
    failed_tables: Mapped[Optional[Dict[str, str]]] = mapped_column(JSON, default=None)  # table -> error
    
    # Progress tracking
    total_tables: Mapped[int] = mapped_column(Integer, default=0)
    completed_tables: Mapped[int] = mapped_column(Integer, default=0)
    
    # Error info
    # Every stage / Finalize run on the current target, oldest first:
    # {kind: stage|finalize, stage, dry_run, ok, summary, at}. Cleared when the target is
    # recreated. Lets the project page say where the operator is and what comes next.
    run_log: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(JSON, default=None)
    last_error: Mapped[Optional[str]] = mapped_column(Text, default=None)
    last_error_step: Mapped[Optional[str]] = mapped_column(String(20), default=None)
    
    # Relationships
    project = relationship("Project", back_populates="workflow")
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for API response."""
        return {
            "current_step": self.current_step,
            "current_step_label": self.get_step_label(),
            "progress": self.get_progress(),
            "steps": {
                "db_created": {
                    "completed": self.db_created_at is not None,
                    "at": self.db_created_at.isoformat() if self.db_created_at else None,
                    "details": {
                        "source_db": self.source_db_name,
                        "template_db": self.template_db_used
                    }
                },
                "db_prepared": {
                    "completed": self.db_prepared_at is not None,
                    "at": self.db_prepared_at.isoformat() if self.db_prepared_at else None,
                    "details": {
                        "tables_prepared": self.prepared_tables or []
                    }
                },
                "migrating": {
                    "completed": self.migration_completed_at is not None,
                    "at": self.migration_completed_at.isoformat() if self.migration_completed_at else None,
                    "in_progress": self.current_step == MigrationStep.MIGRATING,
                    "details": {
                        "tables_migrated": self.migrated_tables or [],
                        "tables_failed": self.failed_tables or {}
                    }
                }
            },
            "can_proceed": self.can_proceed_to_next(),
            "next_step": self.get_next_step(),
            "last_error": self.last_error
        }
    
    def get_step_label(self) -> str:
        """Get human-readable step label."""
        labels = {
            MigrationStep.NOT_STARTED: "Not Started",
            MigrationStep.DB_CREATED: "Database Created",
            MigrationStep.DB_PREPARED: "Database Prepared",
            MigrationStep.MIGRATING: "Migration in Progress",
            MigrationStep.COMPLETED: "Migration Completed",
            MigrationStep.FAILED: "Failed"
        }
        return labels.get(self.current_step, "Unknown")
    
    def get_progress(self) -> Dict[str, Any]:
        """Calculate progress percentage and counts."""
        step_weights = {
            MigrationStep.NOT_STARTED: 0,
            MigrationStep.DB_CREATED: 20,
            MigrationStep.DB_PREPARED: 40,
            MigrationStep.MIGRATING: 40,
            MigrationStep.COMPLETED: 100,
            MigrationStep.FAILED: 0
        }
        
        base_progress = step_weights.get(self.current_step, 0)
        
        # Add progress within current step
        if self.current_step == MigrationStep.MIGRATING and self.total_tables > 0:
            migration_progress = (self.completed_tables / self.total_tables) * 40
            base_progress = 40 + migration_progress
        
        return {
            "percentage": round(base_progress),
            "current": self.completed_tables,
            "total": self.total_tables
        }
    
    def can_proceed_to_next(self) -> bool:
        """Check if workflow can proceed to next step."""
        if self.current_step == MigrationStep.NOT_STARTED:
            return True  # Can create DB
        elif self.current_step == MigrationStep.DB_CREATED:
            return True  # Can prepare DB
        elif self.current_step == MigrationStep.DB_PREPARED:
            return True  # Can start migration
        elif self.current_step == MigrationStep.MIGRATING:
            return False  # Must complete or reset
        elif self.current_step == MigrationStep.COMPLETED:
            return False  # Done
        elif self.current_step == MigrationStep.FAILED:
            return True  # Can retry
        return False
    
    def get_next_step(self) -> Optional[str]:
        """Get the next step in the workflow."""
        transitions = {
            MigrationStep.NOT_STARTED: "create_database",
            MigrationStep.DB_CREATED: "prepare_database",
            MigrationStep.DB_PREPARED: "start_migration",
            MigrationStep.MIGRATING: None,
            MigrationStep.COMPLETED: None,
            MigrationStep.FAILED: "retry"
        }
        return transitions.get(self.current_step)
    
    def advance_step(self, new_step: str):
        """Advance to next step with validation."""
        valid_transitions = {
            MigrationStep.NOT_STARTED: [MigrationStep.DB_CREATED, MigrationStep.FAILED],
            MigrationStep.DB_CREATED: [MigrationStep.DB_PREPARED, MigrationStep.FAILED],
            MigrationStep.DB_PREPARED: [MigrationStep.MIGRATING, MigrationStep.FAILED],
            MigrationStep.MIGRATING: [MigrationStep.COMPLETED, MigrationStep.FAILED],
            MigrationStep.FAILED: [MigrationStep.NOT_STARTED, MigrationStep.DB_CREATED, 
                                   MigrationStep.DB_PREPARED, MigrationStep.MIGRATING]
        }
        
        allowed = valid_transitions.get(self.current_step, [])
        if new_step not in allowed:
            raise ValueError(f"Cannot transition from {self.current_step} to {new_step}")
        
        self.current_step = new_step
        
        # Update timestamps
        now = datetime.now()
        if new_step == MigrationStep.DB_CREATED:
            self.db_created_at = now
        elif new_step == MigrationStep.DB_PREPARED:
            self.db_prepared_at = now
        elif new_step == MigrationStep.MIGRATING:
            self.migration_started_at = now
        elif new_step == MigrationStep.COMPLETED:
            self.migration_completed_at = now
    
    def reset(self):
        """Reset workflow to initial state."""
        self.current_step = MigrationStep.NOT_STARTED
        self.db_created_at = None
        self.db_prepared_at = None
        self.migration_started_at = None
        self.migration_completed_at = None
        self.prepared_tables = None
        self.migrated_tables = None
        self.failed_tables = None
        self.completed_tables = 0
        self.last_error = None
        self.last_error_step = None
