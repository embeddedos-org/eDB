"""ebot API routes for natural language querying."""

from __future__ import annotations

import logging
import sqlite3
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from edb.api.dependencies import (
    AppState,
    get_app_state,
    require_permission,
)
from edb.auth.models import Permission
from edb.core.json_limits import check_json_value
from edb.ebot.sanitizer import PromptSanitizer
from edb.ebot.translator import NLQueryTranslator
from edb.query.parser import QueryParseError, QueryParser
from edb.query.planner import QueryPlanner

router = APIRouter()
logger = logging.getLogger("edb.api")


class EbotQueryRequest(BaseModel):
    text: str
    execute: bool = True


# The route returns a dict or a JSONResponse, so FastAPI cannot infer the
# response schema (response_model=None); it is declared here instead.
_EBOT_SCHEMA = {"type": "object", "additionalProperties": True}
_EBOT_BODY = {"application/json": {"schema": _EBOT_SCHEMA}}
# A 422 is either FastAPI's validation error (a bad request body) or the eBot
# body (the parser refused the translated query), so both shapes are declared.
_EBOT_422_BODY = {
    "application/json": {
        "schema": {"anyOf": [{"$ref": "#/components/schemas/HTTPValidationError"}, _EBOT_SCHEMA]}
    }
}


@router.post(
    "/query",
    response_model=None,
    responses={
        200: {
            "description": "Translated; if executed, the query succeeded",
            "content": _EBOT_BODY,
        },
        400: {
            "description": "The store refused the translated query; same body, with "
            "result.success false and result.error. The top-level success is still true: "
            "it says the text was translated, and result.success says whether it ran",
            "content": _EBOT_BODY,
        },
        422: {
            "description": "The request body is invalid (FastAPI's validation error), or the "
            "query parser refused the translated query (the eBot body, with result.success "
            "false; the top-level success says the text was translated)",
            "content": _EBOT_422_BODY,
        },
    },
)
def ebot_query(
    request: EbotQueryRequest,
    state: Annotated[AppState, Depends(get_app_state)],
    user: Annotated[dict[str, Any], Depends(require_permission(Permission.EBOT_QUERY))],
) -> dict[str, Any] | JSONResponse:
    """Execute a natural language query via ebot.

    A translated query that fails is answered with an error status and the
    same body, its ``result`` saying ``success: false`` (eDB#349): 422 if the
    query parser refuses it, 400 if the store does. Anything unexpected is
    not caught, so it is a 500. Each used to be a 200. The top-level
    ``success`` reports the translation and ``result.success`` the execution,
    so an error response can carry ``success: true`` at the top.
    """
    sanitizer = PromptSanitizer()
    sanitized_text, warnings = sanitizer.sanitize_input(request.text)

    if warnings:
        state.audit.log(
            event_type="security",
            action="ebot_injection_attempt",
            user_id=user.get("sub"),
            username=user.get("username"),
            details={"text": request.text[:100], "warnings": warnings},
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"message": "Query rejected", "warnings": warnings},
        )

    config = state.config
    if config.ebot_provider == "openai":
        # The LLM's query is checked by validate_translation() below, like a
        # rule-based one, before anything runs (eDB#382).
        translator = NLQueryTranslator(
            provider="openai",
            api_key=config.ebot_openai_api_key,
            model=config.ebot_openai_model,
        )
    else:
        translator = NLQueryTranslator(provider=config.ebot_provider)
    # The SQL tables, so "how many <name>" counts a table as a table rather
    # than a document collection of that name (eDB#384). Only a hint for
    # translation: if they cannot be read (the database locked past the busy
    # timeout), the request goes on without them, as before this hint.
    try:
        tables = state.database.sql.list_tables()
    except sqlite3.Error as e:
        logger.warning("eBot could not list the SQL tables; counting documents: %s", e)
        tables = []
    context = {"tables": tables}
    translation = translator.translate(sanitized_text, context)

    if translation.error:
        return {
            "success": False,
            "original_text": translation.original_text,
            "error": translation.error,
        }

    user_role = user.get("role", "read_only")
    validated = sanitizer.validate_translation(translation, user_role)
    if validated.error:
        return {
            "success": False,
            "original_text": validated.original_text,
            "error": validated.error,
        }

    response: dict[str, Any] = {
        "success": True,
        "original_text": translation.original_text,
        "translated_query": translation.translated_query,
        "confidence": translation.confidence,
        "explanation": translation.explanation,
    }

    if request.execute and translation.translated_query:
        parser = QueryParser()
        planner = QueryPlanner(state.database)
        try:
            parsed = parser.parse(translation.translated_query)
        except QueryParseError as e:
            response["result"] = {"success": False, "error": str(e)}
            return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, content=response)
        # The planner reports a store's refusal (a missing table, a bad value)
        # as success=False rather than raising; anything it does raise is a
        # bug or an outage, and is left to become a 500.
        try:
            result = planner.execute(parsed)
        except Exception as e:
            # Recorded before the 500, as every executed query is below
            # (eDB#367). With audit.log(), not log_audit(): this records a
            # failure, not a committed change, so a failed write is an error
            # too (still a 500, with this one attached as its context).
            state.audit.log(
                event_type="ebot",
                action="nl_query_failed",
                user_id=user.get("sub"),
                username=user.get("username"),
                details={
                    "text": sanitized_text[:100],
                    "query_type": translation.translated_query.get("type"),
                    "error": type(e).__name__,
                },
            )
            raise
        response["result"] = result.model_dump(mode="json")
        state.log_audit(
            event_type="ebot",
            action="nl_query_executed",
            user_id=user.get("sub"),
            username=user.get("username"),
            details={
                "text": sanitized_text[:100],
                "query_type": translation.translated_query.get("type"),
            },
        )
        # The result can carry stored values (documents, key-value entries), which
        # JSON cannot always carry; refused with the reason rather than a bare
        # 500 from the serializer (eDB#241).
        try:
            check_json_value(result.model_dump(mode="python"))
        except ValueError as e:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"stored value cannot be returned as JSON: {e}",
            ) from e
        if not result.success:
            return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content=response)

    return response
