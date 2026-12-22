"""Natural language to query translation for ebot.

Uses a rule-based approach by default, with an optional LLM backend.
"""

from __future__ import annotations

import math
import re
import sys
from bisect import bisect_right
from typing import Any

from edb.ebot.llm_translator import LLMTranslator
from edb.ebot.models import TranslationResult

# The only raw SQL eBot ever emits ("list tables"). Internal "_" and "sqlite_"
# tables are hidden, as in RelationalStore.list_tables(); the sanitizer rejects
# any other raw SQL.
LIST_TABLES_SQL = (
    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE '\\_%' ESCAPE '\\'"
    " AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\'"
)

# Quote characters a value may be wrapped in ("get key 'a b'").
_VALUE_QUOTES = "'\""

# Rule patterns.
#
# Each one stops at the last character the rule structurally requires -- the
# "=" of a filter, the space after "key", the "into <table>" separator -- and
# the free-form part is sliced out of the text afterwards by _extract_value().
#
# These used to carry the value inline, as ``['\"]?(.+?)['\"]?\s*$`` (and the
# insert rule as ``(.+?)\s+``). A lazy ``.+?`` also matches whitespace, so it
# overlapped the ``\s*``/``\s+`` beside it: a run of spaces had as many valid
# splits as it had characters, and a query that could not match made the engine
# try all of them. That is quadratic in the length of the run -- CodeQL
# py/polynomial-redos, and ~81s of CPU for a 5,000-space "find" query.
#
# Keeping the open-ended tails out of the regexes removes the ambiguity: every
# quantifier below is separated from its neighbour by a character class it
# cannot overlap (``\s`` against ``\w``, or ``\s`` against a literal), so each
# character of the input can be consumed in exactly one way.
_FIND_HEAD = re.compile(r"find\s+(?:in\s+)?(\w+)\s+where\s+(\w+)\s*=", re.IGNORECASE)
_GET_KEY_HEAD = re.compile(r"get\s+key\s", re.IGNORECASE)
_INSERT_HEAD = re.compile(r"(?:insert|add|create)\s+", re.IGNORECASE)

# The insert separator, `\s+(?:into|to|in)\s+(\w+)`, is spelled out in
# _insert_table() instead of written as one pattern. Each piece below is a
# single quantifier matched at a known offset, so there is never a quantifier
# beside another one to divide a run of characters with, and a lone greedy run
# never backtracks.
_WS_RUN = re.compile(r"\s+")
_WORD_RUN = re.compile(r"\w+")
_NON_SPACE_RUN = re.compile(r"\S+")
_INSERT_KEYWORDS = ("into", "to", "in")

# Words people put between the verb and the name: "show me all users", "list
# the orders", "count all users". Skipped, so the name is the first other word
# (eDB#384). A table or collection with one of these names cannot be named
# this way; the query format (Chapter 8 of the book) still reaches it.
_FILLER_WORDS = frozenset({"me", "the", "all", "every", "my", "from", "of"})
_SELECT_VERB = re.compile(r"(?:show|list|get|display|find)\s+", re.IGNORECASE)
_COUNT_VERB = re.compile(r"(?:count|how\s+many)\s+", re.IGNORECASE)


def _name_after_fillers(text: str, pos: int) -> str | None:
    """Return the first word at or after *pos* that is not a filler word.

    One pass, left to right: each word is matched once and then either skipped
    or returned, so the scan is linear (CodeQL py/polynomial-redos, eDB#332).
    Stops at the first character that is neither a word nor a space, so a name
    is only taken from the words right after the verb.
    """
    while True:
        word = _WORD_RUN.match(text, pos)
        if word is None:
            return None
        if word.group(0).lower() not in _FILLER_WORDS:
            return word.group(0)
        gap = _WS_RUN.match(text, word.end())
        if gap is None:
            return None
        pos = gap.end()


