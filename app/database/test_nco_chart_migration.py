"""The migration that adds the NCO chart's table builds the one the model reads."""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from database.models import NcoChartEntry

MIGRATION = Path(__file__).parent / "alembic/versions/n1c2o3c4h5t6_add_nco_chart_entries.py"


def test_upgrading_builds_the_models_table_and_downgrading_removes_it():
    spec = importlib.util.spec_from_file_location("nco_chart_migration", MIGRATION)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    engine = sa.create_engine("sqlite://")
    meta = sa.MetaData()
    sa.Table("Cadets", meta, sa.Column("cin", sa.BigInteger, primary_key=True))
    meta.create_all(engine)
    table = NcoChartEntry.__table__
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        migration.upgrade()
        built = {c["name"]: c["nullable"] for c in sa.inspect(conn).get_columns(table.name)}
        assert built == {c.name: c.nullable for c in table.columns}
        migration.downgrade()
        assert not sa.inspect(conn).has_table(table.name)
