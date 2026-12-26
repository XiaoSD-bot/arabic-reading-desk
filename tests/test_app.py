from __future__ import annotations

import io
import json
import os
import tempfile
from pathlib import Path

import pytest
from docx import Document


TEST_DB = Path(tempfile.mkdtemp(prefix="nur_test_")) / "test.db"
os.environ["NUR_DB_PATH"] = str(TEST_DB)

from app import create_app  # noqa: E402
import nur.ai as ai_module  # noqa: E402
from nur.ai import AIError, _completion_content  # noqa: E402
from nur.language import enrich_highlights_with_morphology  # noqa: E402
import nur.updater as updater  # noqa: E402
from nur.documents import import_document  # noqa: E402
from nur.slides import AffineTransform, Box  # noqa: E402


@pytest.fixture()
def client():
    app = create_app({"TESTING": True})
    with app.test_client() as test_client:
        yield test_client


def test_demo_document_and_local_lookup(client):
    documents = client.get("/api/documents").get_json()
    assert documents["ok"] is True
    assert documents["stats"]["documents"] >= 1
    demo = next(item for item in documents["documents"] if item["is_demo"])

    response = client.post(
        "/api/lookup",
        json={
            "selection": "الطَّالِبُ",
            "sentence": "يَقْرَأُ الطَّالِبُ كِتَابًا جَدِيدًا فِي الْمَكْتَبَةِ.",
            "document_id": demo["id"],
        },
    )
    assert response.status_code == 200
    result = response.get_json()["result"]
    assert result["kind"] == "word"
    assert result["meaning_zh"] == "学生；求学者"
    assert result["lemma"] == "طالِب"
    assert result["root"] == "ط ل ب"
    assert result["source_kind"] == "builtin"
    assert result["morphology"]["available"] is True

    first = client.post(
        "/api/lookup",
        json={"selection": "عَلَم", "document_id": demo["id"], "candidate_index": 0},
    ).get_json()["result"]
    second = client.post(
        "/api/lookup",
        json={"selection": "عَلَم", "document_id": demo["id"], "candidate_index": 1},
    ).get_json()["result"]
    assert first["selected_candidate_index"] == 0
    assert second["selected_candidate_index"] == 1
    assert first["lemma"] != second["lemma"]
    assert second["lemma_diacritized"] == "عَلِم"
    assert second["part_of_speech"] == "动词"

    remembered = client.post(
        "/api/morphology/override",
        json={
            "selection": "عَلَم",
            "document_id": demo["id"],
            "candidate_index": 1,
        },
    ).get_json()["result"]
    assert remembered["selected_candidate_index"] == 1
    assert remembered["override_applied"] is True
    reopened = client.post(
        "/api/lookup",
        json={"selection": "عَلَم", "document_id": demo["id"]},
    ).get_json()["result"]
    assert reopened["selected_candidate_index"] == 1
    assert reopened["lemma_diacritized"] == "عَلِم"
    assert reopened["override_applied"] is True