def _insert_table(text: str, pos: int) -> str | None:
    r"""Match ``\s+(?:into|to|in)\s+(\w+)`` at *pos*; return the table name.

    Anchored, like the original was once the lazy data group had committed to
    a split. The keywords are tried longest-first, as the alternation did.

    Only the greedy reading of each ``\s+`` can lead anywhere: every keyword
    starts with a non-space, so a shorter whitespace run could never be
    followed by one. That is why no backtracking is needed here, and why this
    is linear where a single combined pattern was not.
    """
    gap = _WS_RUN.match(text, pos)
    if gap is None:
        return None
    keyword_start = gap.end()
    head = text[keyword_start : keyword_start + 4].lower()
    for keyword in _INSERT_KEYWORDS:
        if not head.startswith(keyword):
            continue
        spacing = _WS_RUN.match(text, keyword_start + len(keyword))
        if spacing is None:
            continue
        table = _WORD_RUN.match(text, spacing.end())
        if table is not None:
            return table.group(0)
    return None


# A value that is not quoted: a run that stops at the first space, comma or
# quote, with a stray quote on either side tolerated. `['\"]?` cannot overlap
# the run beside it (a quote is excluded from the run), so this is matched one
# way only.
_BARE_VALUE = re.compile(r"['\"]?([^,'\"\s]+)['\"]?")


def _quoted_spans(text: str, start: int) -> tuple[list[int], list[int]]:
    """Find the closed quoted values in ``text[start:]``.

    A quote opens a value only when the next identical quote is followed by
    something a value may end at -- a comma, whitespace, or the end of the
    text. That is what separates ``name='Ada in Wonderland' into users``, where
    the quotes wrap a value that happens to contain ``in``, from
    ``name='ada into users``, where the lone quote is just a character in an
    unquoted value and ``into users`` is the separator. Both forms already
    behaved that way for the value itself; now the ``into <table>`` split
    agrees with them.

    Returns the opening and closing offsets as two parallel sorted lists, so
    the insert rule can bisect them.

    Linear: every character is looked at a constant number of times. ``find``
    only ever runs from a quote to the next quote, and between two neighbouring
    quotes at most one of them can open a value, so no span is scanned twice.
    """
    opens: list[int] = []
    closes: list[int] = []
    i = start
    size = len(text)
    while i < size:
        char = text[i]
        if char in "'\"":
            end = text.find(char, i + 1)
            if end != -1 and _ends_value(text, end + 1):
                opens.append(i)
                closes.append(end)
                i = end + 1
                continue
        i += 1
    return opens, closes


def _ends_value(text: str, pos: int) -> bool:
    """Is *pos* a place a value may end -- end of text, a comma or a space?"""
    return pos >= len(text) or text[pos] == "," or text[pos].isspace()


def _inside_quotes(opens: list[int], closes: list[int], pos: int) -> bool:
    """Does *pos* fall within a quoted value, so it cannot end the data?

    The offset just past a closing quote is the end of the value, not inside
    it, so `name='Ada Lovelace' into users` still splits where it should.
    """
    index = bisect_right(opens, pos - 1)
    return index > 0 and pos <= closes[index - 1]


def _skip_spaces(text: str, pos: int) -> int:
    """Return the offset of the first non-space character at or after *pos*."""
    run = _WS_RUN.match(text, pos)
    return run.end() if run is not None else pos


class _CutShortValueError(ValueError):
    """An unquoted insert value stopped at a quote inside it (eDB#341).

    ``name='Ada''s book'`` or ``name=Ada's book`` used to store just ``Ada``
    and drop the rest without a word. There is no escape for a quote inside a
    value wrapped in the same quote; the other quote works
    (``name="Ada's book"``), so the insert is refused with that advice instead
    of storing a shortened value.
    """

    def __init__(self, key: str, quote: str) -> None:
        other = '"' if quote == "'" else "'"
        super().__init__(
            f"The value of '{key}' has a {quote} inside it, which would cut it short, "
            f"so nothing was inserted. Wrap the value in {other} instead, "
            f"for example {key}={other}...{quote}...{other}"
        )


def _quote_before_next_pair(text: str, pos: int, quote: str, last_quote: dict[str, int]) -> bool:
    """Does *quote* appear at or after *pos*, before the next ``=``?

    Only the text up to the next ``=`` is searched, and the walk in
    _parse_simple_data() goes on to read that text anyway, so the search adds
    no more than a constant factor and the parse stays linear. With no ``=``
    left, the last position of the quote, found once, answers it.
    """
    equals = text.find("=", pos)
    if equals == -1:
        return last_quote[quote] >= pos
    return text.find(quote, pos, equals) != -1


