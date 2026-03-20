"""Database preparation service.

This is inspired by ``odoo-migration/prepare_database.py`` but adapted for
the Flask app. It now follows the same high-level flow as the legacy
script:

1. Drop the *target* database and recreate it from the configured
   template database.
2. Connect to source and freshly-cloned target.
3. Update foreign key constraints to use ``ON UPDATE CASCADE``.
4. Create backup ``x_legacy_id`` columns and perform key-mapping logic.
"""

import os
import psycopg2
from psycopg2 import extras
from src.models import get_session_local, MigrationProject


def _drop_and_create_db_from_template(project: MigrationProject, log: list[str]) -> bool:
    """Recreate the target DB from the template, like the legacy script.

    Uses the Postgres superuser from ``DatabaseConfig`` when available;
    otherwise falls back to the target user. Connects to the maintenance
    ``postgres`` database to run DROP/CREATE DATABASE statements.
    """
    template_db = (getattr(project, "template_db", "") or "").strip()
    target_db = (getattr(project, "target_db", "") or "").strip()
    host = getattr(project, "target_host", "localhost")
    owner = getattr(project, "target_user", "")

    if not template_db or not target_db or not owner:
        log.append("Template/target database or owner not configured; cannot recreate target from template.❌")
        return False

    pg_superuser = (getattr(project, "pg_superuser", None) or owner) or "postgres"
    pg_superpass = getattr(project, "pg_superpass", None) or getattr(project, "target_password", "")

    try:
        admin_conn = psycopg2.connect(
            host=host,
            dbname="postgres",
            user=pg_superuser,
            password=pg_superpass,
        )
        admin_cr = admin_conn.cursor(cursor_factory=extras.DictCursor)

        # Terminate existing connections to template and target databases
        for dbname in (template_db, target_db):
            admin_cr.execute(
                """
                SELECT pg_terminate_backend(pid)
                FROM pg_stat_activity
                WHERE datname = %s
                  AND pid <> pg_backend_pid()
                """,
                (dbname,),
            )
        admin_conn.commit()

        from psycopg2 import sql

        # Drop existing target database
        drop_q = sql.SQL("DROP DATABASE IF EXISTS {db}").format(
            db=sql.Identifier(target_db)
        )
        admin_cr.execute(drop_q)

        # Recreate target from template, with target user as owner
        create_q = sql.SQL(
            "CREATE DATABASE {db} WITH TEMPLATE {tmpl} OWNER {owner}"
        ).format(
            db=sql.Identifier(target_db),
            tmpl=sql.Identifier(template_db),
            owner=sql.Identifier(owner),
        )
        admin_cr.execute(create_q)
        admin_conn.commit()
        admin_conn.close()

        log.append(
            f"Dropped and recreated target database '{target_db}' from template '{template_db}'.✅"
        )
        return True
    except Exception as e:  # pragma: no cover - defensive
        log.append(f"Error recreating target database from template: {e}❌")
        return False


