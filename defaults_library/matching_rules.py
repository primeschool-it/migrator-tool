"""Matching Rules Library - Reusable criteria for ID matching across projects."""

from typing import List, Optional
from pydantic import BaseModel
import json
from pathlib import Path


class MatchingRule(BaseModel):
    """A reusable matching rule for a table pattern."""
    
    table_pattern: str  # Exact table name or regex pattern
    columns: List[str]  # Columns to match on (same in target and source)
    description: str  # Human-readable explanation
    priority: int = 0  # Higher = more specific, checked first

    # What to do when a source row matches a row that already exists in the target.
    # "update" overwrites it with the source's values; "skip" leaves the target's row
    # alone. Skip is right where the template's value is the correct one for the new
    # version - system parameters and external ids are the clear cases.
    on_existing: str = "update"
    
    def matches_table(self, table_name: str) -> bool:
        """Check if this rule applies to a given table."""
        # Exact match
        if self.table_pattern == table_name:
            return True
        # Pattern match (simple * wildcard)
        if '*' in self.table_pattern:
            import fnmatch
            return fnmatch.fnmatch(table_name, self.table_pattern)
        return False


# Default matching rules library
DEFAULT_MATCHING_RULES = [
    MatchingRule(
        table_pattern="res_users",
        columns=["login"],
        description="Match users by login/email address",
        priority=100
    ),
    MatchingRule(
        table_pattern="res_partner",
        columns=["email", "name"],
        description="Match partners by email and name",
        priority=100
    ),
    MatchingRule(
        table_pattern="account_journal",
        columns=["code", "company_id"],
        # Up to 16 Odoo created journals in code when installing a chart of accounts,
        # with no xmlid (from 17 they get account.<company>_sale ...), so xmlid matching
        # finds nothing for a 16 source. Code is unique per company in every version
        # (account_journal_code_company_uniq), so this key is exact, not a guess.
        description="Match journals by code within company (v16 and older journals have no xmlid)",
        priority=100
    ),
    MatchingRule(
        table_pattern="account_payment_method_line",
        # A journal's payment method line is that journal + that method (Manual in,
        # Manual out...). The template's journals already have theirs; without this the
        # source's were inserted next to them. journal_id is optional in v20 (ON DELETE
        # SET NULL), so these rows are not "owned" lines and matched_lines does not apply.
        columns=["journal_id", "payment_method_id"],
        description="Match payment method lines by journal and payment method",
        priority=100
    ),
    MatchingRule(
        table_pattern="account_account",
        columns=["code", "company_id"],
        description="Match accounts by code within company",
        priority=100
    ),
    MatchingRule(
        table_pattern="ir_config_parameter",
        columns=["key"],
        description=(
            "Match system parameters by key, and keep the target's value. `key` alone "
            "is the unique constraint (ir_config_parameter_key_uniq); matching on "
            "key+value would fail to recognise a parameter whose value differs and "
            "then insert a duplicate key, which is the error this rule exists to stop."
        ),
        priority=100,
        on_existing="skip",
    ),
    MatchingRule(
        table_pattern="ir_model_data",
        columns=["module", "name"],
        description=(
            "Match external ids by module+name (their unique index) and keep the "
            "target's, which points at the v16 record"
        ),
        priority=100,
        on_existing="skip",
    ),
    MatchingRule(
        table_pattern="ir_sequence",
        columns=["code", "company_id"],
        description="Match sequences by code within company",
        priority=100
    ),
    MatchingRule(
        table_pattern="product_product",
        columns=["default_code"],
        description="Match products by internal reference (SKU)",
        priority=100
    ),
    MatchingRule(
        table_pattern="product_template",
        columns=["name"],
        description="Match product templates by name",
        priority=90
    ),
    MatchingRule(
        table_pattern="res_company",
        columns=["name"],
        description="Match companies by name",
        priority=100
    ),
    # No catch-all fallback rule. There used to be `* -> ["id"]`, which contradicts the
    # premise of the whole tool: primary keys are project-specific and the target already
    # holds the template's rows, so a source id never identifies the same record in the
    # target. It also made find_rule() answer every table, so "is there a rule for this?"
    # could not be asked. Tables with no rule are left for the operator to decide.
]


class MatchingRuleLibrary:
    """Library for storing and retrieving matching rules."""
    
    def __init__(self, storage_path: Optional[Path] = None):
        self.storage_path = storage_path or Path(__file__).parent / "user_rules.json"
        self._rules: List[MatchingRule] = []
        self._load_rules()
    
    def _load_rules(self):
        """Load user-defined rules from storage."""
        self._rules = list(DEFAULT_MATCHING_RULES)
        
        if self.storage_path.exists():
            try:
                with open(self.storage_path) as f:
                    user_rules = json.load(f)
                    for rule_data in user_rules:
                        self._rules.append(MatchingRule(**rule_data))
            except Exception:
                pass
        
        # Sort by priority (highest first)
        self._rules.sort(key=lambda r: r.priority, reverse=True)
    
    def _save_rules(self):
        """Save user-defined rules to storage."""
        user_rules = [
            rule.dict() for rule in self._rules 
            if rule not in DEFAULT_MATCHING_RULES
        ]
        with open(self.storage_path, 'w') as f:
            json.dump(user_rules, f, indent=2)
    
    def find_rule(self, table_name: str) -> Optional[MatchingRule]:
        """Find the best matching rule for a table."""
        for rule in self._rules:
            if rule.matches_table(table_name):
                return rule
        return None
    
    def add_rule(self, rule: MatchingRule):
        """Add a new user-defined rule."""
        # Remove existing rule for same pattern if exists
        self._rules = [r for r in self._rules if r.table_pattern != rule.table_pattern]
        self._rules.append(rule)
        self._rules.sort(key=lambda r: r.priority, reverse=True)
        self._save_rules()
    
    def list_rules(self) -> List[MatchingRule]:
        """List all available rules."""
        return list(self._rules)
    
    def suggest_rule(self, table_name: str, columns: List[str]) -> Optional[MatchingRule]:
        """Suggest a rule based on common patterns."""
        # Look for 'code' column (common in Odoo)
        if 'code' in columns and 'company_id' in columns:
            return MatchingRule(
                table_pattern=table_name,
                columns=["code", "company_id"],
                description=f"Match {table_name} by code within company",
                priority=80
            )
        
        # Look for 'name' column
        if 'name' in columns:
            return MatchingRule(
                table_pattern=table_name,
                columns=["name"],
                description=f"Match {table_name} by name",
                priority=50
            )
        
        # Look for 'email' column
        if 'email' in columns:
            return MatchingRule(
                table_pattern=table_name,
                columns=["email"],
                description=f"Match {table_name} by email",
                priority=70
            )
        
        # Look for 'login' column
        if 'login' in columns:
            return MatchingRule(
                table_pattern=table_name,
                columns=["login"],
                description=f"Match {table_name} by login",
                priority=70
            )
        
        # Look for 'default_code' column (product SKU)
        if 'default_code' in columns:
            return MatchingRule(
                table_pattern=table_name,
                columns=["default_code"],
                description=f"Match {table_name} by internal reference",
                priority=70
            )
        
        return None


# Global instance
library = MatchingRuleLibrary()
