from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any

import httpx

from .db import connect, normalize_key, utc_now
from .language import analyze_locally, strip_selection


PROMPT_VERSION = "arabic-reader-context-v4"
SETTING_KEYS = (
    "ai_base_url",
    "ai_model",
    "ai_quick_model",
    "ai_deep_model",
    "ai_api_key",
)


def get_ai_settings() -> dict[str, str]:
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT key, value FROM settings WHERE key IN (?, ?, ?, ?, ?)",
            SETTING_KEYS,
        ).fetchall()
    finally:
        conn.close()
    stored = {row["key"]: row["value"] for row in rows}
    legacy_model = os.environ.get("NUR_AI_MODEL") or stored.get("ai_model", "")
    quick_model = (
        os.environ.get("NUR_AI_QUICK_MODEL")
        or stored.get("ai_quick_model", "")
        or legacy_model
    )
    deep_model = (
        os.environ.get("NUR_AI_DEEP_MODEL")
        or stored.get("ai_deep_model", "")
        or legacy_model
        or quick_model
    )
    return {
        "base_url": os.environ.get("NUR_AI_BASE_URL") or stored.get("ai_base_url", ""),
        "quick_model": quick_model,
        "deep_model": deep_model,
        "api_key": os.environ.get("NUR_AI_API_KEY") or stored.get("ai_api_key", ""),
    }


def public_ai_settings() -> dict[str, Any]:
    settings = get_ai_settings()
    key = settings["api_key"]
    return {
        "base_url": settings["base_url"],
        "quick_model": settings["quick_model"],
        "deep_model": settings["deep_model"],
        "has_key": bool(key),
        "key_hint": f"••••{key[-4:]}" if len(key) >= 4 else "",
        "configured": bool(settings["base_url"] and settings["quick_model"] and key),
    }


