from __future__ import annotations

import json
import re
import threading
from difflib import SequenceMatcher
from typing import Any

from .db import connect, normalize_key, utc_now


ARABIC_CHAR_RE = re.compile(r"[\u0621-\u063a\u0641-\u064a\u066e-\u06d3]")
ARABIC_TOKEN_RE = re.compile(
    r"[\u0621-\u063a\u0641-\u064a\u066e-\u06d3\u064b-\u065f\u0670\u0640\u06d6-\u06ed]+"
)

POS_LABELS = {
    "noun": "名词",
    "verb": "动词",
    "adj": "形容词",
    "adv": "副词",
    "prep": "介词",
    "conj": "连词",
    "pron": "代词",
    "part": "虚词",
    "num": "数词",
    "abbrev": "缩写",
    "foreign": "外来词",
    "punc": "标点",
    "digit": "数字",
}

_ANALYZER: Any = None
_ANALYZER_ERROR: str | None = None
_ANALYZER_LOCK = threading.Lock()


def analyzer_status() -> dict[str, Any]:
    _get_analyzer()
    return {
        "available": _ANALYZER is not None,
        "engine": "CAMeL Tools · Calima MSA r13",
        "license": "代码 MIT；MSA r13 数据 GPL v2",
        "error": _ANALYZER_ERROR,
    }


def _get_analyzer() -> Any:
    global _ANALYZER, _ANALYZER_ERROR
    if _ANALYZER is not None or _ANALYZER_ERROR is not None:
        return _ANALYZER
    with _ANALYZER_LOCK:
        if _ANALYZER is not None or _ANALYZER_ERROR is not None:
            return _ANALYZER
        try:
            from camel_tools.morphology.analyzer import Analyzer
            from camel_tools.morphology.database import MorphologyDB

            database = MorphologyDB.builtin_db("calima-msa-r13")
            _ANALYZER = Analyzer(database, backoff="ADD_ALL", cache_size=4096)
        except Exception as exc:  # pragma: no cover - depends on optional local model
            _ANALYZER_ERROR = f"{type(exc).__name__}: {exc}"
        return _ANALYZER


def strip_selection(value: str, limit: int = 500) -> str:
    value = (value or "").replace("\u202a", "").replace("\u202b", "").replace("\u202c", "")
    value = " ".join(value.split())
    return value.strip()[0:limit]


def classify_selection(selection: str) -> str:
    tokens = ARABIC_TOKEN_RE.findall(selection)
    if not tokens:
        return "other"
    if len(tokens) == 1 and not re.sub(
        r"[\u0621-\u063a\u0641-\u064a\u066e-\u06d3\u064b-\u065f\u0670\u0640\s،؛؟.!«»()]",
        "",
        selection,
    ):
        return "word"
    if len(tokens) <= 4:
        return "phrase"
    return "sentence"


def _clean_lemma(value: str) -> str:
    value = (value or "").strip()
    # CAMeL lexicon identifiers sometimes carry a homograph index: كَتَب_1
    value = re.sub(r"_\d+$", "", value)
    return value.replace("#", "")


def _clean_root(value: str) -> str:
    value = (value or "").strip()
    if not value or value in {"O", "NO_ANALYSIS"}:
        return ""
    # CAMeL encodes roots with dots and uses # for a hamza radical.
    return " ".join(value.replace(".", " ").replace("#", "أ").split())


def _drop_shadda(value: str) -> str:
    return (value or "").replace("ّ", "").strip()


def _candidate_from_analysis(analysis: dict[str, Any], input_word: str = "") -> dict[str, Any]:
    pos = analysis.get("pos") or ""
    lex = _clean_lemma(analysis.get("lex") or analysis.get("stem") or "")
    diac = analysis.get("diac") or analysis.get("stem") or lex
    root = _clean_root(analysis.get("root") or "")
    vocalized_input = _drop_shadda(input_word)
    vocalized_candidate = _drop_shadda(diac)
    exact_form = bool(vocalized_candidate) and (
        vocalized_input == vocalized_candidate
        or (vocalized_input and vocalized_input.startswith(vocalized_candidate))
    )
    return {
        "lemma": lex,
        "lemma_norm": normalize_key(lex),
        "lemma_diacritized": lex,
        "root": root,
        "pos": pos,
        "pos_zh": POS_LABELS.get(pos, pos or "未分类"),
        "pattern": analysis.get("pattern") or "",
        "stem": analysis.get("stem") or "",
        "surface_diacritized": diac,
        "source": analysis.get("source") or "lexicon",
        "gloss_en": analysis.get("gloss") or "",
        "_exact_form": exact_form,
        "_lex_logprob": float(analysis.get("lex_logprob", -99.0)),
    }