def _read_value(text: str, pos: int) -> tuple[str | None, int]:
    """Read one insert value at *pos*; return it and the offset after it.

    A value wrapped in matching quotes is taken whole. A quote that does not
    close a value is an ordinary character of an unquoted value, so
    ``name='Ada, city='Paris'`` reads ``Ada`` and leaves ``city`` to be read
    next, instead of swallowing it into ``name``.
    """
    if pos < len(text) and text[pos] in "'\"":
        end = text.find(text[pos], pos + 1)
        if end != -1 and _ends_value(text, end + 1):
            return text[pos + 1 : end], end + 1
    bare = _BARE_VALUE.match(text, pos)
    if bare is None:
        return None, pos
    return bare.group(1), bare.end()


_DELETE_HEAD = re.compile(
    r"(?:delete|remove)\s+(?:from\s+)?(\w+)\s+where\s+(\w+)\s*=", re.IGNORECASE
)


# Exactly JSON's number grammar: an optional minus, no leading zeros, an
# optional fraction and an optional exponent. Deliberately stricter than
# int()/float(), which also accept forms no JSON document can contain and which
# a filter therefore could never match: "1_000" -> 1000, "01" -> 1, "+25" -> 25,
# " 25" -> 25, and the non-finite words "nan" and "inf". Matching the storage
# format rather than Python's literal syntax is what keeps coercion predictable.
_JSON_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")


def _coerce_numeric(value: str) -> int | float | str:
    """Interpret *value* as a JSON number, or return it unchanged.

    Document filters compare JSON values (numbers as numbers, eDB#340), so a
    stored ``25`` (int) does not match a filter value of ``"25"`` (str). Text
    that is exactly a JSON number is therefore returned as its Python numeric
    type so that the filter matches; anything else is left as the string it
    came in as.
    """
    if not _JSON_NUMBER.fullmatch(value):
        return value
    if "." not in value and "e" not in value and "E" not in value:
        # Python ints are arbitrary precision, so a long digit string survives
        # this exactly; it is the float path below that cannot represent one.
        # CPython still refuses to parse a digit run longer than
        # sys.get_int_max_str_digits() (4300 by default, 0 meaning no limit),
        # and translate() is called straight from the /ebot/query route with no
        # handler, so such a value has to stay text rather than raise.
        limit = sys.get_int_max_str_digits()
        if limit and len(value.lstrip("-")) > limit:
            return value
        return int(value)
    f = float(value)
    # An exponent can overflow to infinity ("1e400"), which is not a JSON number
    # and could not have been stored, so no filter value should become one.
    # NaN cannot arise here: the grammar above has no spelling for it.
    return value if math.isinf(f) else f


def _coerce_literal(value: str) -> bool | int | float | str:
    """Interpret *value* as a JSON boolean or number, or return it unchanged.

    Exactly ``true`` or ``false``, as JSON spells them, is the boolean: a
    document filter matches a stored boolean only with a boolean (eDB#340), and
    the query text has no other way to write one. Anything else goes through
    _coerce_numeric(). A quoted value is never coerced (see the caller), so
    ``where flag="true"`` still matches the string.
    """
    if value == "true":
        return True
    if value == "false":
        return False
    return _coerce_numeric(value)


def _extract_value(raw: str) -> str | None:
    r"""Turn the text following a rule's last fixed character into a value.

    Trims surrounding whitespace, then at most one quote from each end --
    exactly what the old ``['\"]?(.+?)['\"]?\s*$`` tail did, but by slicing
    instead of by backtracking, so it is linear in the length of the input.

    Returns ``None`` where that tail used to fail to match, which leaves the
    caller falling through to the next rule just as it did before.
    """
    # The old tail ended in ``$`` and ``.`` never matches a newline, so a value
    # could not span lines. Only an *interior* newline made the rule fail: the
    # separator in front of the value (``\s+`` after "key", ``\s*`` after "=")
    # absorbed leading whitespace, newlines included, and the trailing ``\s*$``
    # absorbed it at the end. So strip first, then reject a newline in what is
    # left -- checking before stripping rejected "get key \nSession-Token",
    # which used to be a valid KV read.
    value, _ = _extract_value_quoted(raw)
    return value


