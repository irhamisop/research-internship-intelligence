"""Tests for FastAPI endpoints and Typer CLI commands."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from src.api.auth import hash_password
from src.api.main import create_app
from src.config import AppSettings, load_config
from src.database.connection import get_database_manager
from src.database.models import CandidateProfile, UserProfile
from src.database.repository import Repository
from src.main import app as cli_app


def test_api_endpoints_and_candidate_deletion(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'api_test.db'}"
    cfg = load_config(settings=AppSettings(RII_DATABASE_URL=db_url, RII_ENV="test"))
    db = get_database_manager(db_url)
    db.create_tables()

    with db.session_scope() as session:
        cand = Repository(session).add_candidate(
            CandidateProfile(full_name="API Test Candidate", country="Canada")
        )
        cand_id = cand.id
        admin = UserProfile(
            email="admin@rii.test",
            password_hash=hash_password("AdminPass123!"),
            full_name="Admin User",
            educational_level="PhD",
            role="admin",
            is_active=True,
        )
        session.add(admin)

    api_app = create_app(config=cfg, db_manager=db)
    with TestClient(api_app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        summary = client.get("/config/summary")
        assert summary.status_code == 200
        assert summary.json()["total_platforms"] >= 10

        login = client.post("/auth/login", json={"email": "admin@rii.test", "password": "AdminPass123!"})
        assert login.status_code == 200
        admin_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        stats = client.get("/stats", headers=admin_headers)
        assert stats.status_code == 200
        assert stats.json()["candidates"] == 1

        candidates = client.get("/candidates?country=Canada", headers=admin_headers)
        assert candidates.status_code == 200
        assert len(candidates.json()) == 1

        deleted = client.delete(f"/candidates/{cand_id}", headers=admin_headers)
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True

        missing = client.delete(f"/candidates/{cand_id}", headers=admin_headers)
        assert missing.status_code == 404


def test_cli_init_db_and_config(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "cli_test.db"
    monkeypatch.setenv("RII_DATABASE_URL", f"sqlite:///{db_file}")

    runner = CliRunner()
    init_res = runner.invoke(cli_app, ["init-db"])
    assert init_res.exit_code == 0
    assert "Database Initialized" in init_res.stdout

    cfg_res = runner.invoke(cli_app, ["config", "--section", "scoring"])
    assert cfg_res.exit_code == 0
    assert "research_interest_alignment" in cfg_res.stdout

    disc_res = runner.invoke(cli_app, ["discover", "--discipline", "robotics", "--platform", "youtube"])
    assert disc_res.exit_code == 0
    assert "youtube" in disc_res.stdout
