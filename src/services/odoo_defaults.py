"""Odoo XML-RPC service for fetching field defaults."""

import xmlrpc.client
from typing import Dict, Optional, Any, List


class OdooDefaultsService:
    """Get default values from running Odoo instance via XML-RPC."""
    
    def __init__(self, url: str, db: str, username: str, password: str):
        """
        Initialize Odoo connection.
        
        Args:
            url: Odoo URL (e.g., http://localhost:8069)
            db: Database name
            username: Odoo username
            password: Odoo password/API key
        """
        self.url = url.rstrip('/')
        self.db = db
        self.username = username
        self.password = password
        self.uid = None
        self.models = None
        self._connect()
    
    def _connect(self):
        """Authenticate with Odoo."""
        common = xmlrpc.client.ServerProxy(f'{self.url}/xmlrpc/2/common')
        self.uid = common.authenticate(self.db, self.username, self.password, {})
        if not self.uid:
            raise Exception("Authentication failed - check credentials")
        self.models = xmlrpc.client.ServerProxy(f'{self.url}/xmlrpc/2/object')
    
    def _xmlid_ref(self, model: str, res_id: int):
        """'ref:module.name' of a record, or None when it has no xmlid."""
        if not model:
            return None
        rows = self.models.execute_kw(
            self.db, self.uid, self.password, 'ir.model.data', 'search_read',
            [[('model', '=', model), ('res_id', '=', res_id)]],
            {'fields': ['module', 'name'], 'limit': 1})
        return f"ref:{rows[0]['module']}.{rows[0]['name']}" if rows else None

    def get_field_defaults(self, model: str) -> Dict[str, Any]:
        """
        Get default values for a model's fields.
        
        Args:
            model: Odoo model name (e.g., 'account.account')
            
        Returns:
            Dict of {field_name: default_value}
        """
        defaults = {}
        
        try:
            # Get default values via default_get
            all_fields = self.models.execute_kw(
                self.db, self.uid, self.password,
                model, 'fields_get',
                [], {'attributes': ['type', 'required', 'readonly', 'store', 'relation']}
            )
            
            # Get all field names (excluding readonly/computed)
            field_names = [
                f for f, attrs in all_fields.items()
                if not attrs.get('readonly') and attrs.get('store', True)
            ]
            
            # Call default_get with all fields
            default_vals = self.models.execute_kw(
                self.db, self.uid, self.password,
                model, 'default_get',
                [field_names]
            )
            
            # Only include fields that have defaults. A record default (many2one) is kept
            # as ref:module.xmlid - resolved per target at load time, like the library's -
            # when the record has one; x2many defaults do not fit one column.
            for field_name, value in default_vals.items():
                if value is False or value is None or value == []:
                    continue
                attrs = all_fields.get(field_name, {})
                if attrs.get('type') in ('one2many', 'many2many'):
                    continue
                if attrs.get('type') == 'many2one' and isinstance(value, int):
                    value = self._xmlid_ref(attrs.get('relation'), value) or value
                defaults[field_name] = value

        except Exception as e:
            # Do not swallow this. Returning {} makes a refused RPC call
            # ("RPC call on res.users is not allowed") indistinguishable from a model
            # that genuinely has no defaults, and the caller then reports success with
            # nothing applied. The operator needs to see which it was.
            raise RuntimeError(f"Odoo refused the defaults lookup for {model}: {e}") from e

        return defaults
    
    def get_required_fields_without_defaults(self, model: str) -> List[str]:
        """
        Get required fields that have NO default values.
        These fields MUST be mapped for migration to succeed.
        
        Args:
            model: Odoo model name
            
        Returns:
            List of field names that are required but have no defaults
        """
        required_no_default = []
        
        try:
            # Get all fields info
            fields_info = self.models.execute_kw(
                self.db, self.uid, self.password,
                model, 'fields_get',
                [], {'attributes': ['type', 'required', 'readonly', 'store', 'string']}
            )
            
            # Get defaults
            field_names = list(fields_info.keys())
            default_vals = self.models.execute_kw(
                self.db, self.uid, self.password,
                model, 'default_get',
                [field_names]
            )
            
            for field_name, attrs in fields_info.items():
                # Skip readonly, computed, or non-stored fields
                if attrs.get('readonly') or not attrs.get('store', True):
                    continue
                
                # Check if required
                if attrs.get('required'):
                    # Check if has default
                    has_default = (
                        field_name in default_vals and 
                        default_vals[field_name] is not False and 
                        default_vals[field_name] is not None and
                        default_vals[field_name] != []
                    )
                    
                    if not has_default:
                        required_no_default.append(field_name)
                        
        except Exception as e:
            # Same reasoning as get_field_defaults: an empty list must mean "nothing
            # required is unmapped", never "the call failed and nobody noticed".
            raise RuntimeError(
                f"Odoo refused the required-fields lookup for {model}: {e}"
            ) from e

        return required_no_default
    
    def get_field_info(self, model: str) -> Dict[str, Dict[str, Any]]:
        """
        Get comprehensive field info for a model.
        
        Returns:
            Dict of {field_name: {type, required, default, help, string}}
        """
        try:
            fields_info = self.models.execute_kw(
                self.db, self.uid, self.password,
                model, 'fields_get',
                [], {'attributes': ['type', 'required', 'readonly', 'store', 'string', 'help']}
            )
            
            # Get defaults
            field_names = list(fields_info.keys())
            default_vals = self.models.execute_kw(
                self.db, self.uid, self.password,
                model, 'default_get',
                [field_names]
            )
            
            # Merge defaults into field info
            for field_name, attrs in fields_info.items():
                attrs['default'] = default_vals.get(field_name)
                attrs['has_default'] = (
                    attrs['default'] is not False and 
                    attrs['default'] is not None and
                    attrs['default'] != []
                )
            
            return fields_info
            
        except Exception as e:
            print(f"Error getting field info for {model}: {e}")
            return {}
    
    def test_connection(self) -> Dict[str, Any]:
        """Test the Odoo connection and return version info."""
        try:
            common = xmlrpc.client.ServerProxy(f'{self.url}/xmlrpc/2/common')
            version = common.version()
            return {
                'success': True,
                'server_version': version.get('server_version'),
                'protocol_version': version.get('protocol_version'),
                'database': self.db,
                'user_id': self.uid
            }
        except Exception as e:
            return {
                'success': False,
                'error': str(e)
            }


def get_defaults_for_migration(
    odoo_url: str,
    odoo_db: str,
    odoo_user: str,
    odoo_password: str,
    model: str
) -> Dict[str, Any]:
    """
    Convenience function to get defaults for migration.
    
    Returns dict with:
        - defaults: {field_name: default_value}
        - required_no_default: [field_names] (must be mapped!)
        - field_info: {field_name: {type, required, ...}}
    """
    service = OdooDefaultsService(odoo_url, odoo_db, odoo_user, odoo_password)
    
    return {
        'defaults': service.get_field_defaults(model),
        'required_no_default': service.get_required_fields_without_defaults(model),
        'field_info': service.get_field_info(model)
    }
