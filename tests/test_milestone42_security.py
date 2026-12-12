"""Adversarial security boundary tests for Milestone 4.2."""

from __future__ import annotations

import base64
import io
import socket
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from src.api.auth import JWT_ISSUER, hash_password
from src.api.main import create_app
from src.config import AppSettings, load_config
from src.database.connection import DatabaseManager
from src.database.migrations import rollback_migration, run_migrations
from src.database.models import UserProfile
from src.discovery.source_manager import SourceManager
from src.profiles.enrichment import SSRFBlockedError, enrich_from_public_profile


def _make_app(
    tmp_path: Path,
    db_name: str = "sec.db",
    *,
    env: str = "test",
    jwt_secret: str = "",
    rate_limit_enabled: bool = True,
    auth_rpm: int = 100,
    max_upload_bytes: int = 5 * 1024 * 1024,
    max_docx_bytes: int = 10 * 1024 * 1024,
):
    db_url = f"sqlite:///{(tmp_path / db_name).as_posix()}"
    cfg = load_config(
        settings=AppSettings(
            RII_DATABASE_URL=db_url,
            RII_ENV=env,
            RII_JWT_SECRET=jwt_secret,
            RII_RATE_LIMIT_ENABLED=rate_limit_enabled,
            RII_RATE_LIMIT_AUTH_PER_MINUTE=auth_rpm,
            RII_MAX_UPLOAD_BYTES=max_upload_bytes,
            RII_MAX_DOCX_UNCOMPRESSED_BYTES=max_docx_bytes,
        )
    )
    manager = DatabaseManager(db_url)
    manager.create_tables()
    app = create_app(config=cfg, db_manager=manager)
    return cfg, manager, app


def _register(client: TestClient, email: str, password: str = "StrongPass123!", full_name: str = "Student"):
    resp = client.post(
        "/auth/register",
        json={"email": email, "password": password, "full_name": full_name},
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    return data["user"]["id"], {"Authorization": f"Bearer {data['access_token']}"}, data["access_token"]


def _create_admin(manager: DatabaseManager, email: str = "admin@rii.test", password: str = "AdminPass123!") -> int:
    with manager.session_scope() as session:
        admin = UserProfile(
            email=email,
            password_hash=hash_password(password),
            full_name="Platform Admin",
            educational_level="PhD",
            role="admin",
            is_active=True,
        )
        session.add(admin)
        session.flush()
        return admin.id


def test_jwt_secret_required_outside_test_and_ephemeral_in_test(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'jwt_req.db').as_posix()}"
    manager = DatabaseManager(db_url)
    manager.create_tables()

    for env_name in ("development", "production"):
        cfg_missing = load_config(settings=AppSettings(RII_DATABASE_URL=db_url, RII_ENV=env_name, RII_JWT_SECRET=""))
        with pytest.raises(RuntimeError, match="RII_JWT_SECRET"):
            create_app(config=cfg_missing, db_manager=manager)

        cfg_short = load_config(
            settings=AppSettings(RII_DATABASE_URL=db_url, RII_ENV=env_name, RII_JWT_SECRET="too-short-secret")
        )
        with pytest.raises(RuntimeError, match="32"):
            create_app(config=cfg_short, db_manager=manager)

    # In test mode, two apps without explicit secret must not share a static default secret
    _, _, app1 = _make_app(tmp_path, "ephem.db")
    _, _, app2 = _make_app(tmp_path, "ephem.db")
    c1 = TestClient(app1)
    c2 = TestClient(app2)
    _uid, headers1, _tok = _register(c1, "ephem@example.edu")
    assert c2.get("/auth/me", headers=headers1).status_code == 401


