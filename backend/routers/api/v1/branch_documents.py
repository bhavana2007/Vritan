import re
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from database import get_db
from models import User
from org_models import Branch, BranchDocument
from security import get_current_user
from services import private_files
from services.audit_service import log_privacy_event
from services.identity import authorized_branch_memberships

STORAGE_DIRECTORY = "branch-document-v1"
STORAGE_PREFIX = f"{STORAGE_DIRECTORY}/"
STORAGE_KEY = re.compile(rf"{STORAGE_PREFIX}[0-9a-f]{{32}}\.(?:pdf|png|jpe?g|webp)")
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024


class PrivateDocumentRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                response = await handle(request)
            except StarletteHTTPException as error:
                error.headers = {**(error.headers or {}), **private_files.PRIVATE_HEADERS}
                raise
            except RequestValidationError:
                response = JSONResponse(status_code=422, content={"detail": "Invalid branch document request"})
            response.headers.update(private_files.PRIVATE_HEADERS)
            return response

        return route


router = APIRouter(
    prefix="/api/v1/organizations/{org_id}/branches/{branch_id}/documents",
    tags=["Branch Documents"], route_class=PrivateDocumentRoute,
)


class DocumentType(str, Enum):
    BRANCH_REGISTRATION = "BRANCH_REGISTRATION"
    ADDRESS_PROOF = "ADDRESS_PROOF"
    FIRE_SAFETY_CERTIFICATE = "FIRE_SAFETY_CERTIFICATE"
    HEALTHCARE_LICENSE = "HEALTHCARE_LICENSE"
    OTHER_SUPPORTING_DOCUMENT = "OTHER_SUPPORTING_DOCUMENT"


class DocumentMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=255)


class DocumentSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    document_type: DocumentType
    original_filename: str
    uploaded_by: int
    uploaded_at: datetime
    verification_status: str


def authorized_branch(
    org_id: str, branch_id: int, actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Branch:
    for membership in authorized_branch_memberships(db, actor):
        if membership.branch_id == branch_id and org_id in (str(membership.organization_id), membership.organization.vritan_id):
            return membership.branch
    raise HTTPException(status_code=403, detail="Branch document access denied")


def documents_in_branch(db: Session, branch: Branch):
    return db.query(BranchDocument).filter(
        BranchDocument.branch_id == branch.id,
        BranchDocument.is_deleted.is_(False),
        BranchDocument.created_by == BranchDocument.uploaded_by,
        BranchDocument.file_path.startswith(STORAGE_PREFIX, autoescape=True),
    )


def find_document(db: Session, branch: Branch, document_id: int, *, lock: bool = False) -> BranchDocument:
    query = documents_in_branch(db, branch).filter(BranchDocument.id == document_id)
    if lock:
        query = query.with_for_update()
    document = query.first()
    if document is None or STORAGE_KEY.fullmatch(document.file_path) is None:
        raise HTTPException(status_code=404, detail="Branch document is not available")
    return document


def document_filename(filename: str) -> tuple[str, str]:
    extension = Path(filename).suffix.lower()
    if (
        not filename or len(filename) > 255 or filename != filename.strip()
        or any(ord(char) < 32 or ord(char) == 127 or char in '/\\:<>"|?*' for char in filename)
    ):
        raise HTTPException(status_code=422, detail="Invalid document filename")
    if extension not in private_files.DOCUMENT_TYPES:
        raise HTTPException(status_code=415, detail="Unsupported document type")
    return filename, extension


def save_event(db: Session, actor: User, branch: Branch, document: BranchDocument, action: str):
    log_privacy_event(
        db, actor_id=actor.id, actor_role=actor.role, resource="branch_document",
        resource_id=document.id, action=action, organization_id=branch.organization_id, commit=False,
    )
    db.commit()


@router.get("", response_model=list[DocumentSummary])
def list_documents(
    branch: Branch = Depends(authorized_branch), db: Session = Depends(get_db),
    after_id: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=100),
):
    documents = documents_in_branch(db, branch).filter(BranchDocument.id > after_id).order_by(
        BranchDocument.id,
    ).limit(limit).all()
    return [document for document in documents if STORAGE_KEY.fullmatch(document.file_path)]


@router.post("", response_model=DocumentSummary, status_code=201)
def upload_document(
    document_type: DocumentType = Form(...), file: UploadFile = File(...),
    branch: Branch = Depends(authorized_branch), actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    filename, extension = document_filename(file.filename or "")
    if file.size is not None and file.size > MAX_DOCUMENT_BYTES:
        raise HTTPException(status_code=413, detail="Branch document exceeds the upload limit")
    private_files.validate_document_signature(file.file, extension)
    reference = private_files.store_upload(file.file, extension, STORAGE_DIRECTORY, limit=MAX_DOCUMENT_BYTES)
    try:
        document = BranchDocument(
            branch_id=branch.id, document_type=document_type.value, file_path=reference.removeprefix("/uploads/"),
            original_filename=filename, uploaded_by=actor.id, created_by=actor.id, verification_status="PENDING",
        )
        db.add(document)
        db.flush()
        result = DocumentSummary.model_validate(document)
    except Exception:
        db.rollback()
        private_files.discard_upload(reference, STORAGE_DIRECTORY)
        raise
    save_event(db, actor, branch, document, "BRANCH_DOCUMENT_UPLOAD")
    return result


@router.get("/{document_id}/download")
def download_document(
    document_id: int, branch: Branch = Depends(authorized_branch),
    actor: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    document = find_document(db, branch, document_id, lock=True)
    path = private_files.resolve_upload(document.file_path, STORAGE_DIRECTORY)
    response = private_files.private_file(path, document.original_filename, attachment=True)
    save_event(db, actor, branch, document, "BRANCH_DOCUMENT_DOWNLOAD")
    return response


@router.patch("/{document_id}", response_model=DocumentSummary)
def update_document(
    document_id: int, metadata: DocumentMetadata,
    branch: Branch = Depends(authorized_branch), actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    document = find_document(db, branch, document_id, lock=True)
    filename, extension = document_filename(metadata.filename)
    if extension != Path(document.file_path).suffix:
        raise HTTPException(status_code=422, detail="The document extension cannot change")
    document.original_filename = filename
    document.updated_by = actor.id
    result = DocumentSummary.model_validate(document)
    save_event(db, actor, branch, document, "BRANCH_DOCUMENT_UPDATE")
    return result


@router.delete("/{document_id}", status_code=204)
def delete_document(
    document_id: int, branch: Branch = Depends(authorized_branch),
    actor: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    document = find_document(db, branch, document_id, lock=True)
    document.is_deleted = True
    document.deleted_by = actor.id
    document.updated_by = actor.id
    document.deleted_at = datetime.now(timezone.utc).replace(tzinfo=None)
    save_event(db, actor, branch, document, "BRANCH_DOCUMENT_DELETE")
    return Response(status_code=204)
