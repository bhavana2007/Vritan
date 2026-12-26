from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import routing
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from database import SessionLocal, engine
from main import app
from models import Doctor, User
from security import create_access_token


SHARED_ROUTES = [
    ("GET", "/admin/doctors", "admin_list_doctors"),
    ("POST", "/admin/doctors/{doctor_user_id}/approve", "admin_approve_doctor"),
    ("POST", "/admin/doctors/{doctor_user_id}/reject", "admin_reject_doctor"),
    ("GET", "/doctor/me", "doctor_me"),
    ("GET", "/doctor/dashboard-stats", "doctor_dashboard_stats"),
    ("GET", "/patient/me", "patient_me"),
]


@pytest.mark.parametrize(("method", "path", "handler"), SHARED_ROUTES)
def test_shared_http_route_uses_one_authenticated_handler(method, path, handler):
    # Newer FastAPI keeps included routers nested. Use their effective paths,
    # including prefixes, while retaining support for older flat route lists.
    routes = routing.iter_route_contexts(app.routes) if hasattr(routing, "iter_route_contexts") else app.routes
    matches = [
        route
        for route in routes
        if isinstance(getattr(route, "original_route", route), APIRoute)
        and route.path == path
        and method in route.methods
    ]
    assert [(route.endpoint.__module__, route.endpoint.__name__) for route in matches] == [
        ("routers.auth", handler)
    ]
    with TestClient(app) as client:
        request_path = path.replace("{doctor_user_id}", "101")
        response = client.request(method, request_path, json={} if method == "POST" else None)
    assert response.status_code == 401


def test_doctor_workspace_requires_approved_profile_and_preserves_dashboard_contract():
    assert engine.url.get_backend_name() == "sqlite"
    assert Path(engine.url.database).parent.name.startswith("vritan-tests-")
    email = f"route-{uuid4().hex}@example.test"
    with SessionLocal() as db:
        user = User(role="doctor", email=email, verification_status="APPROVED")
        db.add(user)
        db.flush()
        doctor = Doctor(
            user_id=user.id,
            email=email,
            full_name="Synthetic route verification",
            is_verified=False,
            verification_status="PENDING_ADMIN_APPROVAL",
        )
        db.add(doctor)
        db.commit()
        user_id = user.id

    token = create_access_token(
        user_id=user_id,
        role="doctor",
        email=email,
        mobile=None,
        is_verified=True,
    )
    headers = {"Authorization": f"Bearer {token}"}

    with TestClient(app) as client:
        for route in ("/doctor/me", "/doctor/dashboard-stats"):
            assert client.get(route, headers=headers).status_code == 403

        with SessionLocal() as db:
            doctor = db.get(Doctor, user_id)
            doctor.is_verified = True
            doctor.verification_status = "APPROVED"
            db.commit()

        assert client.get("/doctor/me", headers=headers).status_code == 200
        dashboard = client.get("/doctor/dashboard-stats", headers=headers)
        assert dashboard.status_code == 200
        assert set(dashboard.json()) == {
            "today_appointments",
            "waiting_queue",
            "pending_access_requests",
            "active_consultations",
            "total_patients",
            "prescriptions_today",
        }
        assert client.get("/patient/me", headers=headers).status_code == 403
        assert client.get("/admin/doctors", headers=headers).status_code == 403
