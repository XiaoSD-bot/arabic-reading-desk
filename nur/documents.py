from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Any, Iterable

from docx import Document as open_docx
from docx.document import Document as DocxDocument
from docx.table import Table
from docx.text.paragraph import Paragraph
from docx.text.hyperlink import Hyperlink
from docx.oxml.ns import qn

from .db import connect, normalize_key, utc_now


ARABIC_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]+")
CJK_RE = re.compile(r"[\u3400-\u9fff]")
ARABIC_WORD_RE = re.compile(
    r"[\u0621-\u063a\u0641-\u064a\u0660-\u0669\u066e-\u06d3\u064b-\u065f\u0670\u0640\u06d6-\u06ed]+"
)


@dataclass
class ImportedDocument:
    title: str
    filename: str
    source_type: str
    html: str
    plain_text: str
    word_count: int
    glossary: list[dict[str, str]]


def _contains_arabic(text: str) -> bool:
    return bool(ARABIC_RE.search(text or ""))


def _contains_cjk(text: str) -> bool:
    return bool(CJK_RE.search(text or ""))


def _direction(text: str) -> str:
    return "rtl" if _contains_arabic(text) else "ltr"


def _has_bidi(element: Any) -> bool:
    properties = getattr(element, "pPr", None)
    return properties is not None and properties.find(qn("w:bidi")) is not None


def _paragraph_tag(paragraph: Paragraph) -> str:
    style = (paragraph.style.name if paragraph.style else "").lower()
    if style == "title":
        return "h1"
    if style.startswith("heading"):
        match = re.search(r"(\d)", style)
        level = min(max(int(match.group(1)) if match else 2, 1), 4)
        return f"h{level}"
    if "subtitle" in style:
        return "h2"
    if "quote" in style:
        return "blockquote"
    return "p"


def _run_html(run: Any) -> str:
    text = run.text or ""
    if not text:
        return ""
    rendered = escape(text).replace("\n", "<br>").replace("\t", "&emsp;")
    classes: list[str] = []
    styles: list[str] = []
    if run.bold:
        classes.append("is-bold")
    if run.italic:
        classes.append("is-italic")
    if run.underline:
        classes.append("is-underlined")
    if run.font.strike:
        classes.append("is-struck")
    if run.font.highlight_color:
        classes.append("is-marked")
    size = getattr(run.font, "size", None)
    if size and size.pt:
        # The source size is kept as a ratio, while the reading surface stays comfortable.
        styles.append(f"--source-size:{size.pt:.1f}pt")
    if styles:
        return f'<span class="{" ".join(classes)}" style="{";".join(styles)}">{rendered}</span>'
    if classes:
        return f'<span class="{" ".join(classes)}">{rendered}</span>'
    return rendered


def _paragraph_html(paragraph: Paragraph, *, in_table: bool = False) -> str:
    text = paragraph.text.strip()
    if not text:
        return ""
    tag = "p" if in_table else _paragraph_tag(paragraph)
    direction = "rtl" if _has_bidi(paragraph._p) or _contains_arabic(text) else "ltr"
    classes = ["source-paragraph"]
    if paragraph.alignment is not None:
        classes.append(f"align-{str(paragraph.alignment).split('.')[-1].split(' ')[0].lower()}")
    p_pr = paragraph._p.pPr
    if p_pr is not None and p_pr.numPr is not None:
        classes.append("source-list-item")
    inline_parts: list[str] = []
    for item in paragraph.iter_inner_content():
        if isinstance(item, Hyperlink):
            linked = "".join(_run_html(run) for run in item.runs)
            inline_parts.append(f'<span class="source-link">{linked}</span>')
        else:
            inline_parts.append(_run_html(item))
    inline = "".join(inline_parts)
    if not inline.strip():
        inline = escape(paragraph.text)
    language = "ar" if _contains_arabic(text) else "zh-CN"
    return (
        f'<{tag} class="{" ".join(classes)}" dir="{direction}" lang="{language}">'
        f"{inline}</{tag}>"
    )


