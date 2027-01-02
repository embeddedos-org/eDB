"""Document store API routes for eDB."""

from __future__ import annotations

from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, status

from edb.api.dependencies import (
    AppState,
    get_app_state,
    require_permission,
)
from edb.api.validation import BodyPageLimit, BodyPageOffset, FiniteJSONObject, RequestBody
from edb.auth.models import Permission
from edb.core.document import Document
from edb.core.json_limits import check_json_value

router = APIRouter()


class DocumentInsertRequest(RequestBody):
    data: FiniteJSONObject
    doc_id: str | None = None


class DocumentUpdateRequest(RequestBody):
    data: FiniteJSONObject
    merge: bool = True


class DocumentFilterRequest(RequestBody):
    filter: dict[str, Any] | None = None
    # Strict, as in SelectRequest (eDB#299).
    limit: BodyPageLimit | None = None
    offset: BodyPageOffset | None = None


@router.get("/collections")
def list_collections(
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_READ))],
) -> dict[str, list[str]]:
    """List all document collections."""
    collections = state.database.docs.list_collections()
    return {"collections": collections}


@router.post("/{collection}", status_code=status.HTTP_201_CREATED)
def insert_document(
    collection: str,
    request: DocumentInsertRequest,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_WRITE))],
) -> dict[str, Any]:
    """Insert a document into a collection."""
    doc = state.database.docs.insert(collection, request.data, request.doc_id)
    state.log_audit(
        event_type="query",
        action="doc_insert",
        user_id=user.get("sub"),
        username=user.get("username"),
        details={"collection": collection, "doc_id": doc.id},
    )
    return cast(dict[str, Any], doc.model_dump(mode="json"))


def _check_returnable(doc: Document) -> None:
    # Refused like a stored KV value that cannot be sent as JSON (eDB#241).
    # Names the document so an operator knows which one to repair or delete.
    try:
        check_json_value(doc.data)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"stored value in document {doc.id!r} cannot be returned as JSON: {e}",
        ) from e


@router.post("/{collection}/find")
def find_documents(
    collection: str,
    request: DocumentFilterRequest,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_READ))],
) -> dict[str, Any]:
    """Find documents matching a filter."""
    try:
        docs = state.database.docs.find(
            collection=collection,
            filter_dict=request.filter,
            limit=request.limit,
            offset=request.offset,
        )
    except RecursionError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="stored value cannot be returned as JSON: nested too deep to read",
        ) from e
    # A stored document JSON cannot carry fails the whole find, as it fails GET (eDB#241).
    # This walks each document once more than serialization needs. That is deliberate:
    # the check runs before any output is built, so a refused value never reaches a
    # partial response. Do not fold it into model_dump without a measured reason.
    for doc in docs:
        _check_returnable(doc)
    return cast(dict[str, Any], {
        "documents": [d.model_dump(mode="json") for d in docs],
        "count": len(docs),
    })


@router.get("/{collection}/{doc_id}")
def get_document(
    collection: str,
    doc_id: str,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_READ))],
) -> dict[str, Any]:
    """Get a document by ID."""
    try:
        doc = state.database.docs.find_by_id(collection, doc_id)
    except RecursionError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="stored value cannot be returned as JSON: nested too deep to read",
        ) from e
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    _check_returnable(doc)
    return cast(dict[str, Any], doc.model_dump(mode="json"))


@router.put("/{collection}/{doc_id}")
def update_document(
    collection: str,
    doc_id: str,
    request: DocumentUpdateRequest,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_WRITE))],
) -> dict[str, Any]:
    """Update a document by ID."""
    doc = state.database.docs.update(collection, doc_id, request.data, request.merge)
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    state.log_audit(
        event_type="query",
        action="doc_update",
        user_id=user.get("sub"),
        username=user.get("username"),
        details={"collection": collection, "doc_id": doc_id},
    )
    # The write is committed by now, so the audit entry above stays; a merge
    # returns stored data too, which is refused like GET does (eDB#241).
    _check_returnable(doc)
    return cast(dict[str, Any], doc.model_dump(mode="json"))


@router.delete("/{collection}/{doc_id}")
def delete_document(
    collection: str,
    doc_id: str,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_DELETE))],
) -> dict[str, bool]:
    """Delete a document by ID."""
    deleted = state.database.docs.delete(collection, doc_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    state.log_audit(
        event_type="query",
        action="doc_delete",
        user_id=user.get("sub"),
        username=user.get("username"),
        details={"collection": collection, "doc_id": doc_id},
    )
    return {"deleted": True}
