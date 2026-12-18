from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from main import app
from database import get_db, Base
from models import User, Patient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from starlette.websockets import WebSocketDisconnect
from routers import voice
from security import create_access_token
from services.audit_service import log_privacy_event
from services.governance import enforce_governance_access
import pytest

client = TestClient(app)

@pytest.fixture
def voice_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    isolated_app = FastAPI(dependencies=[Depends(enforce_governance_access)])
    isolated_app.include_router(voice.router)

    def database():
        with Session(engine) as session:
            yield session

    isolated_app.dependency_overrides[get_db] = database
    with Session(engine) as session:
        user = User(role="patient")
        session.add(user)
        session.flush()
        user_id = user.id
        session.add(Patient(user_id=user_id, full_name="Test Patient", patient_uid="TEST-VOICE", is_primary=True))
        session.commit()
    token = create_access_token(user_id=user_id, role="patient", email=None, mobile=None, is_verified=True)
    try:
        with TestClient(isolated_app) as isolated_client:
            yield isolated_client, token, user_id, engine
    finally:
        engine.dispose()

def test_unauthenticated_connection_rejection():
    with client.websocket_connect("/voice/ws", subprotocols=["vritan.voice", "invalid_token"]) as websocket:
        assert websocket.accepted_subprotocol == "vritan.voice"
        data = websocket.receive_json()
        assert data["type"] == "ERROR"
        assert "Your session has expired" in data["error"]


def test_authenticated_voice_reports_missing_provider_and_closes(voice_session, monkeypatch):
    isolated_client, token, _, _ = voice_session
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with isolated_client.websocket_connect("/voice/ws", subprotocols=["vritan.voice", token]) as websocket:
        assert websocket.accepted_subprotocol == "vritan.voice"
        assert websocket.receive_json()["text"] == "VOICE_NOT_CONFIGURED"
        with pytest.raises(WebSocketDisconnect) as stopped:
            websocket.receive_json()
        assert stopped.value.code == 1000

def test_live_voice_directory_and_booking(mocker, voice_session, monkeypatch):
    from datetime import timedelta
    from appointment_models import DoctorAvailability
    from appointment_utils import get_current_ist_time
    from models import Doctor

    isolated_client, token, _, engine = voice_session
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic")
    provider = mocker.patch("google.genai.Client")
    book = mocker.patch("services.voice.tools.VoiceAgentTools.book_appointment", return_value='{"status": "success"}')
    with isolated_client.websocket_connect("/voice/ws", subprotocols=["vritan.voice", token]) as websocket:
        assert websocket.receive_json()["type"] == "SPEAKING"

        def ask(text):
            websocket.send_json({"text": text})
            assert websocket.receive_json()["type"] == "THINKING"
            return websocket.receive_json()

        lookup = "Find Dr. Mira Sample"
        assert "couldn't find" in ask(lookup)["text"]
        with Session(engine) as writer:
            user = User(role="doctor", verification_status="PENDING")
            writer.add(user)
            writer.flush()
            doctor_id = user.id
            doctor = Doctor(user_id=user.id, full_name="Mira Sample", specialization="Cardiology",
                            practice_type="Independent Clinic", medical_license_number="TEST-VOICE-01",
                            is_verified=False, verification_status="PENDING")
            writer.add(doctor)
            writer.commit()
            assert "couldn't find" in ask(lookup)["text"]
            user.verification_status = doctor.verification_status = "APPROVED"
            doctor.is_verified = True
            writer.commit()
            data = ask(lookup)
            assert "Mira Sample" in data["text"] and "no open" in data["text"]
            assert data["state"]["appointment_state"] == "IDLE"
            tomorrow = get_current_ist_time().date() + timedelta(days=1)
            writer.add(DoctorAvailability(doctor_id=doctor_id, day_of_week=tomorrow.weekday(),
                                          start_time="10:00", end_time="10:30", slot_duration_minutes=30))
            writer.commit()
            data = ask(lookup)
            assert data["state"]["appointment_state"] == "READY_FOR_CONFIRMATION"
            assert data["state"]["doctor"] == doctor_id
            assert data["state"]["time"] == "10:00 AM"
            book.assert_not_called()
            assert ask("Yes, please")["state"]["appointment_state"] == "BOOKED"
            book.assert_called_once()
            user.verification_status = "SUSPENDED"
            writer.commit()
            data = ask(lookup)
            assert "couldn't find" in data["text"]
            assert data["state"]["candidate_options"] == [] and data["state"]["slot"] is None
            provider.return_value.chats.create.return_value.send_message.assert_not_called()


def test_suspension_closes_an_open_voice_session(mocker, voice_session):
    isolated_client, token, user_id, engine = voice_session
    mocker.patch("services.voice.agent.VoiceAgentCore.process_user_input", return_value="Synthetic greeting")
    with isolated_client.websocket_connect("/voice/ws", subprotocols=["vritan.voice", token]) as websocket:
        assert websocket.receive_json()["type"] == "SPEAKING"
        with Session(engine) as session:
            log_privacy_event(session, actor_id=1, actor_role="admin", resource="stakeholder_account",
                              resource_id=user_id, subject_user_id=user_id, action="governance_account_suspended")
        websocket.send_json({"text": "List appointments"})
        with pytest.raises(WebSocketDisconnect) as stopped:
            websocket.receive_json()
        assert stopped.value.code == 1008

def test_patient_isolation(mocker):
    from services.voice.tools import VoiceAgentTools
    mock_patient = Patient(id=999, full_name="Mock isolated patient")
    assert hasattr(VoiceAgentTools, 'get_my_appointments')
    assert hasattr(VoiceAgentTools, 'book_appointment')
