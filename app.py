from __future__ import annotations

import os
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import webbrowser
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

if getattr(sys, "frozen", False):
    resource_root = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    bundled_camel_data = resource_root / "camel_tools_data"
    if bundled_camel_data.is_dir():
        os.environ.setdefault("CAMELTOOLS_DATA", str(bundled_camel_data))
    if sys.stdout is None or sys.stderr is None:
        packaged_data = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
        log_directory = packaged_data / "ArabicReadingDesk" / "logs"
        log_directory.mkdir(parents=True, exist_ok=True)
        log_stream = open(
            log_directory / "app.log",
            "a",
            encoding="utf-8",
            buffering=1,
        )
        if sys.stdout is None:
            sys.stdout = log_stream
        if sys.stderr is None:
            sys.stderr = log_stream

from flask import Flask, jsonify, render_template, request
from werkzeug.exceptions import RequestEntityTooLarge

from nur.ai import (
    AIError,
    get_ai_settings,
    lookup,
    lookup_local,
    public_ai_settings,
    save_ai_settings,
    test_ai_connection,
)
from nur.db import PROJECT_ROOT, connect, init_db, utc_now
from nur.documents import import_document, save_document
from nur.language import (
    analyzer_status,
    enrich_highlights_with_morphology,
    save_morphology_override,
)
from nur.review import (
    add_vocabulary,
    delete_vocabulary,
    list_vocabulary,
    review_queue,
    submit_review,
)
from nur.updater import UpdateError, check_for_update, current_version


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.update(
        MAX_CONTENT_LENGTH=25 * 1024 * 1024,
        JSON_AS_ASCII=False,
    )
    app.json.ensure_ascii = False
    if test_config:
        app.config.update(test_config)
    init_db()

    def error(message: str, status: int = 400, **extra):
        return jsonify({"ok": False, "error": message, **extra}), status

    @app.after_request
    def add_headers(response):
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/api/status")
    def status():
        return jsonify(
            {
                "ok": True,
                "version": current_version(),
                "analyzer": analyzer_status(),
                "ai": public_ai_settings(),
            }
        )

    @app.get("/api/update/check")
    def update_check():
        force = request.args.get("force", "").lower() in {"1", "true", "yes"}
        try:
            result = check_for_update(force=force)
        except UpdateError as exc:
            return jsonify(
                {
                    "ok": True,
                    "status": "error",
                    "current_version": current_version(),
                    "latest_version": None,
                    "message": str(exc),
                }
            )
        return jsonify({"ok": True, **result})

    @app.get("/api/documents")
    def documents():
        conn = connect()
        try:
            rows = conn.execute(
                """
                SELECT id, title, filename, source_type, word_count, glossary_count,
                       is_demo, progress, created_at, last_opened_at
                FROM documents ORDER BY is_demo DESC, last_opened_at DESC, id DESC
                """
            ).fetchall()
            counts = conn.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM documents) AS documents,
                    (SELECT COUNT(*) FROM vocabulary) AS vocabulary,
                    (
                        SELECT COUNT(*) FROM vocabulary
                        WHERE due_at <= ?
                    ) AS due
                """,
                (utc_now(),),
            ).fetchone()
        finally:
            conn.close()
        return jsonify(
            {
                "ok": True,
                "documents": [dict(row) for row in rows],
                "stats": dict(counts),
            }
        )

    @app.get("/api/documents/<int:document_id>")
    def document_detail(document_id: int):
        conn = connect()
        try:
            row = conn.execute(
                "SELECT * FROM documents WHERE id = ?", (document_id,)
            ).fetchone()
            if not row:
                return error("没有找到这份文稿。", 404)
            conn.execute(
                "UPDATE documents SET last_opened_at = ? WHERE id = ?",
                (utc_now(), document_id),
            )
            highlights = conn.execute(
                """
                SELECT
                    v.id AS vocab_id,
                    COALESCE(
                        (
                            SELECT e.selected_form
                            FROM encounters e
                            WHERE e.vocab_id = v.id AND e.document_id = ?
                            ORDER BY e.id DESC LIMIT 1
                        ),
                        v.lemma
                    ) AS selected_form,
                    v.lemma,
                    v.lemma_diacritized,
                    v.meaning_zh,
                    v.status
                FROM vocabulary v
                WHERE EXISTS (
                    SELECT 1 FROM encounters e
                    WHERE e.vocab_id = v.id AND e.document_id = ?
                )
                ORDER BY v.id
                """,
                (document_id, document_id),
            ).fetchall()
            conn.commit()
        finally:
            conn.close()
        highlight_items = enrich_highlights_with_morphology(
            row["plain_text"],
            [dict(item) for item in highlights],
        )
        return jsonify(
            {
                "ok": True,
                "document": dict(row),
                "highlights": highlight_items,
            }
        )

    @app.patch("/api/documents/<int:document_id>/progress")
    def update_progress(document_id: int):
        payload = request.get_json(silent=True) or {}
        try:
            progress = min(1.0, max(0.0, float(payload.get("progress", 0))))
        except (TypeError, ValueError):
            return error("阅读进度格式不正确。")
        conn = connect()
        try:
            cursor = conn.execute(
                "UPDATE documents SET progress = ? WHERE id = ?",
                (progress, document_id),
            )
            conn.commit()
        finally:
            conn.close()
        if not cursor.rowcount:
            return error("没有找到这份文稿。", 404)
        return jsonify({"ok": True, "progress": progress})

    @app.patch("/api/documents/<int:document_id>/title")
    def rename_document(document_id: int):
        payload = request.get_json(silent=True) or {}
        title = " ".join(str(payload.get("title") or "").split())
        if not title:
            return error("文稿名称不能为空。")
        if len(title) > 120:
            return error("文稿名称请控制在 120 个字符以内。")
        conn = connect()
        try:
            row = conn.execute(
                "SELECT title FROM documents WHERE id = ?", (document_id,)
            ).fetchone()
            if not row:
                return error("没有找到这份文稿。", 404)
            conn.execute(
                "UPDATE documents SET title = ? WHERE id = ?",
                (title, document_id),
            )
            conn.execute(
                """
                UPDATE lexicon_entries
                SET source_label = ?, updated_at = ?
                WHERE document_id = ? AND source_kind = 'teacher'
                """,
                (f"老师词表 · {title}", utc_now(), document_id),
            )
            conn.commit()
        finally:
            conn.close()
        return jsonify({"ok": True, "title": title})

    @app.post("/api/documents")
    def upload_document():
        if "file" not in request.files:
            return error("请选择一份 Word 或文本文件。")
        upload = request.files["file"]
        original_name = Path(upload.filename or "").name
        if not original_name:
            return error("文件名不能为空。")
        suffix = Path(original_name).suffix.lower()
        if suffix not in {".docx", ".pdf", ".ppt", ".pptx", ".png", ".jpg", ".jpeg", ".txt", ".md"}:
            return error("当前支持 .docx、.pdf、.ppt、.pptx、图片和文本；旧版 .doc 请先另存为 .docx。")
        temp_dir = Path(tempfile.mkdtemp(prefix="nur_import_"))
        temp_path = temp_dir / f"upload{suffix}"
        try:
            upload.save(temp_path)
            imported = import_document(temp_path)
            imported.filename = original_name
            imported.title = Path(original_name).stem.strip() or imported.title
            document_id = save_document(imported)
        except ValueError as exc:
            return error(str(exc))
        except Exception as exc:
            return error(f"这份文稿暂时无法读取：{type(exc).__name__}: {exc}", 422)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)
        conn = connect()
        try:
            row = conn.execute(
                """
                SELECT id, title, filename, source_type, word_count, glossary_count,
                       is_demo, progress, created_at, last_opened_at
                FROM documents WHERE id = ?
                """,
                (document_id,),
            ).fetchone()
        finally:
            conn.close()
        return jsonify({"ok": True, "document": dict(row)}), 201

    @app.delete("/api/documents/<int:document_id>")
    def remove_document(document_id: int):
        conn = connect()
        try:
            row = conn.execute(
                "SELECT is_demo FROM documents WHERE id = ?", (document_id,)
            ).fetchone()
            if not row:
                return error("没有找到这份文稿。", 404)
            if row["is_demo"]:
                return error("示范文稿不能删除。")
            conn.execute("DELETE FROM documents WHERE id = ?", (document_id,))
            conn.commit()
        finally:
            conn.close()
        return jsonify({"ok": True})

    @app.post("/api/lookup")
    def lookup_word():
        payload = request.get_json(silent=True) or {}
        selection = str(payload.get("selection") or "").strip()
        if not selection:
            return error("请先在原文中选择阿拉伯语词语或句子。")
        document_id = payload.get("document_id")
        try:
            document_id = int(document_id) if document_id else None
        except (TypeError, ValueError):
            document_id = None
        candidate_index = payload.get("candidate_index")
        if candidate_index is not None:
            try:
                candidate_index = int(candidate_index)
            except (TypeError, ValueError):
                candidate_index = 0
        result = lookup_local(selection, document_id, candidate_index)
        return jsonify({"ok": True, "result": result})

    @app.post("/api/morphology/override")
    def remember_morphology():
        payload = request.get_json(silent=True) or {}
        selection = str(payload.get("selection") or "").strip()
        if not selection:
            return error("缺少要纠正的词语。")
        document_id = payload.get("document_id")
        try:
            document_id = int(document_id) if document_id else None
        except (TypeError, ValueError):
            document_id = None
        try:
            saved = save_morphology_override(selection, payload.get("candidate_index"))
            result = lookup_local(selection, document_id)
        except ValueError as exc:
            return error(str(exc))
        return jsonify({"ok": True, "saved": saved, "result": result})

    @app.post("/api/explain")
    def explain_word():
        payload = request.get_json(silent=True) or {}
        selection = str(payload.get("selection") or "").strip()
        if not selection:
            return error("请先在原文中选择阿拉伯语词语或句子。")
        document_id = payload.get("document_id")
        try:
            document_id = int(document_id) if document_id else None
        except (TypeError, ValueError):
            document_id = None
        depth = "deep" if payload.get("depth") == "deep" else "quick"
        candidate_index = payload.get("candidate_index")
        if candidate_index is not None:
            try:
                candidate_index = int(candidate_index)
            except (TypeError, ValueError):
                candidate_index = 0
        result = lookup(
            selection,
            str(payload.get("sentence") or ""),
            document_id,
            depth=depth,
            candidate_index=candidate_index,
        )
        return jsonify({"ok": True, "result": result})

    @app.get("/api/vocabulary")
    def vocabulary():
        search = request.args.get("search", "")
        status_filter = request.args.get("status", "all")
        return jsonify({"ok": True, **list_vocabulary(search, status_filter)})

    @app.post("/api/vocabulary")
    def create_vocabulary():
        payload = request.get_json(silent=True) or {}
        try:
            result = add_vocabulary(payload)
        except ValueError as exc:
            return error(str(exc))
        return jsonify({"ok": True, **result}), 201

    @app.delete("/api/vocabulary/<int:vocab_id>")
    def remove_vocabulary(vocab_id: int):
        delete_vocabulary(vocab_id)
        return jsonify({"ok": True})

    @app.get("/api/review/queue")
    def review_queue_view():
        return jsonify({"ok": True, **review_queue()})

    @app.post("/api/review/<int:vocab_id>")
    def review_result(vocab_id: int):
        payload = request.get_json(silent=True) or {}
        try:
            result = submit_review(vocab_id, str(payload.get("rating") or ""))
        except ValueError as exc:
            return error(str(exc))
        return jsonify({"ok": True, "result": result})

    @app.get("/api/settings/ai")
    def ai_settings():
        return jsonify({"ok": True, "settings": public_ai_settings()})

    @app.post("/api/settings/ai")
    def update_ai_settings():
        payload = request.get_json(silent=True) or {}
        return jsonify({"ok": True, "settings": save_ai_settings(payload)})

    @app.post("/api/settings/ai/test")
    def test_ai():
        try:
            return jsonify({"ok": True, **test_ai_connection()})
        except AIError as exc:
            return error(str(exc), 502)

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(_exc):
        return error("文件超过 25 MB。第一版建议一次导入一篇文稿。", 413)

    @app.errorhandler(404)
    def not_found(_exc):
        if request.path.startswith("/api/"):
            return error("接口不存在。", 404)
        return render_template("index.html")

    @app.errorhandler(500)
    def server_error(exc):
        if request.path.startswith("/api/"):
            return error(f"应用内部错误：{type(exc).__name__}", 500)
        raise exc

    return app


app = create_app()


def _open_app_window(url: str) -> None:
    browser_candidates = [
        Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("PROGRAMFILES", "")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("PROGRAMFILES", "")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
    ]
    for candidate in browser_candidates:
        if candidate.is_file():
            try:
                subprocess.Popen(
                    [
                        str(candidate),
                        f"--app={url}",
                        "--window-size=1480,940",
                        "--disable-features=Translate",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return
            except OSError:
                continue
    webbrowser.open(url)


def _existing_nur_is_running(url: str) -> bool:
    try:
        with urlopen(f"{url}/api/status", timeout=0.8) as response:
            data = json.loads(response.read().decode("utf-8"))
            return bool(data.get("ok") and "analyzer" in data)
    except (URLError, OSError, ValueError, json.JSONDecodeError):
        return False


if __name__ == "__main__":
    host = os.environ.get("NUR_HOST", "127.0.0.1")
    port = int(os.environ.get("NUR_PORT", "7860"))
    url = f"http://{host}:{port}"
    browser_disabled = os.environ.get("NUR_NO_BROWSER", "").lower() in {"1", "true", "yes"}
    if _existing_nur_is_running(url):
        print("Arabic Reader is already running. Opening its window.")
        if not browser_disabled:
            _open_app_window(url)
        raise SystemExit(0)
    if not browser_disabled:
        threading.Thread(target=lambda: (time.sleep(0.8), _open_app_window(url)), daemon=True).start()
    app.run(host=host, port=port, debug=False, threaded=True, use_reloader=False)

