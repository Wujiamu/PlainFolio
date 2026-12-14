"""Deterministic anchor matching for the split-pane review desk (TP-3.12A).

Pure standard library: no database, no file or network access.  The review desk
shows a document next to the evidence it came from; this module decides which
literal spans of the document are worth aligning the two panes on, and which
evidence rows each span points back to.

Rules (change record TP-3.12A):

* only deterministic material is anchored -- amounts, dates, identifiers and
  entity names/aliases supplied by the caller.  No inference, no fuzzy match,
  no normalisation of the phrase: it is searched for exactly as given (after
  stripping surrounding whitespace).
* a phrase shorter than two characters is dropped.  A single character matches
  almost anywhere and would drag both panes to meaningless places.
* nested phrases resolve longest-first, so ``北京某某科技有限公司`` wins over
  ``北京某某`` and ``2026年10月15日`` over ``2026年10月``.
* overlapping matches are dropped, never truncated: a clipped highlight would
  misrepresent the document.  When two matches have the same span the kind
  priority ``identifier > date > number > entity`` decides which one is shown.
* spans are reported in document order (``char_start`` ascending) so the caller
  can render them top to bottom without re-sorting.
* when one span is backed by several evidence rows the anchor keeps *every*
  candidate ref, but the material/page it reports belongs to one candidate:
  the first ref (sorted) that carries its own metadata.  Merging the metadata
  of different candidates is what once showed material A's page 2 next to
  material B's segment ref.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

ANCHOR_KINDS = ("number", "date", "entity", "identifier", "legal_relation")

# ``exact_values`` speaks the evidence vocabulary ("amount"), the review desk
# speaks anchor kinds ("number").  Unknown kinds are ignored on purpose: a
# relation label is not a literal we can pin to a character span.
_EXACT_VALUE_ANCHOR_KINDS = {
    "amount": "number",
    "date": "date",
    "identifier": "identifier",
}

# Lower wins when two matches cover exactly the same span.
_KIND_PRIORITY = {"identifier": 0, "date": 1, "number": 2, "entity": 3}

_MIN_PHRASE_LEN = 2


def _phrase(value: Any) -> str:
    """Stripped string, or ``""`` for anything that is not a string."""
    return value.strip() if isinstance(value, str) else ""


def _as_sequence(value: Any) -> list[Any]:
    """Sequence as a list; a bare string counts as one element, not characters."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, Sequence):
        return list(value)
    return []


def _refs(value: Any) -> list[str]:
    """Non-empty, stripped source references from a single value or a sequence."""
    return [ref for ref in (_phrase(item) for item in _as_sequence(value)) if ref]