def test_docx_import_extracts_teacher_glossary(client):
    document = Document()
    document.add_heading("درس القراءة", level=1)
    document.add_paragraph("يقرأ الطالب كتابا في المكتبة.")
    table = document.add_table(rows=3, cols=3)
    values = [
        ("序号", "中文", "阿拉伯语"),
        ("1", "新闻的；消息类的", "الإخبارية"),
        ("2", "根源；根基", "جذور"),
    ]
    for row_index, row_values in enumerate(values):
        for column_index, value in enumerate(row_values):
            table.cell(row_index, column_index).text = value
    buffer = io.BytesIO()
    document.save(buffer)
    buffer.seek(0)
    response = client.post(
        "/api/documents",
        data={"file": (buffer, "课堂_第1课.docx")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 201
    imported = response.get_json()["document"]
    assert imported["title"] == "课堂_第1课"
    assert imported["glossary_count"] == 2
    assert imported["word_count"] >= 5

    detail = client.get(f"/api/documents/{imported['id']}").get_json()["document"]
    assert "الإخبارية" in detail["html"]
    assert "source-table is-glossary" in detail["html"]

    lookup = client.post(
        "/api/lookup",
        json={
            "selection": "الإخبارية",
            "sentence": "الإخبارية",
            "document_id": imported["id"],
        },
    ).get_json()["result"]
    assert lookup["source_kind"] == "teacher"
    assert lookup["meaning_zh"] == "新闻的；消息类的"
    assert "老师词表" in lookup["source_label"]

    renamed = client.patch(
        f"/api/documents/{imported['id']}/title",
        json={"title": "报刊阅读 · 第一周"},
    )
    assert renamed.status_code == 200
    assert renamed.get_json()["title"] == "报刊阅读 · 第一周"
    listing = client.get("/api/documents").get_json()["documents"]
    assert next(item for item in listing if item["id"] == imported["id"])["title"] == "报刊阅读 · 第一周"
    renamed_lookup = client.post(
        "/api/lookup",
        json={"selection": "الإخبارية", "document_id": imported["id"]},
    ).get_json()["result"]
    assert "报刊阅读 · 第一周" in renamed_lookup["source_label"]


def test_vocabulary_and_review_lifecycle(client):
    created = client.post(
        "/api/vocabulary",
        json={
            "selected": "الطَّالِبُ",
            "lemma": "طالِب",
            "lemma_diacritized": "طالِب",
            "root": "ط ل ب",
            "part_of_speech": "名词",
            "meaning_zh": "学生；求学者",
            "document_id": 1,
            "sentence": "يَقْرَأُ الطَّالِبُ كِتَابًا.",
            "usage": {"notes": ["复数为 طُلَّاب。"], "collocations": [], "examples": []},
        },
    )
    assert created.status_code == 201
    vocab_id = created.get_json()["id"]

    listing = client.get("/api/vocabulary").get_json()
    assert listing["stats"]["total"] == 1
    assert listing["stats"]["due"] == 1
    item = listing["items"][0]
    assert item["source_sentence"].startswith("يَقْرَأُ")
    assert item["usage"]["notes"] == ["复数为 طُلَّاب。"]
    document_detail = client.get("/api/documents/1").get_json()
    highlight = next(
        entry for entry in document_detail["highlights"] if entry["vocab_id"] == vocab_id
    )
    assert highlight["selected_form"] == "الطَّالِبُ"
    assert highlight["meaning_zh"] == "学生；求学者"

    second_document = client.post(
        "/api/documents",
        data={
            "file": (
                io.BytesIO("يَقْرَأُ الطَّالِبُ كِتَابًا جَدِيدًا.".encode("utf-8")),
                "第二份阅读.txt",
            )
        },
        content_type="multipart/form-data",
    ).get_json()["document"]
    assert client.get(f"/api/documents/{second_document['id']}").get_json()["highlights"] == []

    queue = client.get("/api/review/queue").get_json()
    assert queue["due_count"] == 1
    assert queue["items"][0]["id"] == vocab_id

    reviewed = client.post(f"/api/review/{vocab_id}", json={"rating": "good"})
    assert reviewed.status_code == 200
    result = reviewed.get_json()["result"]
    assert result["interval_days"] == 1
    assert result["status"] == "learning"

    after = client.get("/api/vocabulary").get_json()
    assert after["stats"]["due"] == 0
    assert after["items"][0]["reps"] == 1

    deleted = client.delete(f"/api/vocabulary/{vocab_id}")
    assert deleted.status_code == 200
    assert client.get("/api/vocabulary").get_json()["stats"]["total"] == 0
    assert client.get("/api/documents/1").get_json()["highlights"] == []


def test_unconfigured_ai_returns_honest_local_result(client):
    client.post(
        "/api/settings/ai",
        json={"base_url": "", "model": "", "api_key": "", "clear_key": True},
    )
    result = client.post(
        "/api/lookup",
        json={"selection": "مُحَاضَرَة", "sentence": "حَضَرْتُ الْمُحَاضَرَةَ."},
    ).get_json()["result"]
    assert result["ai"]["configured"] is False
    assert result["ai"]["used"] is False
    assert result["meaning_zh"] == ""
    assert result["source_kind"] == "morphology"


def test_configured_ai_is_structured_and_cached(client, monkeypatch):
    client.post(
        "/api/settings/ai",
        json={
            "base_url": "https://example.invalid/v1",
            "quick_model": "test-quick",
            "deep_model": "test-deep",
            "api_key": "test-key",
        },
    )
    calls = []

    def fake_call(_settings, _messages, **_kwargs):
        is_quick = "快速阿语查词器" in _messages[0]["content"]
        calls.append("quick" if is_quick else "deep")
        if is_quick:
            return json.dumps(
                {
                    "dictionary_gloss_zh": "知识；学问",
                    "meaning_zh": "本句指“知识”，强调通过学习获得的认识。",
                    "usage_note": "常与 طَلَب 搭配，表示求学。",
                    "example_arabic": "الْعِلْمُ نُورٌ.",
                    "example_zh": "知识是光。",
                    "confidence": "high",
                },
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "dictionary_gloss_zh": "知识；学问",
                "meaning_zh": "本句指“知识”，强调通过学习获得的认识。",
                "lemma": "عِلْم",
                "lemma_diacritized": "عِلْم",
                "root": "ع ل م",
                "part_of_speech": "名词",
                "usage_notes": ["عِلْم 的复数是 عُلُوم，常指各门学科。"],
                "collocations": [{"arabic": "طَلَبُ الْعِلْمِ", "chinese": "求学"}],
                "examples": [{"arabic": "الْعِلْمُ نُورٌ.", "chinese": "知识是光。"}],
                "sentence_translation": "知识是光。",
                "grammar_note": "عِلْم 在此作主格名词。",
                "confidence": "high",
                "caveats": [],
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr(ai_module, "_call_openai_compatible", fake_call)
    local = client.post(
        "/api/lookup",
        json={
            "selection": "الْعِلْمُ",
            "sentence": "الْعِلْمُ نُورٌ.",
            "document_id": 1,
        },
    ).get_json()["result"]
    assert local["ai"]["configured"] is True
    assert local["ai"]["used"] is False
    assert local["meaning_zh"] == "知识；科学；学科"
    assert calls == []

    first = client.post(
        "/api/explain",
        json={
            "selection": "الْعِلْمُ",
            "sentence": "الْعِلْمُ نُورٌ.",
            "document_id": 1,
            "depth": "quick",
        },
    ).get_json()["result"]
    assert first["ai"]["used"] is True
    assert first["ai"]["cached"] is False
    assert first["ai"]["depth"] == "quick"
    assert first["ai"]["model"] == "test-quick"
    assert first["meaning_zh"].startswith("本句指")
    assert first["dictionary_zh"] == "知识；科学；学科"
    assert first["general_meaning_source"] == "local_dictionary"
    assert first["lemma"] == "عِلْم"
    assert first["root"] == "ع ل م"
    assert first["usage_notes"] == ["常与 طَلَب 搭配，表示求学。"]
    assert len(first["examples"]) == 1
    assert first["source_kind"] == "ai"

    second = client.post(
        "/api/explain",
        json={
            "selection": "الْعِلْمُ",
            "sentence": "الْعِلْمُ نُورٌ.",
            "document_id": 1,
            "depth": "quick",
        },
    ).get_json()["result"]
    assert second["ai"]["cached"] is True
    assert calls == ["quick"]

    deep = client.post(
        "/api/explain",
        json={
            "selection": "الْعِلْمُ",
            "sentence": "الْعِلْمُ نُورٌ.",
            "document_id": 1,
            "depth": "deep",
        },
    ).get_json()["result"]
    assert deep["ai"]["depth"] == "deep"
    assert deep["ai"]["model"] == "test-deep"
    assert deep["usage_notes"] == ["عِلْم 的复数是 عُلُوم，常指各门学科。"]
    assert deep["grammar_note"] == "عِلْم 在此作主格名词。"
    assert calls == ["quick", "deep"]

    unlisted = client.post(
        "/api/explain",
        json={
            "selection": "مُحَاضَرَة",
            "sentence": "حَضَرْتُ الْمُحَاضَرَةَ.",
            "document_id": 1,
            "depth": "quick",
        },
    ).get_json()["result"]
    assert unlisted["dictionary_zh"] == "知识；学问"
    assert unlisted["general_meaning_source"] == "ai_general"
    assert unlisted["meaning_zh"].startswith("本句指")
    assert unlisted["ai"]["depth"] == "quick"
    assert calls == ["quick", "deep", "quick"]

    client.post(
        "/api/settings/ai",
        json={"base_url": "", "model": "", "api_key": "", "clear_key": True},
    )


def test_reasoning_model_response_shapes_are_handled():
    complete = {
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"content": '{"meaning_zh":"知识"}', "reasoning_content": "..."},
            }
        ]
    }
    assert _completion_content(complete) == '{"meaning_zh":"知识"}'

    typed_parts = {
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"content": [{"type": "text", "text": '{"meaning_zh":"光"}'}]},
            }
        ]
    }
    assert _completion_content(typed_parts) == '{"meaning_zh":"光"}'

    reasoning_only = {
        "choices": [
            {
                "finish_reason": "length",
                "message": {"content": "", "reasoning_content": "still thinking"},
            }
        ]
    }
    with pytest.raises(AIError, match="输出预算"):
        _completion_content(reasoning_only)

    truncated = {
        "choices": [
            {
                "finish_reason": "length",
                "message": {"content": '{"meaning_zh":"未完成'},
            }
        ]
    }
    with pytest.raises(AIError, match="长度上限"):
        _completion_content(truncated)