def test_registration_login_logout_expiry_and_status_checks(tmp_path: Path) -> None:
    cfg, manager, app = _make_app(
        tmp_path,
        "auth_flow.db",
        env="production",
        jwt_secret="x" * 48,
    )
    client = TestClient(app)

    # Client-supplied role='admin' must be ignored; always created as student
    reg = client.post(
        "/auth/register",
        json={
            "email": "Alice@Example.EDU",
            "password": "AlicePassword123!",
            "full_name": "Alice",
            "role": "admin",
        },
    )
    assert reg.status_code == 201
    assert reg.json()["user"]["role"] == "student"
    assert reg.json()["user"]["email"] == "alice@example.edu"
    uid = reg.json()["user"]["id"]
    token = reg.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Password stored as bcrypt hash, never plaintext
    with manager.session_scope() as session:
        u = session.get(UserProfile, uid)
        assert u is not None
        assert u.password_hash is not None
        assert u.password_hash.startswith("$2")
        assert "AlicePassword123!" not in u.password_hash

    # Duplicate email (case-insensitive) rejected
    dup = client.post(
        "/auth/register",
        json={"email": "alice@example.edu", "password": "AnotherPassword123!"},
    )
    assert dup.status_code == 409

    # Wrong password rejected
    bad_login = client.post(
        "/auth/login",
        json={"email": "alice@example.edu", "password": "WrongPassword!"},
    )
    assert bad_login.status_code == 401

    # Expired token rejected
    expired_token = jwt.encode(
        {
            "sub": str(uid),
            "role": "student",
            "tv": 1,
            "jti": "expired-jti",
            "iss": JWT_ISSUER,
            "iat": int((datetime.now(UTC) - timedelta(hours=2)).timestamp()),
            "exp": int((datetime.now(UTC) - timedelta(hours=1)).timestamp()),
        },
        cfg.settings.rii_jwt_secret,
        algorithm="HS256",
    )
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {expired_token}"}).status_code == 401

    # Tampered / forged token rejected
    forged = jwt.encode(
        {
            "sub": str(uid),
            "role": "admin",
            "tv": 1,
            "jti": "forged-jti",
            "iss": JWT_ISSUER,
            "iat": int(datetime.now(UTC).timestamp()),
            "exp": int((datetime.now(UTC) + timedelta(hours=1)).timestamp()),
        },
        "wrong-secret-" + ("y" * 32),
        algorithm="HS256",
    )
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401

    # Logout revokes token
    assert client.get("/auth/me", headers=headers).status_code == 200
    assert client.post("/auth/logout", headers=headers).status_code == 200
    assert client.get("/auth/me", headers=headers).status_code == 401

    # Re-login works, then admin deactivation invalidates active token
    login2 = client.post("/auth/login", json={"email": "alice@example.edu", "password": "AlicePassword123!"})
    assert login2.status_code == 200
    h2 = {"Authorization": f"Bearer {login2.json()['access_token']}"}

    _create_admin(manager)
    admin_login = client.post("/auth/login", json={"email": "admin@rii.test", "password": "AdminPass123!"})
    admin_h = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}

    deact = client.patch(f"/admin/users/{uid}/status", headers=admin_h, json={"is_active": False})
    assert deact.status_code == 200
    assert deact.json()["is_active"] is False
    assert client.get("/auth/me", headers=h2).status_code == 403
    assert client.post("/auth/login", json={"email": "alice@example.edu", "password": "AlicePassword123!"}).status_code == 403