def _candidate_priority(candidate: dict[str, Any]) -> tuple[Any, ...]:
    pos_rank = {
        "noun": 0,
        "verb": 1,
        "adj": 2,
        "adv": 3,
        "num": 4,
        "pron": 5,
        "prep": 6,
        "conj": 7,
        "part": 8,
        "abbrev": 12,
        "foreign": 13,
        "noun_prop": 14,
    }
    source_rank = {
        "lex": 0,
        "lexicon": 0,
        "spvar": 1,
        "backoff": 9,
    }.get(candidate.get("source"), 3)
    return (
        0 if candidate.get("_exact_form") else 1,
        -float(candidate.get("_lex_logprob", -99.0)),
        source_rank,
        pos_rank.get(candidate.get("pos"), 10),
        0 if candidate.get("root") else 1,
    )


def analyze_word(surface: str) -> dict[str, Any]:
    status = analyzer_status()
    if not status["available"]:
        return {"available": False, "error": status["error"], "candidates": []}
    tokens = ARABIC_TOKEN_RE.findall(surface)
    if not tokens:
        return {"available": True, "error": None, "candidates": []}
    word = tokens[0]
    # A single selected word can include stray punctuation or a leading article;
    # the analyzer handles clitics and returns all plausible analyses.
    try:
        analyses = _ANALYZER.analyze(word)
    except Exception as exc:  # pragma: no cover - defensive around optional model
        return {"available": False, "error": f"{type(exc).__name__}: {exc}", "candidates": []}

    candidates = [_candidate_from_analysis(item, word) for item in analyses]
    authoritative = [
        candidate
        for candidate in candidates
        if candidate.get("source") != "backoff" and candidate.get("gloss_en") != "NO_ANALYSIS"
    ]
    if authoritative:
        candidates = authoritative
    deduped: dict[tuple[str, str], dict[str, Any]] = {}
    for candidate in candidates:
        key = (candidate["lemma_norm"], candidate["pos"])
        if not candidate["lemma_norm"]:
            continue
        existing = deduped.get(key)
        if existing is None or _candidate_priority(candidate) < _candidate_priority(existing):
            deduped[key] = candidate
    ranked = sorted(deduped.values(), key=_candidate_priority)
    for candidate in ranked:
        candidate.pop("_exact_form", None)
        candidate.pop("_lex_logprob", None)
    return {
        "available": True,
        "error": None,
        "engine": status["engine"],
        "candidates": ranked[:6],
        "analysis_count": len(analyses),
    }


def _article_light_key(value: str) -> str:
    value = normalize_key(value)
    # Keep definite articles out of the comparison key.
    if value.startswith("ال") and len(value) > 4:
        value = value[2:]
    return value


