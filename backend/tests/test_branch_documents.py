import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from database import Base, get_db
from models import AuditLog, User
from org_models import Branch, BranchDocument, Organization, OrganizationMembership
from routers.api.v1 import branch_documents
from security import create_access_token
from services import private_files

PDF = b"%PDF-1.4\n% synthetic branch document\n"


def headers(user):
    return {"Authorization": "Bearer " + create_access_token(
        user_id=user.id, role=user.role, email=None, mobile=None, is_verified=True,
    )}


@pytest.fixture(params=["sqlite", "mariadb"])
def flow(request, monkeypatch, tmp_path):
    if request.param == "sqlite":
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    else:
        raw = os.environ.get("VRITAN_ISOLATED_BRANCH_URL")
        if not raw:
            pytest.skip("Requires the empty isolated MariaDB branch test schema")
        url = make_url(raw)
        if (url.drivername != "mysql+pymysql" or url.host != "127.0.0.1"
                or url.port != 33320 or url.database != "vritan_stage_branch73"):
            pytest.fail("Unexpected MariaDB branch test target")
        engine = create_engine(url, hide_parameters=True)
        with engine.connect() as conn:
            datadir = Path(conn.scalar(text("SELECT @@datadir"))).resolve()
            assert datadir.parent.name.startswith("mariadb-11.4-stage-")
            assert datadir == Path(os.environ["VRITAN_ISOLATED_BRANCH_DATADIR"]).resolve()
            assert conn.scalar(text("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE()")) == 0

    monkeypatch.setattr(private_files, "UPLOAD_ROOT", tmp_path)
    tables = [User.__table__, Organization.__table__, Branch.__table__, OrganizationMembership.__table__,
              BranchDocument.__table__, AuditLog.__table__]
    Base.metadata.create_all(engine, tables=tables)
    session = sessionmaker(bind=engine, expire_on_commit=False)
    app = FastAPI()
    app.include_router(branch_documents.router)

    def test_db():
        with session() as db:
            yield db

    app.dependency_overrides[get_db] = test_db
    try:
        with session() as db, TestClient(app) as client:
            owner, sibling, outsider, unapproved, broad = (
                User(role="branch_admin", verification_status="APPROVED"),
                User(role="branch_admin", verification_status="APPROVED"),
                User(role="branch_admin", verification_status="APPROVED"),
                User(role="branch_admin", verification_status="PENDING"),
                User(role="hospital_admin", verification_status="APPROVED"),
            )
            org = Organization(name="Synthetic Organization", vritan_id="VR-HOSP-SYNTHETIC", verification_status="APPROVED")
            other_org = Organization(name="Separate Organization", verification_status="APPROVED")
            db.add_all([owner, sibling, outsider, unapproved, broad, org, other_org])
            db.flush()
            branch = Branch(organization_id=org.id, name="Primary", status="ACTIVE")
            second = Branch(organization_id=org.id, name="Sibling", status="ACTIVE")
            other = Branch(organization_id=other_org.id, name="Other organization", status="ACTIVE")
            db.add_all([branch, second, other])
            db.flush()
            for actor, scope, organization, role in [
                (owner, branch, org, "branch_admin"), (sibling, second, org, "branch_admin"),
                (outsider, other, other_org, "branch_admin"), (unapproved, branch, org, "branch_admin"),
                (broad, None, org, "admin"),
            ]:
                db.add(OrganizationMembership(
                    organization_id=organization.id, branch_id=scope.id if scope else None,
                    user_id=actor.id, role=role,
                ))
            historical = BranchDocument(
                branch_id=branch.id, document_type="HEALTHCARE_LICENSE", file_path="legacy.pdf",
                original_filename="legacy.pdf", uploaded_by=owner.id,
            )
            db.add(historical)
            db.commit()
            (tmp_path / "legacy.pdf").write_bytes(PDF)
            yield SimpleNamespace(
                db=db, client=client, owner=owner, denied=(sibling, outsider, unapproved, broad),
                base=f"/api/v1/organizations/{org.vritan_id}/branches/{branch.id}/documents",
                wrong_org=f"/api/v1/organizations/{other_org.id}/branches/{branch.id}/documents",
                historical=historical, folder=tmp_path,
            )
    finally:
        Base.metadata.drop_all(engine, tables=tables)
        engine.dispose()


