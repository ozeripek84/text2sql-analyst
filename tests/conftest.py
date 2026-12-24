import pytest

from text2sql import db
from text2sql.knowledge import olist


@pytest.fixture(scope="session")
def tables():
    return set(olist().tables)


@pytest.fixture(scope="session")
def database():
    """Loaded PostgreSQL (embedded, or DATABASE_URL). Run `t2s setup` or the CI fixture first."""
    counts = db.row_counts()
    assert counts.get("olist.orders"), "database is empty: run `uv run t2s setup`"
    return counts
