import os
from collections.abc import Iterator

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from resolve import db
from resolve.api import create_app


@pytest.fixture
def engine() -> Iterator[sa.Engine]:
    url = os.environ["RESOLVE_DATABASE_URL"]
    if sa.make_url(url).database != "resolve_test":
        pytest.fail("Use a separate resolve_test database")
    engine = db.engine_for(url)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def client(engine: sa.Engine) -> Iterator[TestClient]:
    with TestClient(create_app(engine), base_url="http://testserver/api/v1/") as c:
        yield c