def upload(flow, *, filename="test.pdf", contents=PDF, actor=None):
    return flow.client.post(
        flow.base, headers=headers(actor or flow.owner),
        data={"document_type": "HEALTHCARE_LICENSE", "uploaded_by": "999"},
        files={"file": (filename, contents, "application/pdf")},
    )


def test_branch_document_workflow(flow):
    client, base, auth = flow.client, flow.base, headers(flow.owner)
    unauthorized = client.get(base)
    assert unauthorized.status_code == 401 and unauthorized.headers["cache-control"] == "private, no-store"
    for denied in flow.denied:
        assert client.get(base, headers=headers(denied)).status_code == 403
        assert upload(flow, actor=denied).status_code == 403
    assert client.get(flow.wrong_org, headers=auth).status_code == 403
    assert client.get(base, headers=auth).json() == []
    assert client.get(f"{base}/{flow.historical.id}/download", headers=auth).status_code == 404

    result = upload(flow)
    assert result.status_code == 201, result.text
    assert result.headers["cache-control"] == "private, no-store"
    item = result.json()
    assert item["uploaded_by"] == flow.owner.id
    assert item["verification_status"] == "PENDING"
    assert "file_path" not in item
    url = f"{base}/{item['id']}"
    row = flow.db.get(BranchDocument, item["id"])
    stored = flow.folder / row.file_path
    assert row.created_by == flow.owner.id and stored.read_bytes() == PDF
    assert [entry["id"] for entry in client.get(base, headers=auth).json()] == [row.id]
    for denied in flow.denied:
        denied_headers = headers(denied)
        assert client.get(url + "/download", headers=denied_headers).status_code == 403
        assert client.patch(url, headers=denied_headers, json={"filename": "other.pdf"}).status_code == 403
        assert client.delete(url, headers=denied_headers).status_code == 403

    response = client.get(url + "/download", headers=auth)
    assert response.content == PDF
    assert response.headers["content-disposition"].startswith("attachment;")
    assert response.headers["cache-control"] == "private, no-store"
    row.verification_status = "VERIFIED"
    row.verified_by = flow.owner.id
    flow.db.commit()
    invalid = client.patch(url, headers=auth, json={"filename": "renamed.pdf", "verified_by": None})
    assert invalid.status_code == 422 and invalid.headers["cache-control"] == "private, no-store"
    assert client.patch(url, headers=auth, json={"filename": "renamed.png"}).status_code == 422
    updated = client.patch(url, headers=auth, json={"filename": "renamed.PDF"})
    assert updated.status_code == 200 and updated.json()["verification_status"] == "VERIFIED"
    flow.db.refresh(row)
    assert row.verified_by == flow.owner.id and row.updated_by == flow.owner.id

    assert client.delete(url, headers=auth).status_code == 204
    for method, query in [("GET", url + "/download"), ("DELETE", url)]:
        assert client.request(method, query, headers=auth).status_code == 404
    assert client.get(base, headers=auth).json() == []
    flow.db.rollback()
    flow.db.refresh(row)
    assert row.is_deleted and row.deleted_by == flow.owner.id and row.deleted_at
    assert stored.read_bytes() == (flow.folder / "legacy.pdf").read_bytes() == PDF
    audits = flow.db.query(AuditLog).filter_by(entity_type="branch_document", user_id=flow.owner.id).all()
    assert {entry.event_type for entry in audits} == {
        "BRANCH_DOCUMENT_UPLOAD", "BRANCH_DOCUMENT_DOWNLOAD", "BRANCH_DOCUMENT_UPDATE", "BRANCH_DOCUMENT_DELETE",
    }


def test_signature_size_and_path_rejection(flow, monkeypatch):
    assert upload(flow, contents=b"not pdf").status_code == 415
    assert upload(flow, filename="../escape.pdf").status_code == 422
    assert upload(flow, filename="alternate.exe").status_code == 415
    monkeypatch.setattr(branch_documents, "MAX_DOCUMENT_BYTES", len(PDF) - 1)
    assert upload(flow).status_code == 413
    assert not (flow.folder / branch_documents.STORAGE_DIRECTORY).exists()
