"""Graph API routes for eDB."""

from __future__ import annotations

from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from edb.api.dependencies import AppState, get_app_state, require_permission
from edb.api.validation import FiniteJSONObject, PageLimit, PageOffset
from edb.auth.models import Permission

router = APIRouter()


class AddNodeRequest(BaseModel):
    label: str
    properties: FiniteJSONObject | None = None
    node_id: str | None = None


class AddEdgeRequest(BaseModel):
    source_id: str
    target_id: str
    relationship: str
    properties: FiniteJSONObject | None = None


class TraverseRequest(BaseModel):
    start_id: str
    relationship: str | None = None
    # Strict: a JSON integer only. Without it true, 3.0 and "3" were converted
    # and passed the range check (eDB#303).
    depth: int = Field(default=1, ge=1, strict=True)


@router.post("/nodes", status_code=status.HTTP_201_CREATED)
def add_node(
    request: AddNodeRequest,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_WRITE))],
) -> dict[str, Any]:
    node = state.database.graph.add_node(request.label, request.properties, request.node_id)
    # Graph writes are audited like the other stores' (eDB#461): after the
    # change, with what identifies it and not its properties.
    state.log_audit(
        event_type="query",
        action="graph_add_node",
        user_id=user.get("sub"),
        details={"node_id": node["id"], "label": node["label"]},
    )
    return cast(dict[str, Any], node)


@router.get("/nodes/{node_id}")
def get_node(
    node_id: str,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_READ))],
) -> dict[str, Any]:
    node = state.database.graph.get_node(node_id)
    if node is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")
    return cast(dict[str, Any], node)


@router.get("/nodes")
def find_nodes(
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_READ))],
    label: str | None = None,
    limit: PageLimit = 100,
    # With limit capped at MAX_PAGE_LIMIT, offset is how a client pages through a
    # larger graph.
    offset: PageOffset = 0,
) -> dict[str, Any]:
    nodes = state.database.graph.find_nodes(label, limit, offset)
    return cast(dict[str, Any], {"nodes": nodes, "count": len(nodes)})


@router.delete("/nodes/{node_id}")
def delete_node(
    node_id: str,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_DELETE))],
) -> dict[str, bool]:
    deleted = state.database.graph.delete_node(node_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")
    state.log_audit(
        event_type="query",
        action="graph_delete_node",
        user_id=user.get("sub"),
        details={"node_id": node_id},
    )
    return {"deleted": True}


@router.post("/edges", status_code=status.HTTP_201_CREATED)
def add_edge(
    request: AddEdgeRequest,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_WRITE))],
) -> dict[str, Any]:
    try:
        edge = state.database.graph.add_edge(
            request.source_id,
            request.target_id,
            request.relationship,
            request.properties,
        )
    except ValueError as exc:
        # add_edge() raises ValueError only for a node that does not exist
        # (eDB#312), so 404 is right; its TypeError cannot happen here, since
        # the request model makes both ids a str.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    state.log_audit(
        event_type="query",
        action="graph_add_edge",
        user_id=user.get("sub"),
        details={
            "edge_id": edge["id"],
            "source_id": edge["source_id"],
            "target_id": edge["target_id"],
            "relationship": edge["relationship"],
        },
    )
    return cast(dict[str, Any], edge)


@router.get("/nodes/{node_id}/edges")
def get_edges(
    node_id: str,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_READ))],
    # Any other value used to fall through to "both" without an error.
    direction: Literal["out", "in", "both"] = "both",
    relationship: str | None = None,
) -> dict[str, Any]:
    edges = state.database.graph.get_edges(node_id, direction, relationship)
    return {"edges": edges, "count": len(edges)}


@router.post("/traverse")
def traverse(
    request: TraverseRequest,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_READ))],
) -> dict[str, Any]:
    nodes = state.database.graph.traverse(request.start_id, request.relationship, request.depth)
    return {"nodes": nodes, "count": len(nodes)}


@router.get("/stats")
def graph_stats(
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.DB_READ))],
) -> dict[str, int]:
    return {
        "node_count": state.database.graph.node_count(),
        "edge_count": state.database.graph.edge_count(),
    }
