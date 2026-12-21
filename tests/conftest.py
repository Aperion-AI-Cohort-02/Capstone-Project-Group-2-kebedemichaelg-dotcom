import pytest

from app.db import connect, init_db
from app.guards.approvals import set_user


@pytest.fixture
def conn():
    c = connect(":memory:")
    init_db(c)
    set_user(c, "mgr-1", "manager")
    set_user(c, "mgr-old", "manager", active=False)  # former manager
    set_user(c, "tech-1", "facilities")
    yield c
    c.close()