def test_ownership_enforcement_prevents_idor_and_protects_admin_routes(tmp_path: Path) -> None:
    _cfg, manager, app = _make_app(tmp_path, "idor.db")
    client = TestClient(app)

    uid_a, headers_a, _ = _register(client, "studenta@example.edu", full_name="Student A")
    uid_b, headers_b, _ = _register(client, "studentb@example.edu", full_name="Student B")
    _create_admin(manager)
    admin_tok = client.post("/auth/login", json={"email": "admin@rii.test", "password": "AdminPass123!"}).json()["access_token"]
    admin_h = {"Authorization": f"Bearer {admin_tok}"}

    # Unauthenticated -> 401
    assert client.post("/users/onboard", json={"full_name": "Anon"}).status_code == 401
    assert client.get(f"/users/{uid_a}/profile").status_code == 401
    assert client.get("/stats").status_code == 401
    assert client.get("/candidates").status_code == 401
    assert client.post("/discover").status_code == 401

    # Student A accessing Student B's resources -> 403 across all endpoints
    assert client.get(f"/users/{uid_b}/profile", headers=headers_a).status_code == 403
    assert client.patch(f"/users/{uid_b}/profile", headers=headers_a, json={"gpa": "4.0"}).status_code == 403
    assert client.get(f"/users/{uid_b}/readiness", headers=headers_a).status_code == 403
    assert client.post(
        f"/users/{uid_b}/documents",
        headers=headers_a,
        json={"filename": "cv.txt", "content_text": "hello"},
    ).status_code == 403
    assert client.get(f"/users/{uid_b}/documents", headers=headers_a).status_code == 403
    assert client.delete(f"/users/{uid_b}/documents/1", headers=headers_a).status_code == 403
    assert client.post(
        f"/users/{uid_b}/external-profiles/connect",
        headers=headers_a,
        json={"platform": "linkedin", "profile_url": "https://linkedin.com/in/b"},
    ).status_code == 403
    assert client.delete(f"/users/{uid_b}/external-profiles/1", headers=headers_a).status_code == 403
    assert client.patch(f"/users/{uid_b}/privacy", headers=headers_a, json={"store_cv_raw_text": False}).status_code == 403
    assert client.get(f"/users/{uid_b}/export", headers=headers_a).status_code == 403
    assert client.delete(f"/users/{uid_b}", headers=headers_a).status_code == 403
    assert client.get(f"/users/{uid_b}/matching-readiness", headers=headers_a).status_code == 403
    assert client.patch(f"/users/{uid_b}/scoring-weights", headers=headers_a, json={"weights": {"funding_suitability": 100}}).status_code == 403
    assert client.post(f"/users/{uid_b}/matches/run", headers=headers_a).status_code == 403
    assert client.get(f"/users/{uid_b}/matches", headers=headers_a).status_code == 403
    assert client.get(f"/users/{uid_b}/matches/1", headers=headers_a).status_code == 403
    assert client.post(f"/users/{uid_b}/supervisor-matches/run", headers=headers_a).status_code == 403
    assert client.get(f"/users/{uid_b}/supervisor-matches", headers=headers_a).status_code == 403

    # Student accessing admin endpoints -> 403
    assert client.get("/stats", headers=headers_b).status_code == 403
    assert client.get("/candidates", headers=headers_b).status_code == 403
    assert client.delete("/candidates/1", headers=headers_b).status_code == 403
    assert client.post("/discover", headers=headers_b).status_code == 403
    assert client.get("/admin/users", headers=headers_b).status_code == 403
    assert client.patch(f"/admin/users/{uid_a}/status", headers=headers_b, json={"is_active": False}).status_code == 403

    # Admin succeeds on admin endpoints
    assert client.get("/stats", headers=admin_h).status_code == 200
    assert client.get("/candidates", headers=admin_h).status_code == 200
    assert len(client.get("/admin/users", headers=admin_h).json()) >= 3


def test_ssrf_protection_blocks_private_ips_dns_and_redirects(tmp_path: Path, monkeypatch) -> None:
    cfg, manager, app = _make_app(tmp_path, "ssrf.db")
    client = TestClient(app)
    uid, headers, _ = _register(client, "ssrf@example.edu", full_name="SSRF Tester")

    # Direct private/loopback/metadata/scheme/port checks via API
    blocked_urls = [
        "http://127.0.0.1:8000/stats",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/internal",
        "http://[::1]/",
        "file:///etc/passwd",
        "https://user:pass@example.com/",
        "https://example.com:6379/",
    ]
    for bad_url in blocked_urls:
        resp = client.post(
            f"/users/{uid}/external-profiles/connect",
            headers=headers,
            json={"platform": "personal_website", "profile_url": bad_url},
        )
        assert resp.status_code == 403, f"Expected 403 for {bad_url}, got {resp.status_code}"

    # DNS resolution returning private IP must be blocked before HTTP request is sent
    requested_urls: list[str] = []

    def fake_getaddrinfo(host, port, *_args, **_kwargs):
        if host == "rebind.example.com":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.20.30.40", port))]
        if host == "public.example.com":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]
        raise socket.gaierror("Name not resolved")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    def handler(request: httpx.Request) -> httpx.Response:
        requested_urls.append(str(request.url))
        if str(request.url) == "https://public.example.com/robots.txt":
            return httpx.Response(404)
        if str(request.url) == "https://public.example.com/me":
            return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
        return httpx.Response(200, text="<html><body>SSRF Tester</body></html>")

    sm = SourceManager(cfg, transport=httpx.MockTransport(handler), enforce_rate_limit=False)
    with manager.session_scope() as session:
        user = session.get(UserProfile, uid)
        assert user is not None

        with pytest.raises(SSRFBlockedError):
            enrich_from_public_profile(
                user,
                platform="personal_website",
                profile_url="https://rebind.example.com/profile",
                source_manager=sm,
            )

        with pytest.raises(SSRFBlockedError):
            enrich_from_public_profile(
                user,
                platform="personal_website",
                profile_url="https://public.example.com/me",
                source_manager=sm,
            )
    sm.close()

    # Confirm the redirect target (169.254.169.254) and rebind host were NEVER fetched
    assert all("169.254.169.254" not in u and "rebind.example.com" not in u for u in requested_urls)


