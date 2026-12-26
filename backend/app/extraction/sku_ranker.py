"""Pure-Python sublinear TF-IDF character n-gram (3..5) SKU ranker with attribute gating."""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

from backend.app.extraction.validators import normalize_sku, normalize_unit

_THREAD_LENGTH_RE = re.compile(
    r"(?<![A-Za-z0-9])M(\d{1,3}(?:\.\d+)?)\s*[xX×]\s*(\d{1,4}(?:\.\d+)?)\b",
    re.IGNORECASE,
)
_THREAD_RE = re.compile(r"(?<![A-Za-z0-9])M(\d{1,3}(?:\.\d+)?)(?=$|[^A-Za-z0-9])", re.IGNORECASE)
_MM_SIZE_RE = re.compile(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*(mm|cm|inch|in|dn)\b", re.IGNORECASE)
_GRADE_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:SS[-\s]?|AISI[-\s]?)?(304L?|316L?|202|410|430)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_CLASS_GRADE_RE = re.compile(r"\b(8\.8|10\.9|12\.9|4\.6)\b")
_BEARING_CODE_RE = re.compile(r"\b([236][0-3]\d{2})\b")

_MATERIAL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("SS", re.compile(r"\b(?:SS|STAINLESS(?:\s+STEEL)?)\b|(?<![A-Za-z0-9])SS(?=\d{3}\b)", re.I)),
    ("BRASS", re.compile(r"\bBRASS\b", re.I)),
    ("COPPER", re.compile(r"\bCOPPER\b", re.I)),
    ("NBR", re.compile(r"\b(?:NITRILE|NBR)\b", re.I)),
    ("PTFE", re.compile(r"\b(?:PTFE|TEFLON)\b", re.I)),
    ("FKM", re.compile(r"\b(?:VITON|FKM)\b", re.I)),
    ("EPDM", re.compile(r"\bEPDM\b", re.I)),
    ("PVC", re.compile(r"\b(?:CPVC|UPVC|PVC)\b", re.I)),
    ("NYLON", re.compile(r"\bNYLON\b", re.I)),
    ("ALU", re.compile(r"\b(?:ALUMINIUM|ALUMINUM)\b", re.I)),
    ("MS", re.compile(r"\b(?:MILD\s+STEEL|MS)\b", re.I)),
    ("GI", re.compile(r"\b(?:GALVANIZED|GALVANISED|GI)\b", re.I)),
    ("CI", re.compile(r"\b(?:CAST\s+IRON|CI)\b", re.I)),
]

_STOP_TOKENS = {"for", "with", "the", "and", "of", "in", "to", "a"}