def _cell_html(cell: Any) -> str:
    pieces = [_paragraph_html(p, in_table=True) for p in cell.paragraphs]
    content = "".join(piece for piece in pieces if piece)
    if not content:
        content = '<p class="source-paragraph"></p>'
    direction = _direction(cell.text)
    return f'<td dir="{direction}">{content}</td>'


def _table_html(table: Table, *, glossary: bool = False) -> str:
    rows: list[str] = []
    for row_index, row in enumerate(table.rows):
        cells: list[str] = []
        seen_cells: set[int] = set()
        for cell in row.cells:
            # python-docx repeats merged cells; render each underlying cell once.
            identity = id(cell._tc)
            if identity in seen_cells:
                continue
            seen_cells.add(identity)
            cells.append(_cell_html(cell))
        row_tag = "th" if row_index == 0 and glossary is False else "td"
        if row_tag == "th":
            rendered_cells = []
            for cell in row.cells:
                rendered_cells.append(
                    f'<th dir="{_direction(cell.text)}">{escape(cell.text)}</th>'
                )
            cells = rendered_cells
        rows.append(f'<tr>{"".join(cells)}</tr>')
    class_name = "source-table is-glossary" if glossary else "source-table"
    return (
        f'<div class="source-table-wrap"><table class="{class_name}">'
        f'<tbody>{"".join(rows)}</tbody></table></div>'
    )


def _looks_like_glossary(table: Table) -> bool:
    if len(table.columns) != 3 or len(table.rows) < 2:
        return False
    rows = list(table.rows)
    first_cells = {cell.text.strip() for cell in rows[0].cells}
    if first_cells & {"序号", "编号", "中文", "阿拉伯语", "阿语"}:
        rows = rows[1:]
    if not rows:
        return False
    valid = 0
    checked = 0
    for row in rows:
        cells = row.cells
        if len(cells) != 3:
            continue
        number, chinese, arabic = (cell.text.strip() for cell in cells)
        if not (number or chinese or arabic):
            continue
        checked += 1
        if (
            re.fullmatch(r"[0-9０-９]{1,4}[.、]?", number)
            and _contains_cjk(chinese)
            and _contains_arabic(arabic)
        ):
            valid += 1
    return checked >= 1 and valid / checked >= 0.72


def _extract_glossary(doc: DocxDocument) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for table in doc.tables:
        if not _looks_like_glossary(table):
            continue
        for row in table.rows:
            number, chinese, arabic = (cell.text.strip() for cell in row.cells)
            if not (
                re.fullmatch(r"[0-9０-９]{1,4}[.、]?", number)
                and _contains_cjk(chinese)
                and _contains_arabic(arabic)
            ):
                continue
            # Glossary cells occasionally contain multiple paragraphs. Keep the line breaks
            # visible to the reader and flatten them only for the learner-facing gloss.
            meaning = "；".join(
                line.strip()
                for line in re.split(r"[\r\n]+", chinese)
                if line.strip()
            )
            arabic_clean = " ".join(arabic.split())
            key = (normalize_key(arabic_clean), normalize_key(meaning))
            if key in seen:
                continue
            seen.add(key)
            entries.append(
                {
                    "number": number.rstrip(".、"),
                    "chinese": meaning,
                    "arabic": arabic_clean,
                }
            )
    return entries


def _plain_from_docx(doc: DocxDocument) -> str:
    lines: list[str] = []
    for block in doc.iter_inner_content():
        if isinstance(block, Paragraph):
            text = block.text.strip()
            if text:
                lines.append(text)
        elif isinstance(block, Table):
            for row in block.rows:
                text = " | ".join(cell.text.strip() for cell in row.cells)
                if text.replace("|", "").strip():
                    lines.append(text)
    return "\n".join(lines)


