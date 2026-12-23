from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from .db import connect, normalize_key, utc_now


VALID_RATINGS = {"again", "hard", "good", "easy"}


def _parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def add_vocabulary(payload: dict[str, Any]) -> dict[str, Any]:
    selected = str(payload.get("selected") or "").strip()
    lemma = str(payload.get("lemma") or selected).strip()
    meaning = str(payload.get("meaning_zh") or "").strip()
    if not selected or not lemma:
        raise ValueError("缺少选中的词语。")
    if not meaning:
        raise ValueError("还没有释义，暂时不能加入生词本。")
    lemma_diacritized = str(payload.get("lemma_diacritized") or "").strip()
    root = str(payload.get("root") or "").strip()
    pos = str(payload.get("part_of_speech") or payload.get("pos") or "").strip()
    document_id = payload.get("document_id")
    try:
        document_id = int(document_id) if document_id else None
    except (TypeError, ValueError):
        document_id = None
    sentence = str(payload.get("sentence") or "").strip()[:1200]
    usage = payload.get("usage") or {}
    if not isinstance(usage, dict):
        usage = {}
    usage = {
        "notes": usage.get("notes") or payload.get("usage_notes") or [],
        "collocations": usage.get("collocations") or payload.get("collocations") or [],
        "examples": usage.get("examples") or payload.get("examples") or [],
        "context_meaning_zh": usage.get("context_meaning_zh") or "",
    }
    canonical_key = "|".join(
        [normalize_key(lemma), normalize_key(meaning)[:48], normalize_key(pos)]
    )
    now = utc_now()
    conn = connect()
    try:
        existing = conn.execute(
            "SELECT * FROM vocabulary WHERE canonical_key = ?", (canonical_key,)
        ).fetchone()
        added = existing is None
        if existing:
            vocab_id = int(existing["id"])
            conn.execute(
                """
                UPDATE vocabulary SET
                    lemma_diacritized = CASE WHEN lemma_diacritized = '' THEN ? ELSE lemma_diacritized END,
                    root = CASE WHEN root = '' THEN ? ELSE root END,
                    usage_json = CASE WHEN usage_json = '{}' THEN ? ELSE usage_json END,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    lemma_diacritized,
                    root,
                    json.dumps(usage, ensure_ascii=False),
                    now,
                    vocab_id,
                ),
            )
        else:
            cursor = conn.execute(
                """
                INSERT INTO vocabulary (
                    canonical_key, lemma, lemma_diacritized, root, pos,
                    meaning_zh, usage_json, status, ease, interval_days,
                    due_at, reps, lapses, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'new', 2.5, 0, ?, 0, 0, ?, ?)
                """,
                (
                    canonical_key,
                    lemma,
                    lemma_diacritized,
                    root,
                    pos,
                    meaning,
                    json.dumps(usage, ensure_ascii=False),
                    now,
                    now,
                    now,
                ),
            )
            vocab_id = int(cursor.lastrowid)
        duplicate_encounter = conn.execute(
            """
            SELECT 1 FROM encounters
            WHERE vocab_id = ? AND selected_form = ? AND sentence = ?
              AND COALESCE(document_id, -1) = COALESCE(?, -1)
            LIMIT 1
            """,
            (vocab_id, selected, sentence, document_id),
        ).fetchone()
        if not duplicate_encounter:
            conn.execute(
                """
                INSERT INTO encounters(vocab_id, document_id, selected_form, sentence, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (vocab_id, document_id, selected, sentence, now),
            )
        conn.commit()
    finally:
        conn.close()
    return {"id": vocab_id, "added": added, "message": "已加入生词本" if added else "生词本中已有这个词"}


def _due_flag(item: dict[str, Any], now: datetime) -> bool:
    return _parse_time(item["due_at"]) <= now


_VOCAB_SELECT = """
SELECT
    v.*,
    (
        SELECT COUNT(*) FROM encounters e WHERE e.vocab_id = v.id
    ) AS encounter_count,
    (
        SELECT e.sentence FROM encounters e
        WHERE e.vocab_id = v.id AND e.sentence != ''
        ORDER BY e.created_at DESC LIMIT 1
    ) AS source_sentence,
    (
        SELECT e.selected_form FROM encounters e
        WHERE e.vocab_id = v.id
        ORDER BY e.created_at DESC LIMIT 1
    ) AS selected_form
FROM vocabulary v
"""


def _decorate_vocab(row: Any, now: datetime) -> dict[str, Any]:
    item = dict(row)
    try:
        item["usage"] = json.loads(item.pop("usage_json") or "{}")
    except json.JSONDecodeError:
        item["usage"] = {}
    item["due"] = _due_flag(item, now)
    return item


def list_vocabulary(search: str = "", status: str = "all") -> dict[str, Any]:
    now_dt = datetime.now(timezone.utc)
    clauses: list[str] = []
    params: list[Any] = []
    if status in {"new", "learning", "mastered"}:
        clauses.append("v.status = ?")
        params.append(status)
    if search.strip():
        term = f"%{search.strip()}%"
        clauses.append(
            "(v.lemma LIKE ? OR v.lemma_diacritized LIKE ? OR v.meaning_zh LIKE ? OR v.root LIKE ?)"
        )
        params.extend([term, term, term, term])
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    query = _VOCAB_SELECT + where + " ORDER BY v.updated_at DESC, v.id DESC"
    conn = connect()
    try:
        rows = conn.execute(query, params).fetchall()
        all_rows = conn.execute(_VOCAB_SELECT).fetchall()
    finally:
        conn.close()
    items = [_decorate_vocab(row, now_dt) for row in rows]
    all_items = [_decorate_vocab(row, now_dt) for row in all_rows]
    stats = {
        "total": len(all_items),
        "due": sum(1 for item in all_items if item["due"]),
        "learning": sum(1 for item in all_items if item["status"] == "learning"),
        "mastered": sum(1 for item in all_items if item["status"] == "mastered"),
        "new": sum(1 for item in all_items if item["status"] == "new"),
    }
    return {"items": items, "stats": stats}


def delete_vocabulary(vocab_id: int) -> None:
    conn = connect()
    try:
        conn.execute("DELETE FROM vocabulary WHERE id = ?", (vocab_id,))
        conn.commit()
    finally:
        conn.close()


def review_queue(limit: int = 30) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    conn = connect()
    try:
        rows = conn.execute(
            _VOCAB_SELECT + " WHERE v.due_at <= ? ORDER BY v.due_at ASC, v.id ASC LIMIT ?",
            (now.isoformat(timespec="seconds"), limit),
        ).fetchall()
        total_due = conn.execute(
            "SELECT COUNT(*) FROM vocabulary WHERE due_at <= ?",
            (now.isoformat(timespec="seconds"),),
        ).fetchone()[0]
        upcoming = conn.execute(
            """
            SELECT due_at FROM vocabulary
            WHERE due_at > ? ORDER BY due_at ASC LIMIT 1
            """,
            (now.isoformat(timespec="seconds"),),
        ).fetchone()
    finally:
        conn.close()
    items = [_decorate_vocab(row, now) for row in rows]
    return {
        "items": items,
        "due_count": total_due,
        "next_due_at": upcoming["due_at"] if upcoming else None,
    }


def submit_review(vocab_id: int, rating: str) -> dict[str, Any]:
    if rating not in VALID_RATINGS:
        raise ValueError("无效的复习反馈。")
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM vocabulary WHERE id = ?", (vocab_id,)).fetchone()
        if not row:
            raise ValueError("没有找到这张复习卡。")
        interval = float(row["interval_days"] or 0)
        ease = float(row["ease"] or 2.5)
        reps = int(row["reps"] or 0)
        lapses = int(row["lapses"] or 0)
        if rating == "again":
            new_interval = 10 / 1440
            ease = max(1.3, ease - 0.2)
            lapses += 1
        elif rating == "hard":
            new_interval = 0.5 if reps == 0 else max(0.5, interval * 1.2)
            ease = max(1.3, ease - 0.15)
        elif rating == "good":
            if reps == 0:
                new_interval = 1
            elif interval < 3:
                new_interval = 3
            else:
                new_interval = max(1, interval * ease)
        else:
            if reps == 0:
                new_interval = 3
            else:
                new_interval = max(interval + 2, interval * ease * 1.3)
            ease = min(3.0, ease + 0.15)
        new_interval = round(new_interval, 4)
        now = datetime.now(timezone.utc)
        due = now + timedelta(days=new_interval)
        status = "mastered" if new_interval >= 21 else "learning"
        conn.execute(
            """
            UPDATE vocabulary SET
                ease = ?, interval_days = ?, due_at = ?, reps = ?, lapses = ?,
                status = ?, updated_at = ?, last_reviewed_at = ?
            WHERE id = ?
            """,
            (
                ease,
                new_interval,
                due.isoformat(timespec="seconds"),
                reps + 1,
                lapses,
                status,
                now.isoformat(timespec="seconds"),
                now.isoformat(timespec="seconds"),
                vocab_id,
            ),
        )
        conn.execute(
            """
            INSERT INTO reviews(vocab_id, rating, interval_before, interval_after, reviewed_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                vocab_id,
                rating,
                interval,
                new_interval,
                now.isoformat(timespec="seconds"),
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return {
        "id": vocab_id,
        "rating": rating,
        "interval_days": new_interval,
        "due_at": due.isoformat(timespec="seconds"),
        "status": status,
    }

