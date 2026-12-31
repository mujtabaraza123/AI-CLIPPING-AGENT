"""Used by the update script: how much is recorded in the database? It is only read, never changed or upgraded."""

import sqlite3
import sys
from pathlib import Path

con = sqlite3.connect(Path(sys.argv[1]).resolve().as_uri() + "?mode=ro", uri=True)
print(
    ", ".join(
        f"{con.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]} {name}"
        for table, name in (
            ("sources", "videos"),
            ("clips", "clips"),
            ("publications", "posts"),
            ("authorizations", "permissions"),
        )
    )
)
con.close()