def import_docx(path: Path) -> ImportedDocument:
    doc = open_docx(path)
    glossary = _extract_glossary(doc)
    glossary_table_ids = {
        id(table._tbl)
        for table in doc.tables
        if _looks_like_glossary(table)
    }
    blocks: list[str] = []
    for block in doc.iter_inner_content():
        if isinstance(block, Paragraph):
            rendered = _paragraph_html(block)
            if rendered:
                blocks.append(rendered)
        elif isinstance(block, Table):
            blocks.append(_table_html(block, glossary=id(block._tbl) in glossary_table_ids))
    body = "\n".join(blocks)
    wrapped = f'<article class="docx-source">{body}</article>'
    plain = _plain_from_docx(doc)
    title = path.stem.replace("_", " · ").strip() or "未命名文稿"
    return ImportedDocument(
        title=title,
        filename=path.name,
        source_type="docx",
        html=wrapped,
        plain_text=plain,
        word_count=len(ARABIC_WORD_RE.findall(plain)),
        glossary=glossary,
    )


def import_txt(path: Path) -> ImportedDocument:
    raw = path.read_bytes()
    text = None
    for encoding in ("utf-8-sig", "utf-16", "gb18030"):
        try:
            candidate = raw.decode(encoding)
            if "\x00" not in candidate:
                text = candidate
                break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("无法识别这个文本文件的编码。")
    paragraphs = [part.strip() for part in re.split(r"\r?\n\s*\r?\n|\r?\n", text) if part.strip()]
    blocks = []
    for index, paragraph in enumerate(paragraphs):
        tag = "h1" if index == 0 else "p"
        blocks.append(
            f'<{tag} class="source-paragraph" dir="{_direction(paragraph)}">'
            f"{escape(paragraph)}</{tag}>"
        )
    body = "\n".join(blocks)
    title = path.stem.replace("_", " · ").strip() or "未命名文稿"
    return ImportedDocument(
        title=title,
        filename=path.name,
        source_type="txt",
        html=f'<article class="docx-source plain-source">{"".join(blocks)}</article>',
        plain_text="\n".join(paragraphs),
        word_count=len(ARABIC_WORD_RE.findall(text)),
        glossary=[],
    )


def import_document(path: Path) -> ImportedDocument:
    suffix = path.suffix.lower()
    if suffix == ".docx":
        return import_docx(path)
    if suffix in {".txt", ".md"}:
        return import_txt(path)
    raise ValueError("第一版支持 .docx 和 .txt 文稿；旧版 .doc 请先在 Word 中另存为 .docx。")


def save_document(imported: ImportedDocument) -> int:
    conn = connect()
    try:
        now = utc_now()
        cursor = conn.execute(
            """
            INSERT INTO documents (
                title, filename, source_type, html, plain_text, word_count,
                glossary_count, is_demo, created_at, last_opened_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (
                imported.title,
                imported.filename,
                imported.source_type,
                imported.html,
                imported.plain_text,
                imported.word_count,
                len(imported.glossary),
                now,
                now,
            ),
        )
        document_id = int(cursor.lastrowid)
        source_label = f"老师词表 · {imported.title}"
        for entry in imported.glossary:
            arabic_norm = normalize_key(entry["arabic"])
            # A leading article is useful in display but usually absent from analyzer lemmas.
            lemma_norm = _strip_arabic_article(arabic_norm)
            conn.execute(
                """
                INSERT INTO lexicon_entries (
                    document_id, arabic, arabic_norm, lemma, lemma_norm,
                    lemma_diacritized, root, pos, meaning_zh, usage_json,
                    source_kind, source_label, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, '', '', ?, '{}', 'teacher', ?, ?, ?)
                """,
                (
                    document_id,
                    entry["arabic"],
                    arabic_norm,
                    entry["arabic"],
                    lemma_norm,
                    entry["arabic"],
                    entry["chinese"],
                    source_label,
                    now,
                    now,
                ),
            )
        conn.commit()
        return document_id
    finally:
        conn.close()


def _strip_arabic_article(value: str) -> str:
    if value.startswith("ال") and len(value) > 4:
        return value[2:]
    return value