def _extract_value_quoted(raw: str) -> tuple[str | None, bool]:
    """As :func:`_extract_value`, and report whether a quote was stripped.

    The flag lets a caller tell ``key=25`` from ``key="25"``. Quoting is the
    only way a user can say "this is text", so it has to survive extraction for
    numeric coercion to be able to honour it.
    """
    value = raw.strip()
    if "\n" in value:
        return None, False
    # ``len(value) > 1`` mirrors the old ``.+?``, which always kept at least
    # one character and so never consumed a lone quote as a delimiter.
    quoted = False
    if len(value) > 1 and value[0] in _VALUE_QUOTES:
        value = value[1:]
        quoted = True
    if len(value) > 1 and value[-1] in _VALUE_QUOTES:
        value = value[:-1]
        quoted = True
    return (value or None), quoted


# "and"/"or" and the start of another comparison. No two quantifiers beside each
# other can match the same character, so a search is linear, as for the rules above.
_NEXT_CONDITION = re.compile(r"\s(?:and|or)\s+\w+\s*[=<>!]", re.IGNORECASE)


def _second_condition(text: str, raw: str) -> TranslationResult | None:
    """The refusal of a filter with a second condition, or None if it has one only.

    *raw* is what follows the first "=". The rules read all of it as the value,
    so "age=36 and city=Paris" searched for "36 and city=Paris". A quoted value
    is skipped: whatever it holds is text.
    """
    raw = raw.strip()
    start = _read_value(raw, 0)[1] if raw[:1] in ("'", '"') else 0
    if _NEXT_CONDITION.search(raw, start) is None:
        return None
    return TranslationResult(
        original_text=text,
        error=(
            "Only one condition is supported after 'where'. If the value itself contains "
            "'and' or 'or', wrap it in quotes"
        ),
    )


