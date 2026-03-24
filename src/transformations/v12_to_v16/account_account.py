"""Transformations for account_account table: v12.0 -> v16.0"""

from ..base import BaseTransformation, FieldTransformation
from ..registry import register_transformation


@register_transformation
class AccountAccountTransformation(BaseTransformation):
    """Transformation for account_account from Odoo 12.0 to 16.0.
    
    Key changes:
    - New 'account_type' field replaces internal_type/internal_group logic
    - account_type is a Selection field with specific values
    """
    
    source_version = "12.0"
    target_version = "16.0"
    table_name = "account_account"
    
    # Mapping from (internal_type, internal_group) -> account_type
    ACCOUNT_TYPE_MAPPING = {
        # View accounts
        ('view', 'view'): 'view',
        
        # Receivable/Payable
        ('receivable', 'asset'): 'asset_receivable',
        ('payable', 'liability'): 'liability_payable',
        
        # Liquidity (Cash/Bank)
        ('liquidity', 'asset'): 'asset_cash',
        ('liquidity', 'liability'): 'liability_credit_card',
        
        # Asset accounts
        ('other', 'asset'): 'asset_current',
        ('other', 'fixed'): 'asset_fixed',
        ('other', 'non_current'): 'asset_non_current',
        
        # Liability accounts
        ('other', 'liability'): 'liability_current',
        ('other', 'non_current'): 'liability_non_current',
        
        # Income/Expense
        ('other', 'income'): 'income',
        ('other', 'expense'): 'expense',
        ('other', 'income_other'): 'income_other',
        ('other', 'expense_depreciation'): 'expense_depreciation',
        
        # Equity
        ('other', 'equity'): 'equity',
    }
    
    def get_field_transformations(self):
        """Define field transformations for account_account."""
        return {
            'account_type': FieldTransformation(
                target_field='account_type',
                source_fields=['internal_type', 'internal_group'],
                transform_fn=self.compute_account_type,
                description='Compute account_type from v12 internal_type and internal_group'
            ),
            # Add more field transformations here as needed
        }
    
    def compute_account_type(self, row: dict) -> str:
        """Compute account_type based on internal_type and internal_group.
        
        In Odoo 12:
        - internal_type: view, receivable, payable, liquidity, other, consolidated
        - internal_group: view, asset, liability, income, expense, equity
        
        In Odoo 16:
        - account_type: view, asset_receivable, liability_payable, asset_cash, etc.
        """
        internal_type = row.get('internal_type') or 'other'
        internal_group = row.get('internal_group') or 'asset'
        
        # Get mapped value or default
        account_type = self.ACCOUNT_TYPE_MAPPING.get(
            (internal_type, internal_group), 
            'asset_current'  # Safe default
        )
        
        return account_type
    
    def pre_transform_row(self, row: dict) -> dict:
        """Prepare row before field transformations."""
        # Ensure required fields exist
        if 'internal_type' not in row:
            row['internal_type'] = 'other'
        if 'internal_group' not in row:
            row['internal_group'] = 'asset'
        return row
    
    def post_transform_row(self, row: dict) -> dict:
        """Clean up row after transformations."""
        # Remove v12-only fields that don't exist in v16
        fields_to_remove = ['internal_type', 'internal_group']  # Only if v16 doesn't have them
        # Note: Keep them if you want to store as x_legacy_*, otherwise delete
        
        return row


# Additional transformation functions that can be reused

def compute_account_type_simple(internal_type: str, internal_group: str) -> str:
    """Standalone function for computing account_type.
    
    Can be used in other transformations or called directly.
    """
    mapping = {
        ('view', 'view'): 'view',
        ('receivable', 'asset'): 'asset_receivable',
        ('payable', 'liability'): 'liability_payable',
        ('liquidity', 'asset'): 'asset_cash',
        ('liquidity', 'liability'): 'liability_credit_card',
        ('other', 'asset'): 'asset_current',
        ('other', 'liability'): 'liability_current',
        ('other', 'income'): 'income',
        ('other', 'expense'): 'expense',
        ('other', 'equity'): 'equity',
    }
    return mapping.get((internal_type, internal_group), 'asset_current')