def test_upload_limits_and_docx_zip_bomb_protection(tmp_path: Path) -> None:
    _cfg, _manager, app = _make_app(
        tmp_path,
        "uploads.db",
        max_upload_bytes=2048,
        max_docx_bytes=4096,
    )
    client = TestClient(app)
    uid, headers, _ = _register(client, "upload@example.edu")

    # Path traversal & disallowed extension
    assert client.post(
        f"/users/{uid}/documents",
        headers=headers,
        json={"filename": "../../evil.txt", "content_text": "hi"},
    ).status_code == 400
    assert client.post(
        f"/users/{uid}/documents",
        headers=headers,
        json={"filename": "payload.exe", "content_text": "MZ"},
    ).status_code == 400

    # Oversized text & base64 -> 413
    assert client.post(
        f"/users/{uid}/documents",
        headers=headers,
        json={"filename": "big.txt", "content_text": "A" * 3000},
    ).status_code == 413

    big_b64 = base64.b64encode(b"B" * 3000).decode("ascii")
    assert client.post(
        f"/users/{uid}/documents",
        headers=headers,
        json={"filename": "big.pdf", "content_base64": big_b64},
    ).status_code == 413

    # DOCX bomb: compressed < 2048 bytes, uncompressed > 4096 bytes -> 413
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", "<w:document>" + ("A" * 20000) + "</w:document>")
    bomb_bytes = buf.getvalue()
    assert len(bomb_bytes) < 2048

    bomb_resp = client.post(
        f"/users/{uid}/documents",
        headers=headers,
        json={
            "filename": "bomb.docx",
            "content_base64": base64.b64encode(bomb_bytes).decode("ascii"),
        },
    )
    assert bomb_resp.status_code == 413


def test_cors_security_headers_rate_limiting_and_single_process_guard(tmp_path: Path, monkeypatch) -> None:
    _cfg, _manager, app = _make_app(tmp_path, "sec_mw.db", auth_rpm=3)
    client = TestClient(app)

    # Security headers present
    health = client.get("/health", headers={"Origin": "http://localhost:8501"})
    assert health.status_code == 200
    assert health.headers["x-content-type-options"] == "nosniff"
    assert health.headers["x-frame-options"] == "DENY"
    assert health.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert health.headers["access-control-allow-origin"] == "http://localhost:8501"

    # Disallowed origin does not receive ACAO
    bad_cors = client.get("/health", headers={"Origin": "https://evil.example.com"})
    assert "access-control-allow-origin" not in bad_cors.headers

    # Cache-Control: no-store on /auth/
    for i in range(3):
        r = client.post("/auth/login", json={"email": "nobody@example.edu", "password": "wrong"})
        assert r.status_code == 401
        assert r.headers.get("cache-control") == "no-store"

    # 4th auth attempt within 1 minute triggers 429 rate limit
    limited = client.post("/auth/login", json={"email": "nobody@example.edu", "password": "wrong"})
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) >= 1

    # Single-process beta enforcement rejects multi-worker startup
    db_url = f"sqlite:///{(tmp_path / 'multi.db').as_posix()}"
    monkeypatch.setenv("WEB_CONCURRENCY", "2")
    cfg_multi = load_config(settings=AppSettings(RII_DATABASE_URL=db_url, RII_ENV="test"))
    with pytest.raises(RuntimeError, match="single-process"):
        create_app(config=cfg_multi, db_manager=DatabaseManager(db_url))


