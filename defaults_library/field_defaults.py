"""Field Defaults Library - Reusable default values for fields across projects."""

from typing import Dict, Optional, List
from pydantic import BaseModel
import json
from pathlib import Path


class FieldDefault(BaseModel):
    """A default value for a specific field in a table."""
    
    table_pattern: str  # Exact table name or pattern (e.g., "account_journal")
    field_name: str     # Target field name (e.g., "invoice_reference_type")
    default_value: str  # The default value (e.g., "invoice")
    description: str = ""  # Optional description
    
    def matches_table(self, table_name: str) -> bool:
        """Check if this default applies to a given table."""
        if self.table_pattern == table_name:
            return True
        if '*' in self.table_pattern:
            import fnmatch
            return fnmatch.fnmatch(table_name, self.table_pattern)
        return False


# Default field defaults for Odoo 12.0 -> 16.0 migration
DEFAULT_FIELD_DEFAULTS = [
    # account_journal
    FieldDefault(
        table_pattern="account_journal",
        field_name="invoice_reference_type",
        default_value="invoice",
        description="Default invoice reference type for journals"
    ),
    FieldDefault(
        table_pattern="account_journal",
        field_name="invoice_reference_model",
        default_value="odoo",
        description="Default invoice reference model"
    ),
    
    # account_account
    FieldDefault(
        table_pattern="account_account",
        field_name="account_type",
        default_value="asset_current",
        description="Default account type - should be overridden by transformation"
    ),
    
    # res_partner
    FieldDefault(
        table_pattern="res_partner",
        field_name="is_company",
        default_value="false",
        description="Default: partners are individuals, not companies"
    ),
    FieldDefault(
        table_pattern="res_partner",
        field_name="customer_rank",
        default_value="0",
        description="Default customer rank"
    ),
    FieldDefault(
        table_pattern="res_partner",
        field_name="supplier_rank",
        default_value="0",
        description="Default supplier rank"
    ),
    
    # product_template / product_product
    FieldDefault(
        table_pattern="product_template",
        field_name="type",
        default_value="product",
        description="Default product type: storable product"
    ),
    FieldDefault(
        table_pattern="product_template",
        field_name="invoice_policy",
        default_value="order",
        description="Default invoice policy: invoice on ordered quantities"
    ),
    FieldDefault(
        table_pattern="product_product",
        field_name="type",
        default_value="product",
        description="Default product type: storable product"
    ),
    
    # res_users
    FieldDefault(
        table_pattern="res_users",
        field_name="notification_type",
        default_value="email",
        description="Default notification type"
    ),
    
    # ir_sequence
    FieldDefault(
        table_pattern="ir_sequence",
        field_name="implementation",
        default_value="standard",
        description="Default sequence implementation"
    ),
    FieldDefault(
        table_pattern="ir_sequence",
        field_name="padding",
        default_value="5",
        description="Default sequence padding"
    ),
    
    # account_move
    FieldDefault(
        table_pattern="account_move",
        field_name="move_type",
        default_value="entry",
        description="Default move type: journal entry"
    ),
    
    # account_move_line
    FieldDefault(
        table_pattern="account_move_line",
        field_name="debit",
        default_value="0.0",
        description="Default debit amount"
    ),
    FieldDefault(
        table_pattern="account_move_line",
        field_name="credit",
        default_value="0.0",
        description="Default credit amount"
    ),
    
    # sale_order
    FieldDefault(
        table_pattern="sale_order",
        field_name="state",
        default_value="draft",
        description="Default sale order state"
    ),
    FieldDefault(
        table_pattern="sale_order",
        field_name="invoice_status",
        default_value="no",
        description="Default invoice status"
    ),

    # Required columns a module adds when the *target* has it and the source has not
    # (stock + sale installed only in the template -> sale_stock). Odoo's own field
    # defaults, the same in every version that has the field; checked on a fresh v20
    # template (company 1: direct / 0 / 365). A default for a column the target does
    # not have is dropped before the insert, so these are safe for any version pair.
    FieldDefault(
        table_pattern="sale_order",
        field_name="picking_policy",
        default_value="direct",
        description="sale_stock: Shipping Policy 'As soon as possible' (Odoo's default)"
    ),
    FieldDefault(
        table_pattern="res_company",
        field_name="picking_policy",
        default_value="direct",
        description="sale_stock: company's default shipping policy (Odoo's default)"
    ),
    FieldDefault(
        table_pattern="res_company",
        field_name="security_lead",
        default_value="0",
        description="sale_stock: sales safety days (Odoo's default)"
    ),
    FieldDefault(
        table_pattern="res_company",
        field_name="horizon_days",
        default_value="365",
        description="stock: replenishment horizon in days (Odoo's default)"
    ),
    
    # utm (marketing campaigns): required since Odoo 13/14, absent before. A default
    # names a record by xmlid (ref:), resolved in each target - never a fixed id.
    FieldDefault(
        table_pattern="utm_campaign",
        field_name="user_id",
        default_value="ref:base.user_admin",
        description="Campaign responsible: the administrator (Odoo's default is the creating user)"
    ),
    FieldDefault(
        table_pattern="utm_campaign",
        field_name="stage_id",
        default_value="ref:utm.default_utm_stage",
        description="Campaign stage: 'New', the first stage Odoo ships"
    ),

    # purchase_order
    FieldDefault(
        table_pattern="purchase_order",
        field_name="state",
        default_value="draft",
        description="Default purchase order state"
    ),
    FieldDefault(
        table_pattern="purchase_order",
        field_name="invoice_status",
        default_value="no",
        description="Default invoice status"
    ),
]


