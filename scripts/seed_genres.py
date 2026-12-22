"""Seed the genres table from the host.

    python scripts/seed_genres.py

KEPT AS A THIN SHIM. The genre rows moved to gateway/migrations/002_genres.sql
in Phase 9 step 3, and scripts/create_tables.py applies every file in that
directory -- so this script and that one now do the same thing, and running
either is enough. It survives because CLAUDE.md and months of muscle memory name
it, and because deleting a command people type is a worse surprise than keeping
one that still works.

The genre list used to be a Python literal here, guarded by a read-then-write
existence check. The SQL version is one statement per genre
(INSERT ... SELECT ... WHERE NOT EXISTS), which is both idempotent and immune to
two migrate containers racing -- a property the Python version did not have.
"""
import runpy
from pathlib import Path

print("seed_genres.py now applies gateway/migrations/*.sql, which includes the")
print("genres. Running scripts/create_tables.py, which does exactly that.\n")

runpy.run_path(
    str(Path(__file__).resolve().parent / "create_tables.py"),
    run_name="__main__",
)