def run_prepare_database(project_id: int):
    """Prepare database for a specific project using its own DB config."""
    Session = get_session_local()
    session_db = Session()
    project = session_db.query(MigrationProject).filter_by(id=project_id).first()
    log: list[str] = []
    if not project:
        return False, "Project not found."

    if not (project.source_host and project.source_db and project.source_user and project.source_password and
            project.target_host and project.target_db and project.target_user and project.target_password):
        return False, "Project database configuration is incomplete. Please edit the project and fill all DB fields."

    try:
        # Step 1: Recreate target database from template FIRST
        # This must happen before we try to connect to the target
        if not _drop_and_create_db_from_template(project, log):
            return False, "\n".join(log)

        # Step 2: Now connect to source and the newly created target
        log.append("Connecting to source and target databases...")
        src_conn_string = (
            f"host='{project.source_host}' dbname='{project.source_db}' "
            f"user='{project.source_user}' password='{project.source_password}'"
        )
        dst_conn_string = (
            f"host='{project.target_host}' dbname='{project.target_db}' "
            f"user='{project.target_user}' password='{project.target_password}'"
        )
        try:
            src_conn = psycopg2.connect(src_conn_string)
            dst_conn = psycopg2.connect(dst_conn_string)
            src_cr = src_conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
            dst_cr = dst_conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
            src_cr.execute('SELECT 1')
            dst_cr.execute('SELECT 1')
            log.append("Connected to both databases.✅")
        except Exception as e:
            log.append(f"Connected to both databases.❌\nError: {e}")
            return False, "\n".join(log)

        # 2. Ensure FOREIGN_KEY_VIEW exists
        log.append("Ensuring FOREIGN_KEY_VIEW exists...")
        try:
            dst_cr.execute("""
                CREATE OR REPLACE VIEW FOREIGN_KEY_VIEW AS
                SELECT tc.table_name, kcu.column_name, ccu.table_name AS foreign_table_name, ccu.column_name AS foreign_column_name, ccu.constraint_name AS constraint_name
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage kcu ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema
                JOIN information_schema.constraint_column_usage ccu ON ccu.constraint_name = tc.constraint_name AND ccu.constraint_schema = tc.constraint_schema
                WHERE tc.constraint_type = 'FOREIGN KEY';
            """)
            dst_conn.commit()
            log.append("FOREIGN_KEY_VIEW created or replaced.✅")
        except Exception as e:
            log.append(f"Error creating FOREIGN_KEY_VIEW: {e}❌")
            return False, "\n".join(reversed(log))

        # 3. SET_ON_UPDATE_CASCADE: Set up foreign key constraints with ON UPDATE CASCADE
        log.append("Setting up foreign key constraints (ON UPDATE CASCADE)...")
        try:
            # Prefer using superuser credentials if provided in config to ensure we have permissions
            use_sup = False
            sup_conn = None
            sup_cr = None
            try:
                pg_superuser = getattr(project, 'pg_superuser', None)
                pg_superpass = getattr(project, 'pg_superpass', None)
                if pg_superuser and pg_superpass:
                    try:
                        sup_conn = psycopg2.connect(host=project.target_host, dbname=project.target_db, user=pg_superuser, password=pg_superpass)
                        sup_cr = sup_conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
                        use_sup = True
                        log.append(f"Connected as superuser '{pg_superuser}' for constraint updates.")
                    except Exception as e:
                        log.append(f"Could not connect as superuser '{pg_superuser}': {e}. Will attempt with target user.")
            except Exception:
                pass

            # Query the view using the normal dst_cr
            dst_cr.execute("SELECT table_name, foreign_table_name, column_name, foreign_column_name, constraint_name FROM FOREIGN_KEY_VIEW")
            results = dst_cr.fetchall()
            # Use psycopg2.sql to safely compose identifier-based queries
            from psycopg2 import sql
            executor_cr = sup_cr if use_sup else dst_cr
            executor_conn = sup_conn if use_sup else dst_conn

            for result in results:
                main_table_name = result['table_name']
                foreign_table_name = result['foreign_table_name']
                main_table_col = result['column_name']
                foreign_table_col = result['foreign_column_name']
                constraint = result['constraint_name']
                try:
                    drop_q = sql.SQL('ALTER TABLE {tbl} DROP CONSTRAINT {cons}').format(
                        tbl=sql.Identifier(main_table_name),
                        cons=sql.Identifier(constraint)
                    )
                    add_q = sql.SQL('ALTER TABLE {tbl} ADD CONSTRAINT {cons} FOREIGN KEY ({col}) REFERENCES {ftbl} ({fcol}) ON UPDATE CASCADE').format(
                        tbl=sql.Identifier(main_table_name),
                        cons=sql.Identifier(constraint),
                        col=sql.Identifier(main_table_col),
                        ftbl=sql.Identifier(foreign_table_name),
                        fcol=sql.Identifier(foreign_table_col)
                    )
                    executor_cr.execute(drop_q)
                    executor_cr.execute(add_q)
                    if executor_conn:
                        executor_conn.commit()
                    log.append(f"Updated constraint {constraint} on {main_table_name}.✅")
                except Exception as e:
                    log.append(f"Error updating constraint {constraint} on {main_table_name}: {e}❌")
                    log.append("Aborting: Could not update all constraints to ON UPDATE CASCADE.❌")
                    if sup_conn:
                        sup_conn.close()
                    return False, "\n".join(reversed(log))
            if sup_conn:
                sup_conn.close()
        except Exception as e:
            log.append(f"Error running SET_ON_UPDATE_CASCADE: {e}❌")
            log.append("Aborting: Could not update all constraints to ON UPDATE CASCADE.❌")
            return False, "\n".join(reversed(log))

        log.append("Preparing database: mapping, backup, and update logic (no drop/create)...")

        # 3. Scan models from ir_model_data in target DB
        log.append("Scanning models from ir_model_data in target DB...")
        dst_cr.execute("SELECT DISTINCT(model) FROM ir_model_data ORDER BY model;")
        models = [row[0] for row in dst_cr.fetchall()]
        # Optionally add special models as in legacy script
        models += ['account.journal', 'account.account']
        log.append(f"Found {len(models)} models.")

        # Example SKIP_MODELS, replace with your actual skip list or config
        SKIP_MODELS = set([
            'base.automation', 'base.import', 'base.report', 'base.mixin', 'base.transient', 'base.wizard','ir_actions', 'ir_actions_act_url',
            'ir.actions.act_url', 'ir.actions.act_window', 'ir.actions.act_window.view',
                                'ir.actions.client',
                                'ir.actions.report', 'ir.actions.server', 'ir.actions.todo',
                                'ir.config_parameter',
                                'ir.cron', 'ir.filters', 'ir.model.access', 'ir.model.constraint', 'ir.model.fields',
                                'ir.model',
                                'ir.ui.view', 'ir.model.data', 'ir.model.fields.selection', 'ir.module.category',
                                'ir.module.module',
                                'ir.property', 'ir.rule', 'ir.ui.menu',
                                'account.account.template',
                                'account.edi.format', 'account.incoterms', 'res.groups',
            # ... add more as needed ...
        ])

        def create_backup_column(cr, table):
            backup_column = 'x_legacy_id'
            if table == 'ir_model_data':
                backup_column = 'x_legacy_res_id'
                cr.execute("DROP INDEX IF EXISTS ir_model_data_module_name_uniq_index;")
                cr.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {backup_column} int;")
                backup_column = 'x_legacy_name'
                cr.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {backup_column} VARCHAR;")
                cr.execute(f"UPDATE {table} SET x_legacy_res_id=res_id, x_legacy_name=name;")
            else:
                cr.execute(f"SELECT count(*) FROM information_schema.columns WHERE table_name = '{table}' AND column_name = '{backup_column}';")
                exists_bkp_column = cr.fetchone()[0]
                if not exists_bkp_column:
                    cr.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {backup_column} int;")
                    cr.execute(f"UPDATE {table} SET x_legacy_id=id;")
            return True

        # For each model, create backup columns if not skipped
        any_errors = False
        for model in models:
            if model in SKIP_MODELS:
                log.append(f"Skipping model {model} (in SKIP_MODELS)")
                continue
            table_src = model.replace('.', '_')  # For mapping, you may want to use config.get_src_model if available
            table_dst = model.replace('.', '_')
            try:
                create_backup_column(dst_cr, table_dst)
                log.append(f"Created backup columns for table {table_dst}.✅")
            except Exception as e:
                log.append(f"Error creating backup columns for {table_dst}: {e}❌")
                any_errors = True


        # --- Mapping keys (XML-ID and column-based) ---
        log.append("\n--- Mapping keys between source and target tables ---")
        KEYS_MAPPING = {}
        def get_xml_data(cr, model):
            cr.execute(f"SELECT name, res_id FROM ir_model_data WHERE model=%s", (model,))
            return dict(cr.fetchall())
        def get_records(cr, query):
            cr.execute(query)
            result = cr.fetchall()
            result = [['_'.join(map(str, r[:-1])), r[-1]] for r in result]
            return dict(result)
        # Simulate default_values as empty for now (should be loaded from config/defaults)
        default_values = {}
        for model in models:
            if model in SKIP_MODELS:
                continue
            model_src = model  # In legacy: config.get_src_model(model)
            model_dst = model
            table_src = model_src.replace('.', '_')
            table_dst = model_dst.replace('.', '_')
            KEYS_MAPPING.setdefault(model_dst, {})
            try:
                # XML-ID mapping
                src_records = get_xml_data(src_cr, model_src)
                dst_records = get_xml_data(dst_cr, model_dst)
                for key in dst_records.keys():
                    if key in src_records.keys():
                        KEYS_MAPPING[model_dst][dst_records[key]] = src_records[key]
                # Column-based mapping if mapping_columns defined
                mapping_cols = default_values.get(model_dst, {}).get('mapping_columns')
                if mapping_cols:
                    query_src = f"SELECT {mapping_cols}, id FROM {table_src};"
                    query_dst = f"SELECT {mapping_cols}, id FROM {table_dst};"
                    src_map = get_records(src_cr, query_src)
                    dst_map = get_records(dst_cr, query_dst)
                    for key in dst_map.keys():
                        if key in src_map.keys():
                            KEYS_MAPPING[model_dst][dst_map[key]] = src_map[key]
                log.append(f"Mapped keys for model {model_dst}.✅")
            except Exception as e:
                log.append(f"Error mapping keys for model {model_dst}: {e}❌")
                any_errors = True

        # --- Update PKs in target DB and ir_model_data ---
        log.append("\n--- Updating PKs and syncing ir_model_data ---")
        def reset_ir_model_data(cr, table, dst_pky_old, dst_pky_new):
            cr.execute(f"SELECT id, name FROM ir_model_data WHERE model=%s AND res_id=%s", (table, dst_pky_old))
            row = cr.fetchone()
            if row:
                model_data_id, model_data_name = row
                cr.execute(f"UPDATE ir_model_data SET name=%s, res_id=%s WHERE model=%s AND id=%s", (model_data_name, dst_pky_new, table, model_data_id))
            return True
        def get_max_count(cr, table):
            # Check if table exists before querying
            cr.execute("""
                SELECT EXISTS (
                    SELECT 1 FROM information_schema.tables WHERE table_name=%s
                )
            """, (table,))
            if not cr.fetchone()[0]:
                return None
            cr.execute(f"SELECT max(id) FROM {table}")
            return cr.fetchone()[0]
        def update_key_unmapped(cr, table, dst_pkey):
            model = table.replace('_', '.')
            src_table = model.replace('.', '_')
            max_count_src = get_max_count(src_cr, src_table)
            max_count_dst = get_max_count(dst_cr, table)
            # If table doesn't exist, skip
            if max_count_dst is None:
                log.append(f"Skipping PK update for {table}: table does not exist.")
                return False
            src_cr.execute("""
                SELECT EXISTS (
                    SELECT 1 FROM information_schema.tables WHERE table_name=%s
                )
            """, (src_table,))
            if not src_cr.fetchone()[0]:
                log.append(f"Skipping PK update for {src_table}: source table does not exist.")
                return False
            src_cr.execute(f"SELECT exists (SELECT id FROM {src_table} WHERE id=%s);", (dst_pkey,))
            src_exists = src_cr.fetchone()[0]
            if src_exists:
                max_count = max(max_count_dst, max_count_src) + 1
                dst_cr.execute(f"UPDATE {table} SET id=%s WHERE x_legacy_id=%s;", (max_count, dst_pkey))
                reset_ir_model_data(dst_cr, model, dst_pkey, max_count)
            return True
        def update_pkey_mapped(cr, table, dst_pkey, new_pkey):
            model = table.replace('_', '.')
            cr.execute(f"SELECT exists (SELECT id FROM {table} WHERE id=%s);", (new_pkey,))
            dst_exists = cr.fetchone()[0]
            if dst_exists:
                max_count_src = get_max_count(src_cr, table)
                max_count_dst = get_max_count(dst_cr, table)
                max_count = max(max_count_dst, max_count_src) + 1
                cr.execute(f"UPDATE {table} SET id=%s WHERE id=%s;", (max_count, new_pkey))
                reset_ir_model_data(dst_cr, model, new_pkey, max_count)
            cr.execute(f"UPDATE {table} SET id=%s WHERE x_legacy_id=%s;", (new_pkey, dst_pkey))
            reset_ir_model_data(dst_cr, model, dst_pkey, new_pkey)
            return True
        for model in models:
            if model in SKIP_MODELS:
                continue
            table = model.replace('.', '_')
            mapping = KEYS_MAPPING.get(model, {})
            for dst_key, src_key in mapping.items():
                if src_key != dst_key:
                    try:
                        update_pkey_mapped(dst_cr, table, dst_key, src_key)
                        log.append(f"Updated PK for {table}: {dst_key} => {src_key}.✅")
                    except Exception as e:
                        log.append(f"Error updating PK for {table}: {dst_key} => {src_key}: {e}❌")
                        any_errors = True
            # Handle unmapped keys
            # Only try to update PKs if table exists
            dst_cr.execute("""
                SELECT EXISTS (
                    SELECT 1 FROM information_schema.tables WHERE table_name=%s
                )
            """, (table,))
            if dst_cr.fetchone()[0]:
                dst_cr.execute(f"SELECT id FROM {table}")
                dst_ids = [col[0] for col in dst_cr.fetchall()]
                mapped_keys = mapping.keys()
                keys_unmapped = [key for key in dst_ids if key not in mapped_keys]
                for key in keys_unmapped:
                    try:
                        update_key_unmapped(dst_cr, table, key)
                        log.append(f"Updated unmapped PK for {table}: {key}.✅")
                    except Exception as e:
                        log.append(f"Error updating unmapped PK for {table}: {key}: {e}❌")
                        any_errors = True
            else:
                log.append(f"Skipping PK update for {table}: table does not exist.")

        # --- Commit changes ---
        dst_conn.commit()
        src_conn.close()
        dst_conn.close()
        log.append("Connections closed.")
        if any_errors:
            log.append("Database preparation finished with errors.❌")
            return False, "\n".join(reversed(log))
        else:
            log.append("Database preparation complete.✅")
            return True, "\n".join(reversed(log))

        src_conn.close()
        dst_conn.close()
        log.append("Connections closed.")
        if any_errors:
            log.append("Database preparation finished with errors.❌")
            return False, "\n".join(reversed(log))
        else:
            log.append("Database preparation complete.✅")
            return True, "\n".join(reversed(log))
    except Exception as e:
        log.append(f"Error during database preparation: {e}❌")
        return False, "\n".join(log)
        SKIP_MODELS = set([
            'base.automation', 'base.import', 'base.report', 'base.mixin', 'base.transient', 'base.wizard',
            # ... add more as needed ...
        ])

        def create_backup_column(cr, table):
            backup_column = 'x_legacy_id'
            if table == 'ir_model_data':
                backup_column = 'x_legacy_res_id'
                cr.execute("DROP INDEX IF EXISTS ir_model_data_module_name_uniq_index;")
                cr.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {backup_column} int;")
                backup_column = 'x_legacy_name'
                cr.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {backup_column} VARCHAR;")
                cr.execute(f"UPDATE {table} SET x_legacy_res_id=res_id, x_legacy_name=name;")
            else:
                cr.execute(f"SELECT count(*) FROM information_schema.columns WHERE table_name = '{table}' AND column_name = '{backup_column}';")
                exists_bkp_column = cr.fetchone()[0]
                if not exists_bkp_column:
                    cr.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {backup_column} int;")
                    cr.execute(f"UPDATE {table} SET x_legacy_id=id;")
            return True

        # For each model, create backup columns if not skipped
        for model in models:
            if model in SKIP_MODELS:
                log.append(f"Skipping model {model} (in SKIP_MODELS)")
                continue
            table = model.replace('.', '_')
            try:
                create_backup_column(dst_cr, table)
                log.append(f"Created backup columns for table {table}.")
            except Exception as e:
                log.append(f"Error creating backup columns for {table}: {e}")
