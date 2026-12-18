from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy.orm import Session
from pydantic import BaseModel, ConfigDict, StrictBool
from typing import List, Optional
from datetime import datetime

from database import get_db
from models import User
from security import get_current_user
from utils.responses import success_response, error_response
from notification_models import Notification, NotificationPreference

router = APIRouter(prefix="/api/v1", tags=["Notifications"])
preferences_router = APIRouter(prefix="/api/v1", tags=["Notification preferences"])

@router.get("/notifications")
def get_notifications(
    category: Optional[str] = None,
    limit: int = 50,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Get all notifications for the current user.
    """
    query = db.query(Notification).filter(Notification.recipient_user_id == current_user.id)
    if category and category != "All":
        query = query.filter(Notification.category == category)
        
    notifications = query.order_by(Notification.created_at.desc()).limit(limit).all()
    return success_response({"items": notifications}, "Notifications retrieved.")

@router.get("/notifications/unread")
def get_unread_notifications(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Get unread count and latest unread items for the bell dropdown.
    """
    unread = db.query(Notification).filter(
        Notification.recipient_user_id == current_user.id,
        Notification.read_at.is_(None)
    ).order_by(Notification.created_at.desc()).all()
    
    return success_response({
        "count": len(unread),
        "latest": unread[:5]
    }, "Unread retrieved.")

@router.put("/notifications/{notification_uid}/read")
def mark_notification_read(
    notification_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Mark a specific notification as read.
    """
    notif = db.query(Notification).filter(
        Notification.notification_uid == notification_uid,
        Notification.recipient_user_id == current_user.id
    ).first()
    
    if not notif:
        return error_response("Notification not found", "NOT_FOUND", 404)
        
    notif.read_at = datetime.utcnow()
    db.commit()
    return success_response(None, "Marked as read.")

@router.put("/notifications/read-all")
def mark_all_read(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Mark all notifications as read.
    """
    db.query(Notification).filter(
        Notification.recipient_user_id == current_user.id,
        Notification.read_at.is_(None)
    ).update({"read_at": datetime.utcnow()})
    db.commit()
    return success_response(None, "All marked as read.")

class PrefUpdate(BaseModel):
    alerts_appointment: bool
    alerts_pharmacy: bool
    alerts_laboratory: bool
    alerts_ai: bool
    alerts_admin: bool
    channel_in_app: bool
    channel_email: bool
    channel_sms: bool

class ChannelUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel_in_app: StrictBool
    channel_email: StrictBool


PREFERENCE_DEFAULTS = {key: key not in {"channel_email", "channel_sms"} for key in PrefUpdate.model_fields}


def _preferences(db, user_id):
    return db.query(NotificationPreference).filter(NotificationPreference.user_id == user_id).first()


def _values(pref):
    return {key: getattr(pref, key) if pref is not None and getattr(pref, key) is not None else default
            for key, default in PREFERENCE_DEFAULTS.items()}


def _save_preferences(db, user_id, changes):
    db.query(User.id).filter(User.id == user_id).with_for_update().one()
    pref = _preferences(db, user_id)
    if not pref:
        pref = NotificationPreference(user_id=user_id)
        db.add(pref)
    for key, value in changes.items():
        setattr(pref, key, value)
    db.commit()
    return success_response(_values(pref), "Preferences updated.")


@preferences_router.get("/notification-preferences")
def get_preferences(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    return success_response(_values(_preferences(db, current_user.id)), "Preferences retrieved.")


@preferences_router.put("/notification-preferences")
def update_preferences(
    req: PrefUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    return _save_preferences(db, current_user.id, req.model_dump())


@preferences_router.patch("/notification-preferences")
def update_preference_channels(
    req: ChannelUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return _save_preferences(db, current_user.id, req.model_dump())