class NLQueryTranslator:
    """Translates natural language queries into eDB query DSL."""

    def __init__(self, provider: str = "rule_based", **kwargs: Any) -> None:
        """Pick the translator.

        Args:
            provider: ``"rule_based"`` (the patterns below) or ``"openai"``,
                which hands each query to :class:`LLMTranslator` (eDB#382).
            **kwargs: For ``"openai"``, LLMTranslator's arguments:
                ``api_key``, and optionally ``model``, ``base_url``,
                ``timeout`` and ``max_retries``.

        Returns:
            None. The LLM client is created per query, so building the
            translator makes no network call.

        Example::

            NLQueryTranslator().translate("count orders").translated_query
            # {'type': 'document', 'action': 'count', 'collection': 'orders'}

            # Needs the ebot extra and a key; each translate() asks the LLM.
            NLQueryTranslator(provider="openai", api_key="sk-...", model="gpt-4o-mini")
        """
        self._provider = provider
        self._kwargs = kwargs
        self._llm = LLMTranslator(**kwargs) if provider == "openai" else None

    def translate(self, text: str, context: dict[str, Any] | None = None) -> TranslationResult:
        """Translate a natural language query to eDB query DSL."""
        text = text.strip()
        if not text:
            return TranslationResult(original_text=text, error="Empty query")

        if self._provider == "rule_based":
            return self._rule_based_translate(text, context)
        elif self._llm is not None:
            return self._llm.translate(text, context)
        else:
            return TranslationResult(
                original_text=text,
                error=f"Provider '{self._provider}' not available. Use 'rule_based'.",
            )

    def _rule_based_translate(
        self, text: str, context: dict[str, Any] | None = None
    ) -> TranslationResult:
        """Rule-based translation using regex patterns.

        Keywords match case-insensitively, but names, keys and values are
        taken from the original text: collection names, KV keys and stored
        values are case-sensitive, so lowercasing them changed the query.
        """
        text_lower = text.lower().strip()

        # "list tables/collections/keys" → metadata queries (must be checked before generic pattern)
        if "list tables" in text_lower or "show tables" in text_lower:
            return TranslationResult(
                original_text=text,
                translated_query={
                    "type": "sql",
                    "action": "raw",
                    "raw_sql": LIST_TABLES_SQL,
                },
                confidence=0.9,
                explanation="List all tables",
            )

        if "list collections" in text_lower:
            return TranslationResult(
                original_text=text,
                translated_query={
                    "type": "document",
                    "action": "list_collections",
                    "collection": "",
                },
                confidence=0.9,
                explanation="List all document collections",
            )

        if "list keys" in text_lower:
            return TranslationResult(
                original_text=text,
                translated_query={"type": "kv", "action": "list"},
                confidence=0.9,
                explanation="List all keys",
            )

        # "find <collection> where <key>=<value>" → DOCUMENT FIND
        # (checked before the generic SELECT arm below, which would
        # otherwise swallow "find <collection>" and drop the filter)
        # _FIND_HEAD stops at the "="; the value is whatever follows it.
        match = _FIND_HEAD.match(text)
        if match:
            refusal = _second_condition(text, text[match.end() :])
            if refusal is not None:
                return refusal
            value, quoted = _extract_value_quoted(text[match.end() :])
            if value is not None:
                collection = match.group(1)
                key = match.group(2)
                # An explicitly quoted value is text the user asked for by name,
                # so it is never coerced: `where id="25"` has to keep matching a
                # stored "25" string, which is the only way to query one at all.
                filter_value = value if quoted else _coerce_literal(value)
                return TranslationResult(
                    original_text=text,
                    translated_query={
                        "type": "document",
                        "action": "find",
                        "collection": collection,
                        "filter": {key: filter_value},
                    },
                    confidence=0.6,
                    explanation=f"Find in '{collection}' where {key}={value}",
                )

        # "get key <key>" → KV GET
        # (checked before the generic SELECT arm; the "key" keyword is
        # required so plain "get <table>" keeps its SELECT meaning)
        # _GET_KEY_HEAD stops at the one space "key" must be followed by; any
        # further leading whitespace is trimmed by _extract_value().
        match = _GET_KEY_HEAD.match(text)
        if match:
            key = _extract_value(text[match.end() :])
            if key is not None:
                return TranslationResult(
                    original_text=text,
                    translated_query={
                        "type": "kv",
                        "action": "get",
                        "key": key,
                    },
                    confidence=0.5,
                    explanation=f"GET key '{key}'",
                )

        # "show all/list <table>" → SELECT
        verb = _SELECT_VERB.match(text)
        table = _name_after_fillers(text, verb.end()) if verb else None
        if table is not None:
            return TranslationResult(
                original_text=text,
                translated_query={
                    "type": "sql",
                    "action": "select",
                    "table": table,
                },
                confidence=0.7,
                explanation=f"SELECT all from '{table}'",
            )

        # "count <collection/table>" → COUNT
        verb = _COUNT_VERB.match(text)
        target = _name_after_fillers(text, verb.end()) if verb else None
        if target is not None:
            # A SQL table is counted as a table: counting a document
            # collection of that name answered 0 (eDB#384). The caller passes
            # the table names as context["tables"]; without them, a document
            # collection is counted, as before. SQLite table names ignore case,
            # so "Users" is the table "users", named as the table spells it.
            tables = {name.lower(): name for name in (context or {}).get("tables", ())}
            table = tables.get(target.lower())
            if table is not None:
                return TranslationResult(
                    original_text=text,
                    translated_query={"type": "sql", "action": "count", "table": table},
                    confidence=0.6,
                    explanation=f"Count rows in table '{table}'",
                )
            return TranslationResult(
                original_text=text,
                translated_query={
                    "type": "document",
                    "action": "count",
                    "collection": target,
                },
                confidence=0.6,
                explanation=f"Count documents in '{target}'",
            )

        # "insert/add <data> into <table>" → INSERT
        # The old `(.+?)\s+(?:into|to|in)\s+` grew the data one character at a
        # time and retried the whole separator at each step. Because `\s+`
        # follows the data, the data can only ever end where a run of
        # non-space characters ends, so those offsets are the only candidate
        # splits -- and the first one that works is the split the lazy `.+?`
        # settled on. Each is tried with an anchored .match(), so no pattern
        # ever slides along the whitespace and the whole scan stays linear.
        match = _INSERT_HEAD.match(text)
        if match:
            start = match.end()
            # A separator word inside a quoted value is part of the value, not
            # structure: `insert name='Ada in Wonderland' into users` used to
            # split at the `in`, inserting `name='Ada'` into a table called
            # `Wonderland`.
            quote_opens, quote_closes = _quoted_spans(text, start)
            for token in _NON_SPACE_RUN.finditer(text, start):
                if _inside_quotes(quote_opens, quote_closes, token.end()):
                    continue
                data_str = text[start : token.end()]
                # `.+?` never matched a newline, so a newline anywhere in the
                # data made the old rule fail outright.
                if "\n" in data_str:
                    break
                table = _insert_table(text, token.end())
                if table is None:
                    continue
                # The regex committed to this first split, so an unparseable
                # data string falls through to the next rule, as it did before.
                try:
                    data = self._parse_simple_data(data_str)
                except _CutShortValueError as e:
                    return TranslationResult(original_text=text, error=str(e))
                if data:
                    return TranslationResult(
                        original_text=text,
                        translated_query={
                            "type": "sql",
                            "action": "insert",
                            "table": table,
                            "data": data,
                        },
                        confidence=0.5,
                        explanation=f"INSERT into '{table}'",
                    )
                break

        # "delete from <table> where <key>=<value>" → DELETE
        # Same head-plus-slice shape as the find arm.
        match = _DELETE_HEAD.match(text)
        if match:
            refusal = _second_condition(text, text[match.end() :])
            if refusal is not None:
                return refusal
            value = _extract_value(text[match.end() :])
            if value is not None:
                table = match.group(1)
                key = match.group(2)
                return TranslationResult(
                    original_text=text,
                    translated_query={
                        "type": "sql",
                        "action": "delete",
                        "table": table,
                        "where": {key: value},
                    },
                    confidence=0.6,
                    explanation=f"DELETE from '{table}' where {key}={value}",
                )

        # "list tables/collections/keys" → metadata queries
        # (already handled at the top of the method; this is unreachable)

        return TranslationResult(
            original_text=text,
            error=(
                "Could not understand the query. Try:"
                " 'show all users', 'count orders', 'list tables'"
            ),
        )

    def _parse_simple_data(self, data_str: str) -> dict[str, str] | None:
        r"""Parse simple key=value pairs from a string.

        A value wrapped in matching quotes is taken whole, so
        ``name='Ada Lovelace'`` keeps its space and ``note="a, b"`` its comma.
        An unquoted value ends at the first space, comma or quote. If a quote
        ends it with more of the value straight after (``name='Ada''s book'``,
        ``name=Ada's``), _CutShortValueError is raised instead of keeping the
        part before the quote and dropping the rest (eDB#341).

        Walked by hand rather than with one ``finditer`` pattern. ``(\w+)\s*=``
        has to re-try a whole run of word characters once per starting offset
        when the ``=`` is not there, which is quadratic -- CodeQL
        py/polynomial-redos, and 1.7s of CPU for a 16,000-character insert.
        Here a run of word characters is matched once and, if no ``=`` follows,
        skipped whole, so each character is consumed exactly once.
        """
        data: dict[str, str] = {}
        pos = 0
        size = len(data_str)
        # Where each quote last appears, found once, for a value with no "="
        # after it (see below).
        last_quote = {"'": data_str.rfind("'"), '"': data_str.rfind('"')}
        while pos < size:
            key = _WORD_RUN.match(data_str, pos)
            if key is None:
                pos += 1
                continue
            after_key = _skip_spaces(data_str, key.end())
            if after_key >= size or data_str[after_key] != "=":
                # Not a pair: step over the whole word, never back into it.
                pos = key.end()
                continue
            value_start = _skip_spaces(data_str, after_key + 1)
            value, after_value = _read_value(data_str, value_start)
            if value is None:
                pos = key.end()
                continue
            # A quoted value always ends where a value may end; an unquoted
            # one that does not was stopped by a quote mid-value. The run stops
            # only at a space, comma or quote, and takes one quote after it, so
            # the character before after_value is that quote.
            if not _ends_value(data_str, after_value):
                raise _CutShortValueError(key.group(0), data_str[after_value - 1])
            # A value that opens a quote it does not close, stops at a space,
            # and has that quote again before the next pair was meant to run
            # on to it: title="The ""Best"" one" stored just "The". A quote
            # after the next "=" belongs to a later pair, so a='x b='y' still
            # reads two pairs, and stopping at a comma or the end is left
            # alone: name='Ada, city='Paris' reads two pairs too.
            opened = data_str[value_start] if value_start < size else ""
            if (
                opened in ("'", '"')
                and data_str[after_value - 1] != opened
                and after_value < size
                and data_str[after_value].isspace()
                and _quote_before_next_pair(data_str, after_value, opened, last_quote)
            ):
                raise _CutShortValueError(key.group(0), opened)
            data[key.group(0)] = value
            pos = after_value
        return data or None