def _page_no(value: Any) -> int | None:
    """Page number as given; ``0`` is a real page, ``True`` is not a page."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _occurrences(text: str, phrase: str) -> Iterable[tuple[int, int]]:
    """Every literal occurrence, including overlapping ones."""
    start = text.find(phrase)
    while start >= 0:
        yield start, start + len(phrase)
        start = text.find(phrase, start + 1)


def _collect(
    merged: dict[tuple[int, int, str], dict[str, Any]],
    text: str,
    phrase: str,
    anchor_kind: str,
    refs: list[str],
    material_id: str | None,
    page_no: int | None,
) -> None:
    if not text or len(phrase) < _MIN_PHRASE_LEN:
        return
    for start, end in _occurrences(text, phrase):
        key = (start, end, anchor_kind)
        entry = merged.get(key)
        if entry is None:
            entry = {
                "char_start": start,
                "char_end": end,
                "anchor_kind": anchor_kind,
                "refs": set(),
                "ref_meta": {},
                "material_id": None,
                "page_no": None,
            }
            merged[key] = entry
        entry["refs"].update(refs)
        # 每个候选记住自己的材料与页码。同一 span 常同时出现在多份材料里，
        # 只留一个 material/page 会把甲材料的页码配到乙材料的 ref 上。
        for ref in refs:
            meta = entry["ref_meta"].setdefault(ref, {"material_id": None, "page_no": None})
            if meta["material_id"] is None and material_id:
                meta["material_id"] = material_id
            if meta["page_no"] is None and page_no is not None:
                meta["page_no"] = page_no
        # First non-empty metadata wins: the earliest evidence row is the one
        # the reviewer is most likely to jump to.  Kept as the fallback for
        # rows that carry no ref at all.
        if entry["material_id"] is None and material_id:
            entry["material_id"] = material_id
        if entry["page_no"] is None and page_no is not None:
            entry["page_no"] = page_no


def extract_deterministic_anchors(
    document_text: str,
    exact_values: Sequence[Mapping[str, Any]],
    entity_names: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Return the non-overlapping anchor spans of ``document_text``.

    ``exact_values`` entries carry ``kind`` (``amount`` / ``date`` /
    ``identifier``), ``raw_text`` and optional ``source_ref``, ``material_id``
    and ``page_no``.  ``entity_names`` entries carry an optional ``name`` and
    ``aliases`` (both anchored as ``entity``) plus optional ``source_refs``,
    ``material_id`` and ``page_no``.  Anything that is not a literal phrase of
    at least two characters is ignored.
    """
    text = document_text if isinstance(document_text, str) else ""
    merged: dict[tuple[int, int, str], dict[str, Any]] = {}

    for item in exact_values or ():
        if not isinstance(item, Mapping):
            continue
        anchor_kind = _EXACT_VALUE_ANCHOR_KINDS.get(_phrase(item.get("kind")))
        if anchor_kind is None:
            continue
        _collect(
            merged,
            text,
            _phrase(item.get("raw_text")),
            anchor_kind,
            _refs(item.get("source_ref")),
            _phrase(item.get("material_id")) or None,
            _page_no(item.get("page_no")),
        )

    for item in entity_names or ():
        if not isinstance(item, Mapping):
            continue
        refs = _refs(item.get("source_refs"))
        material_id = _phrase(item.get("material_id")) or None
        page_no = _page_no(item.get("page_no"))
        phrases = [_phrase(item.get("name"))]
        phrases.extend(_phrase(alias) for alias in _as_sequence(item.get("aliases")))
        for phrase in phrases:
            _collect(merged, text, phrase, "entity", refs, material_id, page_no)

    # Longest first, then leftmost, then the most specific kind.
    ordered = sorted(
        merged.values(),
        key=lambda entry: (
            -(entry["char_end"] - entry["char_start"]),
            entry["char_start"],
            _KIND_PRIORITY[entry["anchor_kind"]],
        ),
    )

    kept: list[dict[str, Any]] = []
    for entry in ordered:
        if any(
            entry["char_start"] < other["char_end"] and other["char_start"] < entry["char_end"]
            for other in kept
        ):
            continue
        kept.append(entry)
    kept.sort(key=lambda entry: entry["char_start"])

    results: list[dict[str, Any]] = []
    for entry in kept:
        refs = sorted(entry["refs"])
        material_id = entry["material_id"]
        page_no = entry["page_no"]
        # Pick the first candidate (by sorted ref) that carries its own
        # metadata, so the reported material/page always belong to the ref the
        # caller will persist.  Rows without a ref keep the fallback metadata.
        for ref in refs:
            meta = entry["ref_meta"].get(ref) or {}
            if meta.get("material_id") or meta.get("page_no") is not None:
                material_id = meta.get("material_id") or material_id
                page_no = meta["page_no"] if meta.get("page_no") is not None else page_no
                break
        results.append(
            {
                "char_start": entry["char_start"],
                "char_end": entry["char_end"],
                "anchor_text": text[entry["char_start"]:entry["char_end"]],
                "anchor_kind": entry["anchor_kind"],
                "candidate_source_refs": refs,
                "target_material_id": material_id,
                "page_no": page_no,
            }
        )
    return results
