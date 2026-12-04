"""create_schema() alone builds a consistent schema: every foreign key it creates points to a table it registers.

Prod-fixture tests (e.g. tests/test_molex_key_compatibility.py) call create_schema in a fresh process; a table owner missing
from create_schema then fails with NoReferencedTableError only when such a test runs alone (production_vna_checks, 04.12.2026).
"""

import json
import subprocess
import sys
from pathlib import Path

PROBE = """
import json
from sqlalchemy import create_engine, inspect
from app.shared.persistence import Base, create_schema
engine = create_engine("sqlite://")
create_schema(engine)
created = set(inspect(engine).get_table_names())
targets = {key.column.table.name for table in Base.metadata.tables.values() for key in table.foreign_keys}
print(json.dumps({"created": sorted(created), "targets": sorted(targets)}))
"""


def test_create_schema_in_a_fresh_process_resolves_every_foreign_key():
    backend = Path(__file__).resolve().parents[2]
    run = subprocess.run([sys.executable, "-c", PROBE], cwd=backend, capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stderr[-2000:]
    result = json.loads(run.stdout.strip().splitlines()[-1])
    assert "production_vna_checks" in result["created"]
    assert set(result["targets"]) <= set(result["created"])