class FieldDefaultsLibrary:
    """Library for storing and retrieving field defaults."""
    
    def __init__(self, storage_path: Optional[Path] = None):
        self.storage_path = storage_path or Path(__file__).parent / "user_defaults.json"
        self._defaults: List[FieldDefault] = []
        self._load_defaults()
    
    def _load_defaults(self):
        """Load user-defined defaults from storage."""
        self._defaults = list(DEFAULT_FIELD_DEFAULTS)
        
        if self.storage_path.exists():
            try:
                with open(self.storage_path) as f:
                    user_defaults = json.load(f)
                    for default_data in user_defaults:
                        self._defaults.append(FieldDefault(**default_data))
            except Exception:
                pass
    
    def _save_defaults(self):
        """Save user-defined defaults to storage."""
        user_defaults = [
            d.dict() for d in self._defaults 
            if d not in DEFAULT_FIELD_DEFAULTS
        ]
        with open(self.storage_path, 'w') as f:
            json.dump(user_defaults, f, indent=2)
    
    def find_default(self, table_name: str, field_name: str) -> Optional[FieldDefault]:
        """Find the default value for a specific field in a table."""
        for default in self._defaults:
            if default.field_name == field_name and default.matches_table(table_name):
                return default
        return None
    
    def get_table_defaults(self, table_name: str) -> Dict[str, str]:
        """Get all default values for a table."""
        result = {}
        for default in self._defaults:
            if default.matches_table(table_name):
                result[default.field_name] = default.default_value
        return result
    
    def add_default(self, default: FieldDefault):
        """Add a new user-defined default."""
        # Remove existing default for same table+field if exists
        self._defaults = [
            d for d in self._defaults 
            if not (d.table_pattern == default.table_pattern and d.field_name == default.field_name)
        ]
        self._defaults.append(default)
        self._save_defaults()
    
    def list_defaults(self) -> List[FieldDefault]:
        """List all available defaults."""
        return list(self._defaults)
    
    def remove_default(self, table_pattern: str, field_name: str):
        """Remove a default."""
        self._defaults = [
            d for d in self._defaults 
            if not (d.table_pattern == table_pattern and d.field_name == field_name)
        ]
        self._save_defaults()


# Global instance
defaults_library = FieldDefaultsLibrary()
