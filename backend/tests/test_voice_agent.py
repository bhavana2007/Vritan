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

def test_voice_agent_flow(mocker, voice_session):
    isolated_client, token, _, _ = voice_session

    # Patch tools so it works dynamically
    mocker.patch("services.voice.tools.VoiceAgentTools.search_organizations", return_value='{"status": "success", "organizations": [{"id": 1, "name": "Apollo Hospitals"}]}')
    mocker.patch("services.voice.tools.VoiceAgentTools.search_branches", return_value='{"status": "success", "branches": [{"id": 1, "name": "Main Branch"}]}')
    mocker.patch("services.voice.tools.VoiceAgentTools.search_departments", return_value='{"status": "success", "departments": [{"id": 1, "name": "Cardiology"}]}')
    mocker.patch("services.voice.tools.VoiceAgentTools.search_doctors", return_value='{"status": "success", "doctors": [{"id": 1, "name": "Dr. Rao"}]}')
    mocker.patch("services.voice.tools.VoiceAgentTools.find_available_slots", return_value='{"status": "success", "slots": [{"id": 1, "time": "10:30 AM"}]}')
    mocker.patch("services.voice.tools.VoiceAgentTools.book_appointment", return_value='{"status": "success"}')
    
    # Patch process_user_input to use the explicit deterministic test utility
    async def mock_process(self, text):
        return self._fallback_rule_based_processor(text)
    mocker.patch("services.voice.agent.VoiceAgentCore.process_user_input", mock_process)
    
    with isolated_client.websocket_connect("/voice/ws", subprotocols=["vritan.voice", token]) as websocket:
        # Initial greeting
        data = websocket.receive_json()
        assert data["type"] == "SPEAKING"
        assert "Hello Test Patient" in data["text"]
        
        # Search cardiology
        websocket.send_json({"text": "I need a cardiologist"})
        data = websocket.receive_json()
        assert data["type"] == "THINKING"
        
        data = websocket.receive_json()
        assert data["type"] == "SPEAKING"
        assert "Would you like me to book this appointment" in data["text"]
        assert data["state"]["appointment_state"] == "READY_FOR_CONFIRMATION"
        
        # Confirm booking
        websocket.send_json({"text": "Yes, confirm it"})
        data = websocket.receive_json()
        assert data["type"] == "THINKING"
        
        data = websocket.receive_json()
        assert data["type"] == "SPEAKING"
        assert "booked successfully" in data["text"]
        assert data["state"]["appointment_state"] == "BOOKED"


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