def test_migration_004_preserves_existing_students_detects_duplicates_and_rolls_back(tmp_path: Path) -> None:
    # 1. Pre-existing database at migration 003 with a null-email student and a valid student
    db_path = tmp_path / "legacy.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    manager = DatabaseManager(db_url)
    manager.create_tables()

    # Rollback 004 so we simulate an existing pre-004 DB, then seed legacy rows
    assert rollback_migration(manager.engine, "004_m42_auth_and_security") == "004_m42_auth_and_security"

    with manager.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO user_profiles (educational_level, full_name, email, research_style, "
                "has_prior_research, worked_with_labs, has_publications, career_target, preferred_currency, "
                "research_experience_level, funding_requirement, profile_completion_pct, is_active, "
                "disciplines_of_interest, research_topics, completed_projects, programming_languages, "
                "engineering_software, simulation_tools, lab_experience, data_analysis_skills, "
                "research_methodologies, other_capabilities, target_opportunity_types, preferred_regions, "
                "preferred_work_arrangements, relevant_coursework, academic_achievements, scholarships_awards, "
                "previous_research_experience, publications, research_projects, publication_links, "
                "standardized_skills, discipline_keys, eligibility_profile, preferred_countries, "
                "source_attribution, privacy_settings, created_at, updated_at) "
                "VALUES ('Undergraduate', 'Legacy Null Email', NULL, 'mixed', 0, 0, 0, 'both', 'USD', "
                "'none', 'any', 0.0, 1, '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', "
                "'[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '{}', '[]', '{}', '{}', "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO user_profiles (educational_level, full_name, email, research_style, "
                "has_prior_research, worked_with_labs, has_publications, career_target, preferred_currency, "
                "research_experience_level, funding_requirement, profile_completion_pct, is_active, "
                "disciplines_of_interest, research_topics, completed_projects, programming_languages, "
                "engineering_software, simulation_tools, lab_experience, data_analysis_skills, "
                "research_methodologies, other_capabilities, target_opportunity_types, preferred_regions, "
                "preferred_work_arrangements, relevant_coursework, academic_achievements, scholarships_awards, "
                "previous_research_experience, publications, research_projects, publication_links, "
                "standardized_skills, discipline_keys, eligibility_profile, preferred_countries, "
                "source_attribution, privacy_settings, created_at, updated_at) "
                "VALUES ('Undergraduate', 'Legacy Student', 'legacy@uni.edu', 'mixed', 0, 0, 0, 'both', 'USD', "
                "'none', 'any', 0.0, 1, '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', "
                "'[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '{}', '[]', '{}', '{}', "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )

    applied = run_migrations(manager.engine)
    assert applied == ["004_m42_auth_and_security"]

    with manager.engine.begin() as conn:
        rows = conn.execute(text("SELECT full_name, email, role FROM user_profiles ORDER BY id")).fetchall()
        assert len(rows) == 2
        assert rows[0] == ("Legacy Null Email", None, "student")
        assert rows[1] == ("Legacy Student", "legacy@uni.edu", "student")

    # Rollback preserves student data and removes 004 schema additions
    assert rollback_migration(manager.engine, "004_m42_auth_and_security") == "004_m42_auth_and_security"
    cols = {c["name"] for c in inspect(manager.engine).get_columns("user_profiles")}
    assert "password_hash" not in cols
    assert not inspect(manager.engine).has_table("revoked_tokens")

    # Insert duplicate case-insensitive email -> migration 004 must refuse without deleting/merging
    with manager.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO user_profiles (educational_level, full_name, email, research_style, "
                "has_prior_research, worked_with_labs, has_publications, career_target, preferred_currency, "
                "research_experience_level, funding_requirement, profile_completion_pct, is_active, "
                "disciplines_of_interest, research_topics, completed_projects, programming_languages, "
                "engineering_software, simulation_tools, lab_experience, data_analysis_skills, "
                "research_methodologies, other_capabilities, target_opportunity_types, preferred_regions, "
                "preferred_work_arrangements, relevant_coursework, academic_achievements, scholarships_awards, "
                "previous_research_experience, publications, research_projects, publication_links, "
                "standardized_skills, discipline_keys, eligibility_profile, preferred_countries, "
                "source_attribution, privacy_settings, created_at, updated_at) "
                "VALUES ('Undergraduate', 'Duplicate Student', 'LEGACY@UNI.EDU', 'mixed', 0, 0, 0, 'both', 'USD', "
                "'none', 'any', 0.0, 1, '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', "
                "'[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '{}', '[]', '{}', '{}', "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )

    with pytest.raises(RuntimeError, match="duplicate"):
        run_migrations(manager.engine)

    # All 3 rows still intact!
    with manager.engine.begin() as conn:
        count = conn.execute(text("SELECT COUNT(*) FROM user_profiles")).scalar()
        assert count == 3
