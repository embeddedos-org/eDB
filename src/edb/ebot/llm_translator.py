"""LLM-powered natural language query translator for ebot.

Uses OpenAI-compatible API to translate natural language to eDB query DSL.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from edb.ebot.models import TranslationResult

logger = logging.getLogger("edb.ebot.llm")

SYSTEM_PROMPT = """You are ebot, a query translator for eDB — a multi-model database.
Translate the user's natural language query into a JSON query object.

Available query types:
1. SQL: {"type": "sql", "action": "select|count|insert|update|delete",
   "table": "...", "columns": [...], "where": {...}, "data": {...},
   "order_by": "column ASC|DESC", "limit": 100, "offset": 0}
2. Document: {"type": "document",
   "action": "find|find_by_id|count|insert|update|delete|list_collections",
   "collection": "...", "doc_id": "...", "filter": {...}, "data": {...},
   "limit": 100, "offset": 0}
3. Key-Value: {"type": "kv", "action": "get|exists|set|delete|list|count",
   "key": "...", "value": ..., "ttl": seconds, "prefix": "...", "limit": 100, "offset": 0}

"where" and "filter" match by equality only. Leave out any field that is not needed.
"Context", if given, lists the SQL tables: use type "sql" for those names, and
"document" for other names. "How many" is the action "count".

Return ONLY valid JSON. No explanation or markdown."""


class LLMTranslator:
    """Translates natural language queries using an OpenAI-compatible LLM."""

    def __init__(
        self,
        api_key: str,
        model: str = "gpt-3.5-turbo",
        base_url: str | None = None,
        timeout: float = 30.0,
        max_retries: int = 1,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._base_url = base_url
        # Each translation holds an API worker until the LLM answers; the
        # client's own default waits up to 10 minutes, with 2 retries.
        self._timeout = timeout
        self._max_retries = max_retries

    def translate(self, text: str, context: dict[str, Any] | None = None) -> TranslationResult:
        try:
            import openai
        except ImportError:
            return TranslationResult(
                original_text=text,
                error="OpenAI package not installed. Install with: pip install edb[ebot]",
            )

        try:
            client_kwargs: dict[str, Any] = {
                "api_key": self._api_key,
                "timeout": self._timeout,
                "max_retries": self._max_retries,
            }
            if self._base_url:
                client_kwargs["base_url"] = self._base_url

            client = openai.OpenAI(**client_kwargs)

            user_msg = text
            if context:
                user_msg += f"\n\nContext: {json.dumps(context)}"

            response = client.chat.completions.create(
                model=self._model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_msg},
                ],
                temperature=0.1,
                max_tokens=500,
            )

            content = response.choices[0].message.content or ""
            content = content.strip()
            if content.startswith("```"):
                content = content.split("\n", 1)[-1].rsplit("```", 1)[0].strip()

            query = json.loads(content)
            if not isinstance(query, dict):
                logger.warning("LLM returned JSON that is not an object: %r", content[:200])
                return TranslationResult(
                    original_text=text,
                    error=f"LLM did not return a JSON object (got {type(query).__name__})",
                )
            return TranslationResult(
                original_text=text,
                translated_query=query,
                confidence=0.8,
                explanation=f"LLM-generated query ({self._model})",
            )

        except json.JSONDecodeError as e:
            logger.warning("LLM returned invalid JSON: %s", e)
            return TranslationResult(original_text=text, error=f"LLM returned invalid JSON: {e}")
        except Exception as e:
            logger.error("LLM translation failed: %s", e)
            return TranslationResult(original_text=text, error=f"LLM error: {e}")
