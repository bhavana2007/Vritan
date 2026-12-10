from typing import Optional, Dict, Any
from repositories.audit_repo import AuditRepository
from schemas.audit_schema import AuditLogCreate
from sqlalchemy.orm import Session
import json

class AuditService:
    """
    Orchestrates audit logging across the enterprise.
    Prepares payloads and hooks for future blockchain integration.
    """

    def __init__(self, audit_repo: AuditRepository):
        self.audit_repo = audit_repo

    def log_enterprise_event(
        self,
        event_type: str,
        entity_type: str,
        entity_id: str,
        action: str,
        organization_id: Optional[int] = None,
        user_id: Optional[int] = None,
        metadata: Optional[Dict[str, Any]] = None,
        status: str = "SUCCESS",
        ip_address: Optional[str] = None
    ):
        """
        Logs a critical enterprise event and generates a hash stub for blockchain integration.
        """
        # In a real blockchain integration, this hash would be derived securely 
        # from the metadata and signed. For now, we stub it to satisfy architecture hooks.
        event_hash = None
        if metadata:
            raw_data = json.dumps(metadata, sort_keys=True)
            # pseudo-hash logic for stubbing
            event_hash = f"stub_hash_{len(raw_data)}"
            
        audit_in = AuditLogCreate(
            event_type=event_type,
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            status=status,
            ip_address=ip_address,
            organization_id=organization_id,
            user_id=user_id,
            hash=event_hash
        )
        
        return self.audit_repo.log_event(audit_in)


def log_privacy_event(
    db: Session, *, actor_id: int, actor_role: str, resource: str, resource_id: int,
    action: str, outcome: str = "SUCCESS", consent_id: int | None = None,
    organization_id: int | None = None, commit: bool = True,
    subject_user_id: int | None = None, reason: str | None = None,
    previous: str | None = None, current: str | None = None,
    session_cutoff_us: int | None = None,
):
    """Persist security events using only server-defined labels and database identifiers."""
    metadata = {"action": action, "actor_id": actor_id, "actor_role": actor_role, "consent_id": consent_id}
    if reason is not None:
        metadata.update(reason=reason, previous=previous, current=current)
    if session_cutoff_us is not None:
        metadata["session_cutoff_us"] = session_cutoff_us
    entry = AuditLogCreate(
        event_type=action,
        entity_type=resource,
        entity_id=str(resource_id),
        action=json.dumps(metadata),
        status=outcome,
        user_id=subject_user_id if subject_user_id is not None else (actor_id if actor_role != "admin" else None),
        organization_id=organization_id,
    )
    return AuditRepository(db).log_event(entry, commit=commit)
