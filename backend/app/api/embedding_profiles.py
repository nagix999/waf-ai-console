"""Administrator endpoints for Test evidence comparison profiles."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from ..database import get_db
from ..evidence_embedding_profile_schemas import (
    EmbeddingProfileAction, EmbeddingProfileCreate, EmbeddingProfileListResponse,
    EmbeddingProfileResponse, EmbeddingProfileUpdate,
)
from ..security import Principal, require_scope
from ..services import embedding_profiles as profiles
from ..services.bge_embedding_client import EmbeddingConnectionError


router = APIRouter(prefix="/admin/embedding-profiles", tags=["embedding-profiles"])
DbSession = Annotated[Session, Depends(get_db)]
AdminPrincipal = Annotated[Principal, Depends(require_scope("admin"))]
_NO_STORE = {"Cache-Control": "no-store"}


def _error(db, exc, *, writing_profile=False):
    db.rollback()
    if isinstance(exc, EmbeddingConnectionError):
        status_code = getattr(exc, "status_code", 422)
        return HTTPException(status_code, exc.code, headers=_NO_STORE)
    if isinstance(exc, IntegrityError):
        code = "embedding_profile_name_in_use" if writing_profile else "embedding_profile_changed"
        return HTTPException(409, code, headers=_NO_STORE)
    return HTTPException(503, "embedding_profile_storage_unavailable", headers=_NO_STORE)


def _call(db, response, operation, *args, writing_profile=False, **kwargs):
    response.headers.update(_NO_STORE)
    try:
        return operation(db, *args, **kwargs)
    except (EmbeddingConnectionError, SQLAlchemyError) as exc:
        raise _error(db, exc, writing_profile=writing_profile) from None


@router.get("", response_model=EmbeddingProfileListResponse)
def list_profiles(response: Response, db: DbSession, _principal: AdminPrincipal):
    return _call(db, response, profiles.list_profiles)


@router.post("", response_model=EmbeddingProfileResponse, status_code=201)
def create_profile(payload: EmbeddingProfileCreate, request: Request, response: Response,
                   db: DbSession, principal: AdminPrincipal):
    return _call(db, response, profiles.create_profile, request.app.state.crypto, payload, principal,
                 writing_profile=True)


@router.patch("/{profile_id}", response_model=EmbeddingProfileResponse)
def update_profile(profile_id: str, payload: EmbeddingProfileUpdate, request: Request, response: Response,
                   db: DbSession, principal: AdminPrincipal):
    return _call(db, response, profiles.update_profile, request.app.state.crypto, profile_id, payload, principal,
                 writing_profile=True)


@router.post("/{profile_id}/verify", response_model=EmbeddingProfileResponse)
async def verify_profile(profile_id: str, payload: EmbeddingProfileAction, request: Request,
                         response: Response, db: DbSession, principal: AdminPrincipal):
    response.headers.update(_NO_STORE)
    try:
        return await profiles.verify_profile(db, request.app.state.crypto, profile_id, payload.expected_revision, principal)
    except (EmbeddingConnectionError, SQLAlchemyError) as exc:
        raise _error(db, exc) from None


@router.post("/{profile_id}/activate", response_model=EmbeddingProfileResponse)
def activate_profile(profile_id: str, payload: EmbeddingProfileAction, request: Request,
                     response: Response, db: DbSession, principal: AdminPrincipal):
    return _call(db, response, profiles.set_profile_active, request.app.state.crypto, profile_id,
                 payload.expected_revision, principal, active=True)


@router.post("/{profile_id}/deactivate", response_model=EmbeddingProfileResponse)
def deactivate_profile(profile_id: str, payload: EmbeddingProfileAction, request: Request,
                       response: Response, db: DbSession, principal: AdminPrincipal):
    return _call(db, response, profiles.set_profile_active, request.app.state.crypto, profile_id,
                 payload.expected_revision, principal, active=False)


@router.delete("/{profile_id}", status_code=204)
def delete_profile(profile_id: str, db: DbSession, principal: AdminPrincipal,
                   expected_revision: Annotated[int, Query(ge=1, le=2**63 - 1)]) -> Response:
    response = Response(status_code=204)
    _call(db, response, profiles.delete_profile, profile_id, expected_revision, principal)
    return response
