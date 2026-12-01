"""The snapshot join-date migration adds the column, fills it in from Cadets
for everyone still there, and undoes cleanly."""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

MIGRATION = Path(__file__).parent / "alembic/versions/s1n2a3p4j5d6_cadet_snapshot_joined_on.py"


def _run(engine, step):
    spec = importlib.util.spec_from_file_location("snapshot_joined_on_migration", MIGRATION)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        getattr(migration, step)()


def test_upgrade_backfills_current_cadets_and_leaves_leavers_empty_and_downgrade_removes_it():
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(sa.text('CREATE TABLE "Cadets" (cin BIGINT PRIMARY KEY, joined_on DATE)'))
        conn.execute(sa.text('CREATE TABLE "Cadet_Snapshots" (id INTEGER PRIMARY KEY, cin BIGINT)'))
        conn.execute(sa.text("INSERT INTO \"Cadets\" VALUES (1, '2026-09-22'), (2, NULL)"))
        # cin 3 has left: their join date went with them.
        conn.execute(sa.text('INSERT INTO "Cadet_Snapshots" (cin) VALUES (1), (1), (2), (3)'))

    _run(engine, "upgrade")
    with engine.begin() as conn:
        rows = conn.execute(sa.text('SELECT cin, joined_on FROM "Cadet_Snapshots" ORDER BY id')).all()
    assert rows == [(1, "2026-09-22"), (1, "2026-09-22"), (2, None), (3, None)]

    _run(engine, "downgrade")
    assert "joined_on" not in {c["name"] for c in sa.inspect(engine).get_columns("Cadet_Snapshots")}