def _normalize_text(text: str | None) -> str:
    if not text:
        return ""
    cleaned = re.sub(r"[-_/.,:;()]+", " ", str(text).lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _char_ngrams(text: str, min_n: int = 3, max_n: int = 5) -> Counter[str]:
    norm = _normalize_text(text)
    if not norm:
        return Counter()
    padded = f" {norm} "
    counts: Counter[str] = Counter()
    length = len(padded)
    for n in range(min_n, max_n + 1):
        if length < n:
            continue
        for i in range(length - n + 1):
            gram = padded[i : i + n]
            if gram.strip():
                counts[gram] += 1
    return counts


def _word_tokens(text: str) -> Counter[str]:
    norm = _normalize_text(text)
    if not norm:
        return Counter()
    counts: Counter[str] = Counter()
    for tok in norm.split():
        if tok in _STOP_TOKENS:
            continue
        counts[tok] += 1
        # Split attached units such as "25mm" into "25" and "mm" as helper tokens
        unit_split = re.match(r"^(\d+(?:\.\d+)?)(mm|cm|in|dn)$", tok)
        if unit_split:
            counts[unit_split.group(1)] += 1
            counts[unit_split.group(2)] += 1
    return counts


def extract_attributes(
    sku: str | None,
    description: str | None,
    unit: str | None = None,
    attributes_json: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Extract normalized engineering dimensions, grades, materials, and pack units."""
    combined = f"{sku or ''} {description or ''}".strip()

    threads: set[str] = set()
    lengths: set[str] = set()
    mm_sizes: set[str] = set()
    grades: set[str] = set()
    materials: set[str] = set()

    for m in _THREAD_LENGTH_RE.finditer(combined):
        threads.add(f"M{m.group(1).upper()}")
        lengths.add(m.group(2))

    for m in _THREAD_RE.finditer(combined):
        threads.add(f"M{m.group(1).upper()}")

    for m in _MM_SIZE_RE.finditer(combined):
        num = m.group(1)
        unit_sfx = m.group(2).lower()
        mm_sizes.add(f"{num}{unit_sfx}")

    for m in _GRADE_RE.finditer(combined):
        grades.add(m.group(1).upper())

    for m in _CLASS_GRADE_RE.finditer(combined):
        grades.add(m.group(1))

    if re.search(r"\b(?:BEARING|BRG)\b", combined, re.I):
        for m in _BEARING_CODE_RE.finditer(combined):
            grades.add(f"BRG{m.group(1)}")

    for mat_code, pat in _MATERIAL_PATTERNS:
        if pat.search(combined):
            materials.add(mat_code)

    unit_norm = normalize_unit(unit)
    if attributes_json:
        if not unit_norm and attributes_json.get("unit"):
            unit_norm = normalize_unit(str(attributes_json["unit"]))
        if attributes_json.get("thread"):
            threads.add(str(attributes_json["thread"]).upper())
        if attributes_json.get("size"):
            sz = str(attributes_json["size"]).lower().replace(" ", "")
            if sz.startswith("m") and sz[1:].replace(".", "", 1).isdigit():
                threads.add(sz.upper())
            else:
                mm_sizes.add(sz)
        if attributes_json.get("grade"):
            grades.add(str(attributes_json["grade"]).upper())
        if attributes_json.get("material"):
            materials.add(str(attributes_json["material"]).upper())

    return {
        "threads": sorted(threads),
        "lengths": sorted(lengths),
        "mm_sizes": sorted(mm_sizes),
        "grades": sorted(grades),
        "materials": sorted(materials),
        "unit_norm": unit_norm,
    }


def check_attribute_compatibility(
    query_attrs: dict[str, Any],
    cand_attrs: dict[str, Any],
) -> tuple[bool, list[str], list[str]]:
    """Verify dimension, thread, length, grade, material, and unit compatibility."""
    conflicts: list[str] = []
    matches: list[str] = []

    q_threads = set(query_attrs.get("threads") or [])
    c_threads = set(cand_attrs.get("threads") or [])
    if q_threads and c_threads:
        if q_threads & c_threads:
            matches.append(f"thread {','.join(sorted(q_threads & c_threads))}")
        else:
            conflicts.append(
                f"thread mismatch ({'/'.join(sorted(q_threads))} vs {'/'.join(sorted(c_threads))})"
            )

    q_lengths = set(query_attrs.get("lengths") or [])
    c_lengths = set(cand_attrs.get("lengths") or [])
    if q_lengths and c_lengths:
        if q_lengths & c_lengths:
            matches.append(f"length {','.join(sorted(q_lengths & c_lengths))}")
        else:
            conflicts.append(
                f"length mismatch ({'/'.join(sorted(q_lengths))} vs {'/'.join(sorted(c_lengths))})"
            )

    q_mm = set(query_attrs.get("mm_sizes") or [])
    c_mm = set(cand_attrs.get("mm_sizes") or [])
    if q_mm and c_mm:
        if q_mm & c_mm:
            matches.append(f"size {','.join(sorted(q_mm & c_mm))}")
        else:
            conflicts.append(
                f"dimension mismatch ({'/'.join(sorted(q_mm))} vs {'/'.join(sorted(c_mm))})"
            )
    elif (q_threads and c_mm) or (c_threads and q_mm):
        # Cross-check metric thread diameter (e.g. M8) against explicit mm size (e.g. 10mm)
        t_nums = {t[1:] for t in (q_threads or c_threads)}
        m_nums = {s[:-2] for s in (c_mm or q_mm) if s.endswith("mm")}
        if t_nums and m_nums:
            if t_nums & m_nums:
                matches.append(f"nominal {','.join(sorted(t_nums & m_nums))}mm")
            else:
                t_lbl = "/".join(sorted(t_nums))
                m_lbl = "/".join(sorted(m_nums))
                conflicts.append(f"dimension mismatch (M{t_lbl} vs {m_lbl}mm)")

    q_grades = set(query_attrs.get("grades") or [])
    c_grades = set(cand_attrs.get("grades") or [])
    if q_grades and c_grades:
        if q_grades & c_grades:
            matches.append(f"grade {','.join(sorted(q_grades & c_grades))}")
        else:
            conflicts.append(
                f"grade mismatch ({'/'.join(sorted(q_grades))} vs {'/'.join(sorted(c_grades))})"
            )

    q_mats = set(query_attrs.get("materials") or [])
    c_mats = set(cand_attrs.get("materials") or [])
    if q_mats and c_mats:
        if q_mats & c_mats:
            matches.append(f"material {','.join(sorted(q_mats & c_mats))}")
        else:
            conflicts.append(
                f"material mismatch ({'/'.join(sorted(q_mats))} vs {'/'.join(sorted(c_mats))})"
            )

    q_unit = query_attrs.get("unit_norm")
    c_unit = cand_attrs.get("unit_norm")
    if q_unit and c_unit:
        if q_unit == c_unit:
            matches.append(f"unit {q_unit}")
        else:
            conflicts.append(f"unit mismatch ({q_unit} vs {c_unit})")

    return len(conflicts) == 0, conflicts, matches


def _build_tfidf_index(
    docs_counts: list[Counter[str]],
) -> tuple[dict[str, float], list[dict[str, float]]]:
    num_docs = len(docs_counts)
    df: Counter[str] = Counter()
    for cnt in docs_counts:
        for term in cnt:
            df[term] += 1

    idf = {
        term: math.log((1.0 + num_docs) / (1.0 + freq)) + 1.0
        for term, freq in df.items()
    }

    vectors: list[dict[str, float]] = []
    for cnt in docs_counts:
        vec: dict[str, float] = {}
        norm_sq = 0.0
        for term, raw_tf in cnt.items():
            w = (1.0 + math.log(raw_tf)) * idf[term]
            vec[term] = w
            norm_sq += w * w
        if norm_sq > 0.0:
            inv_norm = 1.0 / math.sqrt(norm_sq)
            for term in vec:
                vec[term] *= inv_norm
        vectors.append(vec)
    return idf, vectors


def _vectorize_query(
    counts: Counter[str],
    idf: dict[str, float],
    num_docs: int,
) -> dict[str, float]:
    default_idf = math.log((1.0 + num_docs) / 1.0) + 1.0
    vec: dict[str, float] = {}
    norm_sq = 0.0
    for term, raw_tf in counts.items():
        w = (1.0 + math.log(raw_tf)) * idf.get(term, default_idf)
        vec[term] = w
        norm_sq += w * w
    if norm_sq > 0.0:
        inv_norm = 1.0 / math.sqrt(norm_sq)
        for term in vec:
            vec[term] *= inv_norm
    return vec


def _cosine(vec_a: dict[str, float], vec_b: dict[str, float]) -> float:
    if not vec_a or not vec_b:
        return 0.0
    if len(vec_a) > len(vec_b):
        vec_a, vec_b = vec_b, vec_a
    return sum(val * vec_b.get(term, 0.0) for term, val in vec_a.items())


class CharNgramTfIdfRanker:
    """Sublinear TF-IDF character n-gram (3..5) + token + attribute compatibility SKU ranker."""

    def __init__(self, po_lines: list[dict[str, Any]]) -> None:
        self.po_lines = list(po_lines)
        self.num_docs = len(self.po_lines)

        full_char_counts: list[Counter[str]] = []
        sku_char_counts: list[Counter[str]] = []
        tok_counts: list[Counter[str]] = []
        self._cand_meta: list[dict[str, Any]] = []

        for item in self.po_lines:
            po_line_id = str(item.get("id") or item.get("purchase_order_line_id") or "")
            sku_norm = normalize_sku(item.get("sku_norm") or item.get("sku") or "")
            desc = str(item.get("description") or "")
            unit_norm = item.get("unit_norm") or item.get("unit")
            raw_attrs = item.get("attributes_json")
            attrs_json = raw_attrs if isinstance(raw_attrs, dict) else None

            full_text = f"{sku_norm} {desc}".strip()
            full_char_counts.append(_char_ngrams(full_text, 3, 5))
            sku_char_counts.append(_char_ngrams(sku_norm, 3, 5))
            tok_counts.append(_word_tokens(full_text))

            self._cand_meta.append(
                {
                    "id": po_line_id,
                    "sku_norm": sku_norm,
                    "sku_alnum": re.sub(r"[^A-Z0-9]", "", sku_norm),
                    "description": desc,
                    "attrs": extract_attributes(sku_norm, desc, unit_norm, attrs_json),
                }
            )

        self._full_idf, self._full_vecs = _build_tfidf_index(full_char_counts)
        self._sku_idf, self._sku_vecs = _build_tfidf_index(sku_char_counts)
        self._tok_idf, self._tok_vecs = _build_tfidf_index(tok_counts)

    def rank(
        self,
        query_sku: str,
        query_desc: str,
        query_unit: str | None = None,
        top_k: int = 3,
    ) -> list[dict[str, Any]]:
        """Rank PO line candidates for a query SKU, description, and unit."""
        if not self.po_lines or top_k <= 0:
            return []

        q_sku_norm = normalize_sku(query_sku)
        q_sku_alnum = re.sub(r"[^A-Z0-9]", "", q_sku_norm)
        q_full = f"{q_sku_norm} {query_desc or ''}".strip()

        q_full_vec = _vectorize_query(_char_ngrams(q_full, 3, 5), self._full_idf, self.num_docs)
        q_sku_vec = _vectorize_query(_char_ngrams(q_sku_norm, 3, 5), self._sku_idf, self.num_docs)
        q_tok_vec = _vectorize_query(_word_tokens(q_full), self._tok_idf, self.num_docs)
        q_attrs = extract_attributes(q_sku_norm, query_desc, query_unit)

        scored: list[dict[str, Any]] = []
        for idx, meta in enumerate(self._cand_meta):
            compatible, conflicts, attr_matches = check_attribute_compatibility(
                q_attrs, meta["attrs"]
            )

            sim_full = _cosine(q_full_vec, self._full_vecs[idx])
            sim_sku = _cosine(q_sku_vec, self._sku_vecs[idx])
            sim_tok = _cosine(q_tok_vec, self._tok_vecs[idx])

            is_exact = bool(q_sku_norm and q_sku_norm == meta["sku_norm"])
            is_alnum_exact = bool(q_sku_alnum and q_sku_alnum == meta["sku_alnum"])

            evidence: list[str] = []
            if is_exact and compatible:
                method = "exact"
                score = 1.0
                evidence.append(f"Exact normalized SKU match: {q_sku_norm}")
            elif is_alnum_exact and compatible:
                method = "tfidf_char_ngram"
                score = 0.98
                evidence.append(f"Exact alphanumeric SKU match: {q_sku_norm} ~ {meta['sku_norm']}")
            else:
                method = "tfidf_char_ngram"
                raw_sim = 0.52 * sim_full + 0.24 * sim_sku + 0.24 * sim_tok
                if compatible:
                    attr_bonus = 0.04 * min(2, len(attr_matches)) if raw_sim > 0.08 else 0.0
                    score = min(0.97, raw_sim + attr_bonus)
                else:
                    # Strong penalty so attribute-compatible candidates outrank hard negatives.
                    score = min(0.32, raw_sim * 0.25)
                evidence.append(
                    f"Char 3-5 TF-IDF cosine={sim_full:.3f}, "
                    f"SKU cosine={sim_sku:.3f}, token cosine={sim_tok:.3f}"
                )

            if attr_matches:
                evidence.append("Matched attributes: " + "; ".join(attr_matches))
            if conflicts:
                evidence.append("Attribute conflict: " + "; ".join(conflicts))

            scored.append(
                {
                    "purchase_order_line_id": meta["id"],
                    "sku_norm": meta["sku_norm"],
                    "description": meta["description"],
                    "score": round(max(0.0, min(1.0, score)), 4),
                    "method": method,
                    "evidence": evidence,
                    "attribute_compatible": compatible,
                }
            )

        scored.sort(
            key=lambda r: (1 if r["attribute_compatible"] else 0, r["score"]),
            reverse=True,
        )
        return scored[:top_k]


def rank_sku_candidates(
    query_sku: str,
    query_desc: str,
    query_unit: str | None,
    po_lines: list[dict[str, Any]],
    top_k: int = 3,
) -> list[dict[str, Any]]:
    """Rank PO line candidates for a query SKU/description/unit using CharNgramTfIdfRanker."""
    if not po_lines or top_k <= 0:
        return []
    ranker = CharNgramTfIdfRanker(po_lines)
    return ranker.rank(
        query_sku=query_sku,
        query_desc=query_desc,
        query_unit=query_unit,
        top_k=top_k,
    )