def test_highlights_follow_camel_lemma_for_inflected_forms():
    items = [
        {"id": 1, "lemma": "راهَن", "lemma_diacritized": "راهَن"},
        {"id": 2, "lemma": "عَوَّل", "lemma_diacritized": "عَوَّل"},
        {"id": 3, "lemma": "أَوْلَوِيّات", "lemma_diacritized": "أَوْلَوِيّات"},
        {"id": 4, "lemma": "تَدْمِير", "lemma_diacritized": "تَدْمِير"},
    ]
    enriched = enrich_highlights_with_morphology(
        "تراهن تعوّل أولوياتها وتدمير",
        items,
    )
    by_id = {item["id"]: set(item["extra_token_norms"]) for item in enriched}
    assert "تراهن" in by_id[1]
    assert "تعول" in by_id[2]
    assert "اولوياتها" in by_id[3]
    assert "وتدمير" in by_id[4]


def test_update_check_compares_versions_and_selects_installer(client, monkeypatch):
    assert updater.is_newer_version("1.1.1", "1.1.0") is True
    assert updater.is_newer_version("1.1.0", "1.1.1") is False
    monkeypatch.setattr(updater, "current_version", lambda: "1.1.0")
    monkeypatch.setattr(
        updater,
        "_fetch_latest_release",
        lambda: {
            "tag_name": "v1.1.1",
            "name": "v1.1.1 · 阿语阅读台",
            "body": "修复高亮与增加更新检查",
            "html_url": "https://example.invalid/releases/v1.1.1",
            "published_at": "2026-12-23T08:00:00Z",
            "assets": [
                {
                    "name": "ArabicReadingDesk-v1.1.1-win64-Setup.exe",
                    "size": 123456,
                    "browser_download_url": "https://example.invalid/setup.exe",
                }
            ],
        },
    )
    result = client.get("/api/update/check?force=1").get_json()
    assert result["status"] == "update_available"
    assert result["current_version"] == "1.1.0"
    assert result["latest_version"] == "1.1.1"
    assert result["asset"]["download_url"] == "https://example.invalid/setup.exe"
    assert result["asset"]["size"] == 123456


