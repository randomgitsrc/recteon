"""Text utilities for FTS5 tokenization and safe user query parsing.

Provides jieba-based word segmentation for Chinese/English/mixed text,
punctuation-safe FTS5 query construction, and literal punctuation detection
so ordinary user searches (e.g. `0.5.25`, `C++`, `Forge:`, `release-plan.md`)
never trigger FTS5 syntax errors.
"""

from __future__ import annotations

import logging
import re

import jieba

# Suppress jieba's default DEBUG/INFO stderr banner ("Building prefix dict...")
# so CLI `--json` output and parallel test runners are never polluted on first load.
jieba.setLogLevel(logging.WARNING)

logger = logging.getLogger(__name__)

_jieba_loaded = False

# Split alphanumeric/CJK runs from punctuation for FTS5 indexing & querying.
_WORD_CHUNK_RE = re.compile(r"[0-9A-Za-z\u4e00-\u9fff\u3400-\u4dbf]+")
# Match letter-prefix followed by digits (e.g. v0 -> v, 0) so `0.5.25` matches `v0.5.25`.
_ALPHA_DIGIT_RE = re.compile(r"^([A-Za-z]+)(\d+)$")
# Characters that FTS5's unicode61 tokenizer strips/splits or interprets specially.
_SIGNIFICANT_PUNCT_RE = re.compile(r"[+\-#.:/\\@=$%^&*()\[\]{}<>!?~`'\"]")


def preload_jieba() -> None:
    """Preload jieba dictionary to avoid first-request latency.

    Idempotent: safe to call multiple times.
    """
    global _jieba_loaded
    if _jieba_loaded:
        return
    jieba.initialize()
    _jieba_loaded = True
    logger.info("jieba dictionary preloaded")


def tokenize_for_fts(text: str | None) -> str:
    """Tokenize text for FTS5 index writing.

    Uses jieba cut (precise mode) + punctuation splitting, while also emitting
    split alpha+digit parts (e.g. `v0` -> `v0 0`) so version queries like
    `0.5.25` match `v0.5.25`.
    """
    if not text:
        return ""
    tokens = jieba.cut(text)
    result: list[str] = []
    for token in tokens:
        cleaned = token.replace("-", " ").strip()
        if not cleaned:
            continue
        for chunk in _WORD_CHUNK_RE.findall(cleaned):
            result.append(chunk)
            m = _ALPHA_DIGIT_RE.match(chunk)
            if m:
                result.append(m.group(2))
    return " ".join(result)


def tokenize_query(query: str) -> str:
    """Tokenize search query into space-separated alphanumeric/CJK words.

    Returns space-joined tokens, empty string for None/empty/punctuation-only input.
    """
    if not query or not query.strip():
        return ""
    tokens = jieba.cut(query.strip())
    result: list[str] = []
    for token in tokens:
        cleaned = token.replace("-", " ").strip()
        if not cleaned:
            continue
        for chunk in _WORD_CHUNK_RE.findall(cleaned):
            result.append(chunk)
    return " ".join(result)


def parse_search_terms(query: str) -> list[tuple[str, bool]]:
    """Parse user search input into a list of `(term, is_phrase)` tuples.

    Supports double-quoted phrases (`"release plan"`) and ordinary whitespace-
    separated terms. Unmatched quotes are treated as ordinary characters rather
    than causing syntax errors.
    """
    if not query or not query.strip():
        return []

    raw = query.strip()
    terms: list[tuple[str, bool]] = []
    idx = 0
    n = len(raw)

    while idx < n:
        while idx < n and raw[idx].isspace():
            idx += 1
        if idx >= n:
            break

        if raw[idx] == '"':
            close = raw.find('"', idx + 1)
            if close != -1:
                phrase = raw[idx + 1 : close].strip()
                if phrase:
                    terms.append((phrase, True))
                idx = close + 1
                continue
            # Unmatched quote: treat remainder as regular whitespace-split terms
            rest = raw[idx + 1 :].strip()
            for part in rest.split():
                cleaned = part.strip('"')
                if cleaned:
                    terms.append((cleaned, False))
            break

        end = idx
        while end < n and not raw[end].isspace() and raw[end] != '"':
            end += 1
        part = raw[idx:end].strip()
        if part:
            terms.append((part, False))
        idx = end

    return terms


def term_has_significant_punctuation(term: str) -> bool:
    """Return True if term contains punctuation that FTS5 unicode61 strips or splits."""
    return bool(_SIGNIFICANT_PUNCT_RE.search(term))


def build_fts5_match_expression(term: str, *, is_phrase: bool = False) -> str | None:
    """Build a 100% syntax-safe FTS5 MATCH expression for a single parsed term.

    Every token is double-quoted (`"..."`) so FTS5 operators (`AND`, `OR`, `NOT`,
    `NEAR`, `:`, `+`, `-`, `.`, `*`, `^`, etc.) are never interpreted as syntax.
    Returns None if the term contains no alphanumeric/CJK tokens (e.g. `+++`).
    """
    tokenized = tokenize_query(term)
    if not tokenized:
        return None
    parts = [p for p in tokenized.split() if p]
    if not parts:
        return None

    def _quote(tok: str) -> str:
        return '"' + tok.replace('"', '""') + '"'

    if is_phrase or len(parts) > 1:
        # Adjacent phrase match for multi-segment terms like `0.5.25` or `release-plan.md`
        joined = " ".join(parts)
        return _quote(joined)

    single = parts[0]
    # Allow prefix matching on single ASCII/alphanumeric terms >= 2 chars
    # (e.g. `releas` -> `release`, `For` -> `Forge`) when no punctuation is attached.
    if not term_has_significant_punctuation(term) and single.isascii() and len(single) >= 2:
        return f"{_quote(single)}*"
    return _quote(single)


def escape_like_pattern(value: str) -> str:
    """Escape `%`, `_`, and `\\` for SQLite `LIKE ... ESCAPE '\\'`."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