def save_ai_settings(payload: dict[str, Any]) -> dict[str, Any]:
    current = get_ai_settings()
    base_url = str(payload.get("base_url") or "").strip().rstrip("/")
    legacy_model = str(payload.get("model") or "").strip()
    quick_model = str(payload.get("quick_model") or legacy_model or current["quick_model"]).strip()
    deep_model = str(
        payload.get("deep_model")
        or legacy_model
        or current["deep_model"]
        or quick_model
    ).strip()
    api_key = str(payload.get("api_key") or "").strip()
    if payload.get("clear_key"):
        api_key = ""
    elif not api_key:
        api_key = current["api_key"]
    values = {
        "ai_base_url": base_url,
        # Keep ai_model as a compatibility mirror for databases created by v1.
        "ai_model": quick_model,
        "ai_quick_model": quick_model,
        "ai_deep_model": deep_model,
        "ai_api_key": api_key,
    }
    conn = connect()
    try:
        for key, value in values.items():
            conn.execute(
                """
                INSERT INTO settings(key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )
        conn.commit()
    finally:
        conn.close()
    return public_ai_settings()


def _chat_url(base_url: str) -> str:
    base_url = base_url.rstrip("/")
    if base_url.endswith("/chat/completions"):
        return base_url
    return f"{base_url}/chat/completions"


class AIError(RuntimeError):
    pass


def _call_openai_compatible(
    settings: dict[str, str],
    messages: list[dict[str, str]],
    *,
    # Reasoning models spend part of this budget on hidden reasoning before
    # producing the final JSON. A 900-token limit can truncate or empty content.
    max_tokens: int = 4096,
    json_mode: bool = True,
    timeout: float = 75.0,
) -> str:
    url = _chat_url(settings["base_url"])
    payload: dict[str, Any] = {
        "model": settings.get("model") or settings["quick_model"],
        "messages": messages,
        "temperature": 0.15,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    headers = {
        "Authorization": f"Bearer {settings['api_key']}",
        "Content-Type": "application/json",
    }
    try:
        with httpx.Client(timeout=timeout) as client:
            response = client.post(url, headers=headers, json=payload)
            if response.status_code == 400 and json_mode:
                payload.pop("response_format", None)
                response = client.post(url, headers=headers, json=payload)
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        detail = exc.response.text[:400]
        raise AIError(f"AI 服务返回 {exc.response.status_code}：{detail}") from exc
    except httpx.TimeoutException as exc:
        raise AIError("AI 服务响应超时，本地词形分析结果仍然可用。") from exc
    except httpx.RequestError as exc:
        raise AIError(f"无法连接 AI 服务：{exc}") from exc
    try:
        data = response.json()
    except ValueError as exc:
        raise AIError("AI 服务返回成功，但响应不是 JSON，可能不是 OpenAI 兼容接口。") from exc
    return _completion_content(data)


def _completion_content(data: Any) -> str:
    """Read Chat Completions content and report reasoning truncation clearly."""
    if not isinstance(data, dict):
        raise AIError("AI 服务返回的 JSON 不是对象，无法读取回答。")
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        detail = data.get("error") or data.get("message") or "响应中没有 choices"
        raise AIError(f"AI 服务没有返回 Chat Completions 结果：{str(detail)[:180]}")
    choice = choices[0]
    if not isinstance(choice, dict):
        raise AIError("AI 服务的 choices[0] 格式无法识别。")
    message = choice.get("message")
    if not isinstance(message, dict):
        raise AIError("AI 服务没有返回 choices[0].message。")
    content = message.get("content")
    # Some compatible providers return content as typed parts instead of a string.
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                text = part.get("text") or part.get("content")
                if isinstance(text, str):
                    parts.append(text)
        content = "".join(parts)
    if not isinstance(content, str):
        content = ""
    finish_reason = choice.get("finish_reason")
    reasoning = message.get("reasoning_content") or message.get("reasoning")
    if not content.strip():
        if finish_reason == "length":
            raise AIError(
                "模型把本次输出预算用在了内部推理，没留下最终回答。"
                "当前请求已使用较高预算；若仍出现，请在设置中换用普通对话模型或缩短文本。"
            )
        if isinstance(reasoning, str) and reasoning.strip():
            raise AIError("模型只返回了内部推理，没有返回最终 JSON；请换用普通对话模型。")
        raise AIError("AI 服务返回成功，但 choices[0].message.content 为空。")
    if finish_reason == "length":
        raise AIError("模型的回答达到长度上限，JSON 被截断；本次结果没有写入缓存。")
    return content


def _extract_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", cleaned)
        if not match:
            raise AIError("AI 没有返回结构化结果。")
        try:
            parsed = json.loads(match.group(0))
        except json.JSONDecodeError as exc:
            raise AIError("AI 返回的 JSON 无法解析。") from exc
    if not isinstance(parsed, dict):
        raise AIError("AI 返回的结构不是对象。")
    return parsed


def _system_prompt() -> str:
    return """你是“阿语阅读台”的助教，一位严谨、克制的现代标准阿拉伯语老师，服务对象是中国阿语学习者。
你的任务不是把整篇课文翻译出来，而是解释用户当前选中的词、短语或句子。

必须遵守：
1. 阿拉伯语的词根、原形、词性和变位必须优先服从所提供的 CAMeL Tools 候选与老师词表。不得凭空编造词根或元音。
2. 老师词表的释义优先；如果当前语境与老师给的第一个义项不同，可以指出语境义，但不要覆盖老师原义。
3. 先给出脱离本句的常用词典义 dictionary_gloss_zh，再判断本句取哪一个义项。
4. 只解释当前句子真正需要的义项，通常给 1—2 个即可。用法说明要具体、短小。
5. 阿拉伯语例句必须使用现代标准语并带基本元音符号；不确定拼写时宁可省略该例句。
6. 不确定时降低 confidence 并在 caveats 中明确说明。
7. 全部面向用户的内容使用简体中文，阿拉伯语保留原文。

只返回一个 JSON 对象，不要 Markdown。结构如下：
{
  "dictionary_gloss_zh": "脱离本句时，这个词最常用的词典义；短语或句子时可为空",
  "meaning_zh": "选中内容在本句中的简明中文意思",
  "lemma": "阿拉伯语原形，仅单词时填写，否则空字符串",
  "lemma_diacritized": "带元音的原形",
  "root": "用空格分隔的阿拉伯语词根字母，例如 ك ت ب；不确定则为空",
  "part_of_speech": "名词/动词/形容词/副词/介词/连词/代词/短语/句子/其他",
  "usage_notes": ["1—3条真正有用的用法提醒"],
  "collocations": [{"arabic":"搭配","chinese":"中文"}],
  "examples": [{"arabic":"简短例句","chinese":"中文"}],
  "sentence_translation": "选中内容所在句子的自然中文翻译",
  "grammar_note": "只在有明确帮助时解释句法或词形；否则空字符串",
  "confidence": "high|medium|low",
  "caveats": ["不确定之处，通常为空"]
}"""


def _quick_system_prompt() -> str:
    return """你是“阿语阅读台”的快速阿语查词器，服务对象是中国阿语学习者。
这是默认的高频查词路径，只解决“眼前这一处是什么意思”。不要展开完整词条，不要输出推理过程。

规则：
1. 先给出脱离本句的常用词典义 dictionary_gloss_zh，再给出本句中的意思 meaning_zh。两者必须分开，不能把语境义当成常用义。
2. 优先采用老师词表或内置词典的释义；若本句明显是别的义项，在 meaning_zh 中说明，但不要覆盖原义。
3. 原形、词根和词性由本地分析器展示，不要重复生成，也不要猜词根。
4. 只给出一条最重要、最常用的提醒；没有把握就留空。
5. 只给一个简短现代标准语例句；不确定拼写时两个例句字段都留空。
6. 选中内容是句子时，dictionary_gloss_zh 留空，meaning_zh 写自然中文翻译，usage_note 只写最重要的结构提示，例句留空。
7. 全部面向用户的内容使用简体中文，阿拉伯语保留原文。

只返回一个紧凑 JSON 对象，不要 Markdown：
{
  "dictionary_gloss_zh": "脱离本句时最常用的中文词典义",
  "meaning_zh": "本句中的简明中文意思",
  "usage_note": "一条最值得注意的用法，没有则为空字符串",
  "example_arabic": "一个很短的标准语例句，没有则为空字符串",
  "example_zh": "例句中文，没有则为空字符串",
  "confidence": "high|medium|low"
}"""


def _user_prompt(
    selection: str,
    sentence: str,
    kind: str,
    local_result: dict[str, Any],
) -> str:
    morphology = local_result.get("morphology", {}).get("candidates", [])[:5]
    matches = []
    for match in local_result.get("matches", []):
        matches.append(
            {
                "arabic": match.get("arabic"),
                "meaning_zh": match.get("meaning_zh"),
                "source": match.get("source_label") or match.get("source_kind"),
                "score": match.get("score"),
            }
        )
    data = {
        "selection": selection,
        "selection_type": kind,
        "sentence": sentence,
        "camel_tools_candidates": morphology,
        "user_selected_candidate_index": local_result.get("selected_candidate_index"),
        "user_selected_candidate": local_result.get("selected_candidate"),
        "local_dictionary_matches": matches,
    }
    return (
        "请依据以下材料生成查词卡。若 user_selected_candidate 不为空，它代表用户在 CAMeL 候选中"
        "手动选定的词形，必须服从该选择，不得换成其他候选：\n"
        + json.dumps(data, ensure_ascii=False, indent=2)
    )


def _string(value: Any, default: str = "") -> str:
    return value.strip() if isinstance(value, str) else default


def _string_list(value: Any, limit: int = 4) -> list[str]:
    if not isinstance(value, list):
        return []
    return [_string(item) for item in value if _string(item)][:limit]


def _object_list(value: Any, limit: int = 3) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    result: list[dict[str, str]] = []
    for item in value[:limit]:
        if isinstance(item, dict):
            arabic = _string(item.get("arabic"))
            chinese = _string(item.get("chinese"))
            if arabic or chinese:
                result.append({"arabic": arabic, "chinese": chinese})
    return result


def _normalize_ai_payload(payload: dict[str, Any]) -> dict[str, Any]:
    confidence = _string(payload.get("confidence"), "medium").lower()
    if confidence not in {"high", "medium", "low"}:
        confidence = "medium"
    return {
        "dictionary_gloss_zh": _string(payload.get("dictionary_gloss_zh")),
        "meaning_zh": _string(payload.get("meaning_zh")),
        "lemma": _string(payload.get("lemma")),
        "lemma_diacritized": _string(payload.get("lemma_diacritized")),
        "root": _string(payload.get("root")),
        "part_of_speech": _string(payload.get("part_of_speech")),
        "usage_notes": _string_list(payload.get("usage_notes")),
        "collocations": _object_list(payload.get("collocations")),
        "examples": _object_list(payload.get("examples"), limit=2),
        "sentence_translation": _string(payload.get("sentence_translation")),
        "grammar_note": _string(payload.get("grammar_note")),
        "confidence": confidence,
        "caveats": _string_list(payload.get("caveats")),
    }


def _normalize_quick_payload(payload: dict[str, Any]) -> dict[str, Any]:
    confidence = _string(payload.get("confidence"), "medium").lower()
    if confidence not in {"high", "medium", "low"}:
        confidence = "medium"
    usage_note = _string(payload.get("usage_note"))
    example_arabic = _string(payload.get("example_arabic"))
    example_zh = _string(payload.get("example_zh"))
    examples = (
        [{"arabic": example_arabic, "chinese": example_zh}]
        if example_arabic or example_zh
        else []
    )
    return {
        "dictionary_gloss_zh": _string(payload.get("dictionary_gloss_zh")),
        "meaning_zh": _string(payload.get("meaning_zh")),
        "lemma": "",
        "lemma_diacritized": "",
        "root": "",
        "part_of_speech": "",
        "usage_notes": [usage_note] if usage_note else [],
        "collocations": [],
        "examples": examples,
        "sentence_translation": "",
        "grammar_note": "",
        "confidence": confidence,
        "caveats": [],
    }


def test_ai_connection() -> dict[str, Any]:
    settings = get_ai_settings()
    if not (settings["base_url"] and settings["quick_model"] and settings["api_key"]):
        raise AIError("请先填写 Base URL、模型名称和 API Key。")
    content = _call_openai_compatible(
        {**settings, "model": settings["quick_model"]},
        [
            {"role": "system", "content": "你是连接测试助手，只回复 OK。"},
            {"role": "user", "content": "连接测试"},
        ],
        max_tokens=256,
        json_mode=False,
        timeout=40.0,
    )
    return {"ok": True, "message": content.strip()[:60]}


def _cache_key(
    selection: str,
    sentence: str,
    model: str,
    depth: str,
    local_result: dict[str, Any],
) -> str:
    primary = local_result.get("primary") or {}
    chosen = local_result.get("selected_candidate") or {}
    raw = "\n".join(
        [
            PROMPT_VERSION,
            depth,
            model,
            normalize_key(selection),
            sentence.strip(),
            str(primary.get("id") or ""),
            str(primary.get("meaning_zh") or ""),
            str(local_result.get("selected_candidate_index")),
            str(chosen.get("lemma_norm") or ""),
            str(chosen.get("pos") or ""),
            str(chosen.get("root") or ""),
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _read_cache(key: str) -> dict[str, Any] | None:
    conn = connect()
    try:
        row = conn.execute(
            "SELECT payload_json FROM lookup_cache WHERE cache_key = ?", (key,)
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    try:
        return json.loads(row["payload_json"])
    except json.JSONDecodeError:
        return None


def _write_cache(key: str, payload: dict[str, Any]) -> None:
    conn = connect()
    try:
        conn.execute(
            """
            INSERT INTO lookup_cache(cache_key, payload_json, created_at)
            VALUES (?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                payload_json = excluded.payload_json,
                created_at = excluded.created_at
            """,
            (key, json.dumps(payload, ensure_ascii=False), utc_now()),
        )
        conn.commit()
    finally:
        conn.close()


def _select_authoritative_fields(
    ai: dict[str, Any],
    local_result: dict[str, Any],
) -> tuple[str, str, str]:
    candidates = local_result.get("morphology", {}).get("candidates", [])
    selected_index = local_result.get("selected_candidate_index") or 0
    selected = local_result.get("selected_candidate")
    if selected and (selected_index > 0 or local_result.get("override_applied")):
        return (
            selected.get("lemma") or "",
            selected.get("lemma_diacritized") or "",
            selected.get("root") or "",
        )
    ai_lemma_key = normalize_key(ai.get("lemma") or "")
    matched_candidate = next(
        (
            candidate
            for candidate in candidates
            if normalize_key(candidate.get("lemma") or "") == ai_lemma_key
        ),
        None,
    )
    chosen = matched_candidate or (candidates[0] if candidates else None)
    if chosen:
        return (
            chosen.get("lemma") or "",
            chosen.get("lemma_diacritized") or "",
            chosen.get("root") or "",
        )
    return ai.get("lemma") or "", ai.get("lemma_diacritized") or "", ai.get("root") or ""


def _build_local_base(
    selection: str,
    document_id: int | None = None,
    candidate_index: int | None = None,
) -> tuple[
    dict[str, Any],
    dict[str, Any],
    dict[str, Any] | None,
    dict[str, str],
    bool,
]:
    selection = strip_selection(selection)
    local_result = analyze_locally(selection, document_id, candidate_index)
    primary = local_result.get("primary")
    settings = get_ai_settings()
    configured = bool(
        settings["base_url"] and settings["quick_model"] and settings["api_key"]
    )

    base: dict[str, Any] = {
        **local_result,
        "meaning_zh": primary["meaning_zh"] if primary else "",
        "context_meaning_zh": "",
        "dictionary_zh": primary["meaning_zh"] if primary else "",
        "general_meaning_source": "local_dictionary" if primary else "",
        "lemma": "",
        "lemma_diacritized": "",
        "root": "",
        "part_of_speech": "",
        "usage_notes": [],
        "collocations": [],
        "examples": [],
        "sentence_translation": "",
        "grammar_note": "",
        "confidence": "high" if primary else "medium",
        "caveats": [],
        "source_kind": primary["source_kind"] if primary else "morphology",
        "source_label": primary["source_label"] if primary else "本地词形分析",
        "ai": {
            "used": False,
            "configured": configured,
            "error": None,
            "cached": False,
            "depth": None,
            "model": None,
        },
    }

    candidates = local_result.get("morphology", {}).get("candidates", [])
    chosen = local_result.get("selected_candidate") or (candidates[0] if candidates else None)
    if primary:
        usage = primary.get("usage") or {}
        base.update(
            {
                "lemma": (chosen["lemma"] if chosen else primary.get("lemma") or selection),
                "lemma_diacritized": (
                    chosen["lemma_diacritized"]
                    if chosen
                    else primary.get("lemma_diacritized") or primary.get("arabic") or ""
                ),
                "root": (chosen.get("root") if chosen else primary.get("root")) or "",
                "part_of_speech": (
                    chosen.get("pos_zh")
                    if chosen
                    else POS_FALLBACK.get(primary.get("pos") or "", primary.get("pos") or "")
                )
                or "",
                "usage_notes": _string_list(usage.get("notes")),
                "collocations": _object_list(usage.get("collocations")),
                "examples": _object_list(usage.get("examples"), limit=2),
            }
        )
    elif chosen:
        base.update(
            {
                "lemma": chosen.get("lemma") or selection,
                "lemma_diacritized": chosen.get("lemma_diacritized") or "",
                "root": chosen.get("root") or "",
                "part_of_speech": chosen.get("pos_zh") or "",
            }
        )
    return base, local_result, primary, settings, configured


def lookup_local(
    selection: str,
    document_id: int | None = None,
    candidate_index: int | None = None,
) -> dict[str, Any]:
    """Return deterministic dictionary and morphology data without network I/O."""
    base, _local_result, _primary, _settings, _configured = _build_local_base(
        selection, document_id, candidate_index
    )
    return base


def lookup(
    selection: str,
    sentence: str = "",
    document_id: int | None = None,
    depth: str = "quick",
    candidate_index: int | None = None,
) -> dict[str, Any]:
    """Build a timestamped list of AI-assisted explanations for progressive UI."""
    depth = "deep" if depth == "deep" else "quick"
    selection = strip_selection(selection)
    sentence = strip_selection(sentence, limit=1000)
    base, local_result, primary, settings, configured = _build_local_base(
        selection, document_id, candidate_index
    )

    if not configured:
        return base

    model = (
        (settings["deep_model"] or settings["quick_model"])
        if depth == "deep"
        else settings["quick_model"]
    )
    cache_key = _cache_key(selection, sentence, model, depth, local_result)
    cached = _read_cache(cache_key)
    if cached:
        base.update(cached)
        base["ai"] = {
            "used": True,
            "configured": True,
            "error": None,
            "cached": True,
            "depth": depth,
            "model": model,
        }
        base["source_kind"] = "teacher_ai" if primary and primary["source_kind"] == "teacher" else "ai"
        base["source_label"] = _combined_source_label(primary, depth)
        return base

    try:
        system_prompt = _quick_system_prompt() if depth == "quick" else _system_prompt()
        request_settings = {**settings, "model": model}
        content = _call_openai_compatible(
            request_settings,
            [
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": _user_prompt(
                        selection,
                        sentence or selection,
                        local_result["kind"],
                        local_result,
                    ),
                },
            ],
            max_tokens=8192 if depth == "deep" else 4096,
            timeout=90.0 if depth == "deep" else 75.0,
        )
        payload = _extract_json(content)
        ai = (
            _normalize_quick_payload(payload)
            if depth == "quick"
            else _normalize_ai_payload(payload)
        )
        if not ai["meaning_zh"]:
            raise AIError("模型返回了 JSON，但没有给出有效释义。")
        if depth == "deep":
            lemma, lemma_diacritized, root = _select_authoritative_fields(
                ai, local_result
            )
        else:
            lemma = base["lemma"]
            lemma_diacritized = base["lemma_diacritized"]
            root = base["root"]
        cached_payload = {
            "context_meaning_zh": ai["meaning_zh"],
            "meaning_zh": ai["meaning_zh"] or base["meaning_zh"],
            "dictionary_zh": base["dictionary_zh"] or ai["dictionary_gloss_zh"],
            "general_meaning_source": (
                "local_dictionary"
                if base["dictionary_zh"]
                else "ai_general" if ai["dictionary_gloss_zh"] else ""
            ),
            "ai_lemma": ai["lemma"],
            "ai_lemma_diacritized": ai["lemma_diacritized"],
            "lemma": lemma or base["lemma"] or ai["lemma"],
            "lemma_diacritized": (
                lemma_diacritized or base["lemma_diacritized"] or ai["lemma_diacritized"]
            ),
            "root": root or base["root"] or ai["root"],
            "part_of_speech": (
                base["part_of_speech"] or ai["part_of_speech"] or ""
            ),
            "usage_notes": ai["usage_notes"] or base["usage_notes"],
            "collocations": ai["collocations"] if depth == "deep" else base["collocations"],
            "examples": ai["examples"] or base["examples"],
            "sentence_translation": ai["sentence_translation"],
            "grammar_note": ai["grammar_note"],
            "confidence": ai["confidence"],
            "caveats": ai["caveats"],
        }
        _write_cache(cache_key, cached_payload)
        base.update(cached_payload)
        base["ai"] = {
            "used": True,
            "configured": True,
            "error": None,
            "cached": False,
            "depth": depth,
            "model": model,
        }
        base["source_kind"] = "teacher_ai" if primary and primary["source_kind"] == "teacher" else "ai"
        base["source_label"] = _combined_source_label(primary, depth)
    except AIError as exc:
        base["ai"]["error"] = str(exc)
    return base


def _combined_source_label(
    primary: dict[str, Any] | None,
    depth: str = "quick",
) -> str:
    suffix = "AI 快速讲解" if depth == "quick" else "AI 深入讲解"
    if not primary:
        return suffix
    label = primary.get("source_label") or (
        "老师词表" if primary.get("source_kind") == "teacher" else "内置示范词库"
    )
    return f"{label} + {suffix}"


POS_FALLBACK = {
    "noun": "名词",
    "verb": "动词",
    "adj": "形容词",
    "adv": "副词",
    "prep": "介词",
    "conj": "连词",
    "pron": "代词",
    "part": "虚词",
    "num": "数词",
}

