from app.config import Settings
from app.db.client import _safe_target


def test_compose_mongo_uri(monkeypatch) -> None:
    monkeypatch.delenv("MONGODB_URL", raising=False)
    monkeypatch.setenv("MONGO_URI", "mongodb://mongo:27017")
    assert Settings(_env_file=None).mongodb_url == "mongodb://mongo:27017"


def test_mongodb_url_still_works(monkeypatch) -> None:
    monkeypatch.delenv("MONGO_URI", raising=False)
    monkeypatch.setenv("MONGODB_URL", "mongodb://localhost:27017")
    assert Settings(_env_file=None).mongodb_url == "mongodb://localhost:27017"


def test_safe_target_handles_multiple_hosts() -> None:
    url = "mongodb://user:secret@db1:27017,db2:27017/tartarus?replicaSet=rs0"
    assert _safe_target(url) == "db1:27017,db2:27017"
    