def test_digital_pdf_import_preserves_selectable_arabic(tmp_path):
    import fitz

    pdf_path = tmp_path / "数字版阿语阅读.pdf"
    document = fitz.open()
    page = document.new_page()
    page.insert_htmlbox(
        fitz.Rect(50, 50, 550, 180),
        '<div dir="rtl" style="font-size:18px">يقرأ الطالب كتابا جديدا في المكتبة.</div>',
    )
    document.save(pdf_path)
    document.close()

    imported = import_document(pdf_path)
    assert imported.source_type == "pdf"
    assert imported.title == "数字版阿语阅读"
    assert "الطالب" in imported.plain_text
    assert 'class="pdf-word"' in imported.html
    assert "data:image/jpeg;base64," in imported.html
    assert imported.word_count >= 6


def test_pptx_import_reads_text_tables_and_notes(tmp_path):
    from pptx import Presentation
    from pptx.util import Inches, Pt

    pptx_path = tmp_path / "阿语翻译练习.pptx"
    presentation = Presentation()
    presentation.slide_width = Inches(13.333)
    presentation.slide_height = Inches(7.5)
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    box = slide.shapes.add_textbox(Inches(0.8), Inches(0.8), Inches(11), Inches(1.2))
    box.text_frame.text = "يقرأ الطالب كتابا جديدا.\vثم يكتب ملاحظاته."
    box.text_frame.paragraphs[0].runs[0].font.size = Pt(24)
    table = slide.shapes.add_table(2, 2, Inches(1), Inches(3), Inches(7), Inches(1.4)).table
    table.cell(0, 0).text = "الكلمة"
    table.cell(0, 1).text = "المعنى"
    table.cell(1, 0).text = "كتاب"
    table.cell(1, 1).text = "书"
    slide.notes_slide.notes_text_frame.text = "مراجعة المفردات"
    presentation.save(pptx_path)

    imported = import_document(pptx_path)
    assert imported.source_type == "pptx"
    assert imported.title == "阿语翻译练习"
    assert "الطالب" in imported.plain_text
    assert "مراجعة المفردات" in imported.plain_text
    assert "pptx-text-box" in imported.html
    assert "<br>" in imported.html
    assert "pptx-table-box" in imported.html
    assert "pptx-notes" in imported.html


def test_pptx_group_coordinate_transform_restores_child_position():
    transform = AffineTransform().child_transform(
        offset_x=323850,
        offset_y=404813,
        extent_x=8569325,
        extent_y=5832475,
        child_offset_x=1134,
        child_offset_y=1272,
        child_extent_x=4606,
        child_extent_y=2447,
    )
    restored = transform.apply(Box(left=2753, top=1272, width=864, height=288))
    assert 3_000_000 < restored.left < 3_500_000
    assert 400_000 < restored.top < 500_000
    assert restored.width > 1_000_000
    assert restored.height > 500_000