def _similarity(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    if abs(len(left) - len(right)) > 2:
        return 0.0
    return SequenceMatcher(None, left, right).ratio()


def _lexicon_match_score(
    entry: dict[str, Any],
    surface_keys: set[str],
    lemma_keys: set[str],
) -> float:
    arabic_norm = entry["arabic_norm"]
    lemma_norm = entry["lemma_norm"]
    article_key = _article_light_key(arabic_norm)
    score = 0.0
    if arabic_norm in surface_keys:
        score = max(score, 1.0)
    if article_key in surface_keys or arabic_norm in lemma_keys:
        score = max(score, 0.96)
    if lemma_norm in lemma_keys or article_key in lemma_keys:
        score = max(score, 0.94)
    if not score:
        for left in (arabic_norm, article_key, lemma_norm):
            for right in surface_keys | lemma_keys:
                similarity = _similarity(left, right)
                if similarity >= 0.82:
                    score = max(score, similarity * 0.88)
    if score and entry["source_kind"] == "teacher":
        score += 0.025
    return score


def find_lexicon_matches(
    surface: str,
    document_id: int | None,
    morphology: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    candidates = (morphology or {}).get("candidates", [])
    tokens = ARABIC_TOKEN_RE.findall(surface)
    surface_key = _article_light_key(tokens[0]) if tokens else _article_light_key(surface)
    surface_keys = {surface_key, normalize_key(surface)}
    lemma_keys = {surface_key}
    for candidate in candidates[:4]:
        lemma_keys.add(_article_light_key(candidate.get("lemma") or ""))
        lemma_keys.add(_article_light_key(candidate.get("lemma_norm") or ""))
    lemma_keys.discard("")

    conn = connect()
    try:
        if document_id:
            rows = conn.execute(
                """
                SELECT * FROM lexicon_entries
                WHERE source_kind = 'builtin' OR document_id = ?
                """,
                (document_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM lexicon_entries WHERE source_kind = 'builtin'"
            ).fetchall()
    finally:
        conn.close()

    scored: list[tuple[float, dict[str, Any]]] = []
    for row in rows:
        entry = dict(row)
        score = _lexicon_match_score(entry, surface_keys, lemma_keys)
        if score >= 0.72:
            entry["score"] = round(score, 3)
            try:
                entry["usage"] = json.loads(entry.pop("usage_json") or "{}")
            except json.JSONDecodeError:
                entry["usage"] = {}
            scored.append((score, entry))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    return [entry for _, entry in scored[:3]]


def analyze_locally(
    selection: str,
    document_id: int | None = None,
    candidate_index: int | None = None,
) -> dict[str, Any]:
    selection = strip_selection(selection)
    kind = classify_selection(selection)
    morphology = analyze_word(selection) if kind == "word" else {
        "available": analyzer_status()["available"],
        "engine": analyzer_status()["engine"],
        "candidates": [],
    }
    candidates = morphology.get("candidates", [])
    selected_index: int | None = None
    selected_candidate: dict[str, Any] | None = None
    override_applied = False
    matching_morphology = morphology
    if candidates:
        if candidate_index is None:
            selected_index = _saved_override_index(selection, candidates)
            if selected_index is not None:
                override_applied = True
            else:
                selected_index = 0
        else:
            try:
                selected_index = int(candidate_index)
            except (TypeError, ValueError):
                selected_index = 0
        selected_index = min(max(selected_index, 0), len(candidates) - 1)
        selected_candidate = candidates[selected_index]
        # Dictionary matching must follow the form explicitly chosen by the user.
        matching_morphology = {**morphology, "candidates": [selected_candidate]}
    matches = find_lexicon_matches(selection, document_id, matching_morphology)
    return {
        "selection": selection,
        "kind": kind,
        "normalized": normalize_key(selection),
        "morphology": morphology,
        "selected_candidate_index": selected_index,
        "selected_candidate": selected_candidate,
        "override_applied": override_applied,
        "matches": matches,
        "primary": matches[0] if matches else None,
    }


def _saved_override_index(
    selection: str,
    candidates: list[dict[str, Any]],
) -> int | None:
    surface_key = normalize_key(strip_selection(selection))
    if not surface_key:
        return None
    conn = connect()
    try:
        row = conn.execute(
            """
            SELECT candidate_lemma_norm, candidate_pos, candidate_root
            FROM morphology_overrides WHERE surface_norm = ?
            """,
            (surface_key,),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    for index, candidate in enumerate(candidates):
        if (
            candidate.get("lemma_norm") == row["candidate_lemma_norm"]
            and (candidate.get("pos") or "") == row["candidate_pos"]
            and (candidate.get("root") or "") == row["candidate_root"]
        ):
            return index
    return None


def save_morphology_override(
    selection: str,
    candidate_index: int,
) -> dict[str, Any]:
    selection = strip_selection(selection)
    if classify_selection(selection) != "word":
        raise ValueError("只有单个单词可以保存词形选择。")
    morphology = analyze_word(selection)
    candidates = morphology.get("candidates", [])
    try:
        index = int(candidate_index)
    except (TypeError, ValueError) as exc:
        raise ValueError("词形候选编号无效。") from exc
    if index < 0 or index >= len(candidates):
        raise ValueError("没有找到这个 CAMeL 词形候选。")
    chosen = candidates[index]
    surface_key = normalize_key(selection)
    now = utc_now()
    conn = connect()
    try:
        conn.execute(
            """
            INSERT INTO morphology_overrides (
                surface_norm, candidate_lemma_norm, candidate_pos,
                candidate_root, selected_candidate_index, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(surface_norm) DO UPDATE SET
                candidate_lemma_norm = excluded.candidate_lemma_norm,
                candidate_pos = excluded.candidate_pos,
                candidate_root = excluded.candidate_root,
                selected_candidate_index = excluded.selected_candidate_index,
                updated_at = excluded.updated_at
            """,
            (
                surface_key,
                chosen.get("lemma_norm") or "",
                chosen.get("pos") or "",
                chosen.get("root") or "",
                index,
                now,
                now,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return {
        "surface_norm": surface_key,
        "candidate_index": index,
        "candidate": chosen,
    }


def _is_subsequence(needle: str, haystack: str) -> bool:
    if not needle:
        return False
    iterator = iter(haystack)
    return all(any(char == candidate for candidate in iterator) for char in needle)


def _compact_weak_letters(value: str) -> str:
    return re.sub(r"[اويىئؤ]", "", value)


def _highlight_token_variants(token_norm: str) -> set[str]:
    variants = {token_norm}
    current = token_norm
    # Conjunction and preposition clitics are commonly attached to Arabic words.
    for _ in range(2):
        if current and current[0] in "وف":
            current = current[1:]
            variants.add(current)
    if current.startswith("ال") and len(current) > 4:
        variants.add(current[2:])
    for value in list(variants):
        if value.startswith("ال") and len(value) > 4:
            variants.add(value[2:])
        if value[:1] in "بلك" and len(value) > 2:
            variants.add(value[1:])
    return {value for value in variants if value}


def _could_match_token(token_norm: str, target: str) -> bool:
    target_compact = _compact_weak_letters(target)
    for variant in _highlight_token_variants(token_norm):
        if target in variant or _is_subsequence(target, variant):
            return True
        if len(target_compact) >= 2:
            token_compact = _compact_weak_letters(variant)
            if _is_subsequence(target_compact, token_compact):
                return True
    return False


def enrich_highlights_with_morphology(
    plain_text: str,
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Add inflected/clitic forms that CAMeL maps back to a saved lemma."""
    if not plain_text or not items:
        return items

    raw_tokens: dict[str, str] = {}
    for token in ARABIC_TOKEN_RE.findall(plain_text):
        token_key = normalize_key(token)
        if token_key and token_key not in raw_tokens:
            raw_tokens[token_key] = token

    targets: list[tuple[dict[str, Any], set[str]]] = []
    needed_tokens: set[str] = set()
    for item in items:
        lemma = item.get("lemma") or item.get("lemma_diacritized") or ""
        lemma_key = normalize_key(lemma)
        target_variants = {lemma_key}
        if lemma_key.startswith("ال") and len(lemma_key) > 4:
            target_variants.add(lemma_key[2:])
        target_variants.discard("")
        targets.append((item, target_variants))
        for token_key in raw_tokens:
            if any(_could_match_token(token_key, target) for target in target_variants):
                needed_tokens.add(token_key)

    lemma_cache: dict[str, set[str]] = {}
    conn = connect()
    try:
        needed_list = list(needed_tokens)
        for start in range(0, len(needed_list), 400):
            chunk = needed_list[start : start + 400]
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"SELECT token_norm, lemmas_json FROM token_lemma_cache WHERE token_norm IN ({placeholders})",
                chunk,
            ).fetchall()
            for row in rows:
                try:
                    lemma_cache[row["token_norm"]] = set(json.loads(row["lemmas_json"]))
                except json.JSONDecodeError:
                    continue

        now = utc_now()
        for token_key in sorted(needed_tokens - set(lemma_cache)):
            morphology = analyze_word(raw_tokens[token_key])
            lemmas = {
                candidate.get("lemma_norm") or ""
                for candidate in morphology.get("candidates", [])
            }
            lemmas.discard("")
            lemma_cache[token_key] = lemmas
            conn.execute(
                """
                INSERT INTO token_lemma_cache(token_norm, lemmas_json, analyzed_at)
                VALUES (?, ?, ?)
                ON CONFLICT(token_norm) DO UPDATE SET
                    lemmas_json = excluded.lemmas_json,
                    analyzed_at = excluded.analyzed_at
                """,
                (token_key, json.dumps(sorted(lemmas), ensure_ascii=False), now),
            )
        if needed_tokens:
            conn.commit()
    finally:
        conn.close()

    for item, target_variants in targets:
        matched_forms = sorted(
            token_key
            for token_key in needed_tokens
            if lemma_cache.get(token_key, set()) & target_variants
        )
        item["extra_token_norms"] = matched_forms
    return items

