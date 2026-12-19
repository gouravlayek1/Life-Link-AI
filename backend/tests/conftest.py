import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.world import World


@pytest.fixture
def world(tmp_path):
    return World("hyderabad", data_dir=tmp_path)


@pytest.fixture
def client(world):
    # The background ticker is disabled so tests control time explicitly.
    with TestClient(create_app(world, run_ticker=False)) as c:
        yield c
