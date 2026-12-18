import asyncio
import logging
import json
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Depends, HTTPException
from sqlalchemy.orm import Session
from database import get_db
from services.voice.agent import VoiceAgentCore
from models import Patient
from security import InvalidTokenError, decode_access_token
from services.governance import require_enabled_user
from settings import allowed_origins, hosted

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/voice", tags=["Voice Agent"])

VOICE_PROTOCOL = "vritan.voice"
voice_sessions = asyncio.Semaphore(4)

async def get_patient_from_token(token: str, db: Session) -> Patient:
    from models import User
    
    if not token or token == "undefined" or token == "null":
        logger.warning("AUTH_FAILED: TOKEN_MISSING")
        raise ValueError("Your session has expired. Please log in again.")

    try:
        payload = decode_access_token(token)
    except Exception:
        logger.warning("AUTH_FAILED: TOKEN_EXPIRED_OR_INVALID")
        raise ValueError("Your session has expired. Please log in again.")
        
    if not payload:
        logger.warning("AUTH_FAILED: TOKEN_INVALID")
        raise ValueError("Your session has expired. Please log in again.")
        
    user_id = payload.get("sub")
    if not user_id or payload.get("role") != "patient":
        logger.warning("AUTH_FAILED: TOKEN_INVALID_SUB")
        raise ValueError("Your session has expired. Please log in again.")
        
    user = db.query(User).filter(User.id == int(user_id)).first()
    if not user or user.role != "patient":
        logger.warning("AUTH_FAILED: NOT_A_PATIENT")
        raise ValueError("Access denied. Only patients can use this service.")
    try:
        require_enabled_user(db, user.id, payload)
    except HTTPException:
        raise ValueError("Your session has expired. Please log in again.") from None
        
    # Assume primary patient profile for simplicity
    patient = db.query(Patient).filter(Patient.user_id == user.id, Patient.is_primary == True).first()
    if not patient:
        patient = db.query(Patient).filter(Patient.user_id == user.id).first()
        
    if not patient:
         logger.warning("AUTH_FAILED: PATIENT_NOT_FOUND")
         raise ValueError("Patient profile not found. Please contact support.")
         
    return patient

@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, db: Session = Depends(get_db)):
    if hosted():
        origin = websocket.headers.get("origin")
        if origin not in allowed_origins() or websocket.url.query or voice_sessions.locked():
            await websocket.close(code=1008)
            return
        async with voice_sessions:
            await _voice_session(websocket, db)
        return
    await _voice_session(websocket, db)


async def _voice_session(websocket: WebSocket, db: Session):
    # Browsers send a comma-separated list. Some ASGI servers expose the whole header as one subprotocol.
    protocols = [
        protocol.strip()
        for header in websocket.headers.getlist("sec-websocket-protocol")
        for protocol in header.split(",")
    ]
    auth_header = websocket.headers.get("authorization", "")
    if len(protocols) == 2 and protocols[0] == VOICE_PROTOCOL:
        token = protocols[1]
        protocol = VOICE_PROTOCOL
    elif auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        protocol = None
    else:
        await websocket.close(code=1008)
        return
    
    if not hosted():
        await websocket.accept(subprotocol=protocol)
    try:
        patient = await get_patient_from_token(token, db)
    except ValueError as ve:
        # Expected authentication error
        if not hosted():
            await websocket.send_json({"error": str(ve), "type": "ERROR"})
        await websocket.close(code=1008)
        return
    except Exception as e:
        logger.error("Voice authentication failed (%s)", type(e).__name__)
        if not hosted():
            await websocket.send_json({"error": "An internal error occurred.", "type": "ERROR"})
        await websocket.close(code=1008)
        return

    if hosted():
        await websocket.accept(subprotocol=protocol)
    # The WebSocket outlives a request. Never hold a directory snapshot across turns.
    db.expunge_all()
    db.rollback()
    logger.info("VOICE_SESSION_STARTED")
    
    try:
        agent = VoiceAgentCore(db, patient)
        # Send initial greeting
        initial_greeting = await agent.process_user_input("")
        await websocket.send_json({"text": initial_greeting, "type": "SPEAKING", "state": agent.state})
        if initial_greeting == "VOICE_NOT_CONFIGURED":
            await websocket.close(code=1000)
            return
        
        while True:
            # We expect JSON messages containing the transcribed text from the browser's SpeechRecognition API.
            # In a full PSTN integration, we would receive raw audio bytes here,
            # run them through a backend STT provider, and then process.
            # For this V1, the browser sends the recognized text to keep latency low.
            data = await asyncio.wait_for(websocket.receive_text(), timeout=120 if hosted() else None)
            try:
                claims = decode_access_token(token)
                with Session(bind=db.get_bind()) as access_db:
                    require_enabled_user(access_db, int(claims["sub"]), claims)
            except (HTTPException, InvalidTokenError, KeyError, TypeError, ValueError):
                await websocket.close(code=1008)
                return
            
            try:
                message = json.loads(data)
                user_text = message.get("text", "") if isinstance(message, dict) else ""
            except json.JSONDecodeError:
                continue
                
            if isinstance(user_text, str) and 0 < len(user_text) <= 1000:
                await websocket.send_json({"type": "THINKING"})
                
                try:
                    response_text = await agent.process_user_input(user_text)
                finally:
                    db.rollback()
                
                await websocket.send_json({
                    "text": response_text, 
                    "type": "SPEAKING",
                    "state": agent.state
                })
                
    except WebSocketDisconnect:
        logger.info("VOICE_SESSION_ENDED")
    except TimeoutError:
        await websocket.close(code=1000)
    except Exception as e:
        logger.error("Voice session failed (%s)", type(e).__name__)
        try:
             await websocket.send_json({"error": "An internal error occurred.", "type": "ERROR"})
             await websocket.close(code=1011)
        except:
             pass
