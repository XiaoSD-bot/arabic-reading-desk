from __future__ import annotations

import base64
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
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

from .db import PROJECT_ROOT, connect, normalize_key, utc_now
from .ocr import image_words as ocr_image_words
from .ocr import lines_from_words as ocr_lines_from_words
from .slides import Box, iter_positioned_shapes


ARABIC_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]+")
CJK_RE = re.compile(r"[\u3400-\u9fff]")
ARABIC_WORD_RE = re.compile(
    r"[\u0621-\u063a\u0641-\u064a\u0660-\u0669\u066e-\u06d3\u064b-\u065f\u0670\u0640\u06d6-\u06ed]+"
)


def _normalize_extracted_text(text: str) -> str:
    # MuPDF sometimes emits an Arabic lam form with a compatibility glyph which
    # NFKC would expand into Latin D/Z forms, so replace it before normalization.
    prepared = (
        (text or "")
        .replace("Ǆ", "ل")
        .replace("ǅ", "ل")
        .replace("ǆ", "ل")
    )
    return unicodedata.normalize("NFKC", prepared)


def _find_tesseract() -> str | None:
    configured = os.environ.get("TESSERACT_CMD")
    candidates = [
        configured,
        str(Path(getattr(sys, "_MEIPASS", "")) / "tesseract" / "tesseract.exe"),
        str(PROJECT_ROOT / "tools" / "tesseract" / "tesseract.exe"),
        str(PROJECT_ROOT / "qa" / "tesseract-runtime" / "tesseract.exe"),
        shutil.which("tesseract"),
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(Path(candidate))
    return None


def _ocr_languages(pytesseract: Any, executable: str) -> str:
    tessdata = Path(executable).parent / "tessdata"
    available = {
        path.stem for path in tessdata.glob("*.traineddata") if path.is_file()
    } if tessdata.is_dir() else set()
    preferred = [language for language in ("ara", "chi_sim", "eng") if language in available]
    return "+".join(preferred) if preferred else "eng"


def _ocr_data_to_words(
    data: dict[str, list[Any]],
    *,
    deskew: bool = False,
) -> list[dict[str, Any]]:
    words: list[dict[str, Any]] = []
    for index, raw_text in enumerate(data.get("text", [])):
        text = " ".join(str(raw_text or "").split())
        if not text:
            continue
        try:
            confidence = float(data["conf"][index])
        except (KeyError, IndexError, TypeError, ValueError):
            confidence = -1
        if confidence >= 0 and confidence < 20:
            continue
        if deskew:
            arabic_letters = ARABIC_WORD_RE.findall(text)
            if arabic_letters and len("".join(arabic_letters)) < 3:
                continue
        words.append(
            {
                "text": text,
                "left": int(data["left"][index]),
                "top": int(data["top"][index]),
                "width": int(data["width"][index]),
                "height": int(data["height"][index]),
                "confidence": confidence,
                "block": int(data.get("block_num", [0] * len(data.get("text", [])))[index]),
                "paragraph": int(data.get("par_num", [0] * len(data.get("text", [])))[index]),
                "line": int(data.get("line_num", [0] * len(data.get("text", [])))[index]),
            }
        )
    return words


def _ocr_words_quality(words: list[dict[str, Any]]) -> int:
    score = 0.0
    for word in words:
        letters = len(ARABIC_WORD_RE.findall(word["text"])) + len(
            re.findall(r"[A-Za-z]", word["text"])
        )
        confidence = max(0.0, min(100.0, float(word.get("confidence") or 0))) / 100
        score += letters * confidence
    return int(round(score))


def _ocr_image_words(
    image_bytes: bytes,
    *,
    allow_deskew: bool = False,
) -> tuple[list[dict[str, Any]], str]:
    executable = _find_tesseract()
    if not executable:
        return [], "not-installed"
    try:
        import pytesseract
        from PIL import Image, ImageOps

        pytesseract.pytesseract.tesseract_cmd = executable
        image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        language = _ocr_languages(pytesseract, executable)
        data = pytesseract.image_to_data(
            image,
            lang=language,
            config="--psm 3",
            output_type=pytesseract.Output.DICT,
        )
    except Exception as exc:
        return [], f"{type(exc).__name__}: {exc}"
    words = _ocr_data_to_words(data)
    if not allow_deskew or _ocr_words_quality(words) >= 6:
        return words, language

    # Small screenshots and rotated scan snippets often fail the default page
    # segmentation. Search common skew angles and keep the strongest result.
    try:
        deskew_language = "ara" if "ara" in language.split("+") else language
        gray = ImageOps.autocontrast(ImageOps.grayscale(image))
        gray = gray.resize((gray.width * 2, gray.height * 2), Image.Resampling.LANCZOS)
        best_words = words
        best_score = _ocr_words_quality(words)
        best_angle = 0
        for angle in range(-20, 21, 4):
            rotated = gray.rotate(
                angle,
                expand=True,
                fillcolor=255,
                resample=Image.Resampling.BICUBIC,
            )
            candidate_data = pytesseract.image_to_data(
                rotated,
                lang=deskew_language,
                config="--psm 11",
                output_type=pytesseract.Output.DICT,
            )
            candidate_words = _ocr_data_to_words(candidate_data, deskew=True)
            score = _ocr_words_quality(candidate_words)
            if score > best_score:
                best_words = candidate_words
                best_score = score
                best_angle = angle
        for angle in (best_angle - 2, best_angle + 2):
            rotated = gray.rotate(
                angle,
                expand=True,
                fillcolor=255,
                resample=Image.Resampling.BICUBIC,
            )
            candidate_data = pytesseract.image_to_data(
                rotated,
                lang=deskew_language,
                config="--psm 11",
                output_type=pytesseract.Output.DICT,
            )
            candidate_words = _ocr_data_to_words(candidate_data, deskew=True)
            score = _ocr_words_quality(candidate_words)
            if score > best_score:
                best_words = candidate_words
                best_score = score
                best_angle = angle
        return best_words, f"{language}+deskew{best_angle}"
    except Exception:
        return words, language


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
    title = path.stem.strip() or "未命名文稿"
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
    title = path.stem.strip() or "未命名文稿"
    return ImportedDocument(
        title=title,
        filename=path.name,
        source_type="txt",
        html=f'<article class="docx-source plain-source">{"".join(blocks)}</article>',
        plain_text="\n".join(paragraphs),
        word_count=len(ARABIC_WORD_RE.findall(text)),
        glossary=[],
    )


def _pdf_words_html(
    words: list[dict[str, float | str]],
    page_width: float,
    page_height: float,
) -> str:
    nodes: list[str] = []
    for word in words:
        text = _normalize_extracted_text(str(word.get("text") or "")).strip()
        if not text:
            continue
        left = float(word["x0"]) / page_width * 100
        top = float(word["y0"]) / page_height * 100
        width = max(0.2, float(word["x1"] - word["x0"]) / page_width * 100)
        height = max(0.35, float(word["y1"] - word["y0"]) / page_height * 100)
        font_size = max(0.8, height * 0.86)
        confidence = word.get("confidence")
        confidence_attr = (
            f' data-confidence="{float(confidence):.0f}"'
            if confidence is not None
            else ""
        )
        nodes.append(
            f'<span class="pdf-word" style="left:{left:.4f}%;top:{top:.4f}%;'
            f'width:{width:.4f}%;height:{height:.4f}%;font-size:{font_size:.4f}cqh"'
            f'{confidence_attr}>{escape(text)}</span> '
        )
    return "".join(nodes)


def _merge_split_arabic_prefixes(raw_words: list[Any]) -> list[Any]:
    """Merge PDF glyph fragments such as 'ا' + 'لمعلومات' into one word."""
    normalized_words = [
        (
            x0,
            y0,
            x1,
            y1,
            _normalize_extracted_text(text),
            block_no,
            line_no,
            word_no,
        )
        for x0, y0, x1, y1, text, block_no, line_no, word_no in raw_words
    ]
    merged: list[Any] = []
    index = 0
    while index < len(normalized_words):
        current = normalized_words[index]
        if index + 1 >= len(normalized_words) or current[4].strip() not in {
            "ا",
            "أ",
            "إ",
            "آ",
        }:
            merged.append(current)
            index += 1
            continue
        following = normalized_words[index + 1]
        current_text = current[4].strip()
        following_text = following[4].strip()
        same_line = abs(float(current[1]) - float(following[1])) <= 3
        # Arabic exported from PowerPoint is laid out right-to-left.
        adjacent = abs(float(current[0]) - float(following[2])) <= 3
        if (
            same_line
            and adjacent
            and following_text
            and ARABIC_WORD_RE.match(following_text[0])
        ):
            merged.append(
                (
                    min(float(current[0]), float(following[0])),
                    min(float(current[1]), float(following[1])),
                    max(float(current[2]), float(following[2])),
                    max(float(current[3]), float(following[3])),
                    current_text + following_text,
                    current[5],
                    current[6],
                    current[7],
                )
            )
            index += 2
            continue
        merged.append(current)
        index += 1
    return merged


def import_pdf(path: Path) -> ImportedDocument:
    try:
        import fitz
    except ImportError as exc:  # pragma: no cover - depends on installed package
        raise ValueError("PDF 读取组件尚未安装。") from exc

    document = fitz.open(path)
    pages_html: list[str] = []
    plain_pages: list[str] = []
    ocr_pages = 0
    missing_ocr_pages = 0
    try:
        for page_index, page in enumerate(document, start=1):
            raw_words = _merge_split_arabic_prefixes(page.get_text("words"))
            is_text_page = bool(raw_words)
            zoom = 1.5
            pixmap = page.get_pixmap(
                matrix=fitz.Matrix(zoom, zoom),
                alpha=False,
                colorspace=fitz.csRGB,
            )
            image_bytes = pixmap.tobytes("jpeg", jpg_quality=78)
            page_width = float(page.rect.width)
            page_height = float(page.rect.height)

            positioned_words: list[dict[str, Any]] = []
            page_text = ""
            supplement_lines: list[str] = []
            ocr_png = None
            if is_text_page:
                for x0, y0, x1, y1, text, block_no, line_no, word_no in raw_words:
                    text = _normalize_extracted_text(text)
                    positioned_words.append(
                        {
                            "text": text,
                            "x0": x0,
                            "y0": y0,
                            "x1": x1,
                            "y1": y1,
                        }
                    )
                page_text = " ".join(
                    str(item["text"]) for item in positioned_words if item.get("text")
                ).strip()
                page_area = max(1.0, page_width * page_height)
                image_candidates = [
                    (
                        fitz.Rect(info.get("bbox")).width
                        * fitz.Rect(info.get("bbox")).height
                        / page_area,
                        fitz.Rect(info.get("bbox")),
                        info.get("xref"),
                    )
                    for info in page.get_image_info(xrefs=True)
                ]
                largest_image = (
                    max(image_candidates, key=lambda item: item[0])
                    if image_candidates
                    else None
                )
                if len(raw_words) <= 5 and largest_image and largest_image[0] >= 0.1:
                    # Prefer the original embedded image bytes. OCRing the full
                    # slide would mix page text and rotated labels, while a raster
                    # clip loses the original image quality.
                    if largest_image[2]:
                        embedded = document.extract_image(int(largest_image[2]))
                        ocr_source = embedded.get("image")
                    else:
                        ocr_source = None
                    if not ocr_source:
                        clip_pixmap = page.get_pixmap(
                            matrix=fitz.Matrix(3.0, 3.0),
                            clip=largest_image[1],
                            alpha=False,
                            colorspace=fitz.csRGB,
                        )
                        ocr_source = clip_pixmap.tobytes("png")
                    ocr_words, _ocr_state = ocr_image_words(
                        ocr_source,
                        allow_deskew=True,
                    )
                    supplement_lines = ocr_lines_from_words(ocr_words)
                    if supplement_lines:
                        ocr_pages += 1
                        page_text = "\n".join(
                            part
                            for part in (page_text, "\n".join(supplement_lines))
                            if part
                        )
            else:
                ocr_png = pixmap.tobytes("png")
                ocr_words, ocr_state = ocr_image_words(ocr_png)
                if ocr_words:
                    ocr_pages += 1
                    scale_x = page_width / max(1, pixmap.width)
                    scale_y = page_height / max(1, pixmap.height)
                    for word in ocr_words:
                        x0 = word["left"] * scale_x
                        y0 = word["top"] * scale_y
                        x1 = (word["left"] + word["width"]) * scale_x
                        y1 = (word["top"] + word["height"]) * scale_y
                        positioned_words.append(
                            {
                                "text": word["text"],
                                "x0": x0,
                                "y0": y0,
                                "x1": x1,
                                "y1": y1,
                                "confidence": word["confidence"],
                            }
                        )
                    page_text = " ".join(word["text"] for word in positioned_words)
                else:
                    ocr_words, ocr_state = ocr_image_words(
                        ocr_png,
                        allow_deskew=True,
                    )
                    supplement_lines = ocr_lines_from_words(ocr_words)
                    if supplement_lines:
                        ocr_pages += 1
                        page_text = "\n".join(supplement_lines)
                    else:
                        missing_ocr_pages += 1

            image_data = base64.b64encode(image_bytes).decode("ascii")
            overlay_html = _pdf_words_html(positioned_words, page_width, page_height)
            notice = ""
            if not positioned_words and not supplement_lines:
                notice = (
                    '<div class="pdf-ocr-missing">'
                    "此页没有可读取的文字层，且本机尚未安装 OCR 引擎。"
                    "</div>"
                )
            supplement_html = (
                '<div class="pdf-ocr-supplement"><b>图片文字 · OCR</b>'
                + "".join(
                    f'<p dir="{_direction(line)}">{escape(line)}</p>'
                    for line in supplement_lines
                )
                + "</div>"
                if supplement_lines
                else ""
            )
            pages_html.append(
                f'<section class="pdf-page" data-page="{page_index}" '
                f'style="aspect-ratio:{page_width:.5f}/{page_height:.5f}">'
                f'<img class="pdf-page-image" src="data:image/jpeg;base64,{image_data}" '
                f'alt="PDF 第 {page_index} 页" draggable="false">'
                f'<div class="pdf-page-text" data-page-text="{page_index}">{overlay_html}</div>'
                f"{notice}</section>{supplement_html}"
            )
            if page_text:
                plain_pages.append(page_text)
    finally:
        document.close()

    title = path.stem.strip() or "未命名文稿"
    plain = "\n\n".join(plain_pages)
    summary_attrs = (
        f'data-ocr-pages="{ocr_pages}" data-missing-ocr-pages="{missing_ocr_pages}"'
    )
    html = (
        f'<article class="pdf-source" {summary_attrs}>'
        f'{"".join(pages_html)}</article>'
    )
    return ImportedDocument(
        title=title,
        filename=path.name,
        source_type="pdf",
        html=html,
        plain_text=plain,
        word_count=len(ARABIC_WORD_RE.findall(plain)),
        glossary=[],
    )


def _iter_pptx_shapes(shapes: Iterable[Any]) -> Iterable[Any]:
    for shape in shapes:
        shape_type = getattr(shape, "shape_type", None)
        # Group shapes contain nested text boxes and pictures.
        if shape_type is not None and "GROUP" in str(shape_type).upper():
            yield from _iter_pptx_shapes(shape.shapes)
        else:
            yield shape


def _pptx_run_html(run: Any, slide_width_pt: float, default_pt: float) -> str:
    text = run.text or ""
    if not text:
        return ""
    escaped = (
        escape(text)
        .replace("\r\n", "<br>")
        .replace("\n", "<br>")
        .replace("\v", "<br>")
        .replace("\x0b", "<br>")
        .replace("\t", "&emsp;")
    )
    font_size = default_pt
    try:
        if run.font.size is not None:
            font_size = float(run.font.size.pt)
    except (AttributeError, TypeError, ValueError):
        pass
    css_size = max(0.8, font_size / max(1.0, slide_width_pt) * 100)
    styles = [f"font-size:{css_size:.3f}cqw"]
    if run.font.bold:
        styles.append("font-weight:700")
    if run.font.italic:
        styles.append("font-style:italic")
    if run.font.underline:
        styles.append("text-decoration:underline")
    return f'<span style="{";".join(styles)}">{escaped}</span>'


def _pptx_text_box_html(
    shape: Any,
    slide_width_pt: float,
    slide_height_pt: float,
    box: Box | None = None,
) -> str:
    if not getattr(shape, "has_text_frame", False):
        return ""
    text_frame = shape.text_frame
    paragraphs: list[str] = []
    for paragraph in text_frame.paragraphs:
        if any(marker in paragraph.text for marker in ("\v", "\x0b", "\n")):
            paragraphs.append(
                "<p>"
                + escape(paragraph.text)
                .replace("\r\n", "<br>")
                .replace("\n", "<br>")
                .replace("\v", "<br>")
                .replace("\x0b", "<br>")
                + "</p>"
            )
            continue
        runs = paragraph.runs
        if not runs:
            if paragraph.text.strip():
                paragraphs.append(
                    f"<p>{escape(paragraph.text).replace(chr(11), '<br>').replace(chr(10), '<br>')}</p>"
                )
            continue
        default_pt = 18.0
        try:
            if paragraph.font.size is not None:
                default_pt = float(paragraph.font.size.pt)
        except (AttributeError, TypeError, ValueError):
            pass
        inline = "".join(_pptx_run_html(run, slide_width_pt, default_pt) for run in runs)
        if inline.strip():
            paragraphs.append(f"<p>{inline}</p>")
    if not paragraphs:
        return ""
    text = text_frame.text
    direction = "rtl" if _contains_arabic(text) else "ltr"
    if box is None:
        return (
            f'<div class="pptx-flow-block" dir="{direction}">'
            f'{"".join(paragraphs)}</div>'
        )
    left = float(box.left) / 12700 / slide_width_pt * 100
    top = float(box.top) / 12700 / slide_height_pt * 100
    width = float(box.width) / 12700 / slide_width_pt * 100
    height = float(box.height) / 12700 / slide_height_pt * 100
    return (
        f'<div class="pptx-text-box" dir="{direction}" '
        f'style="left:{left:.3f}%;top:{top:.3f}%;width:{width:.3f}%;height:{height:.3f}%">'
        f'{"".join(paragraphs)}</div>'
    )


def _pptx_table_html(
    shape: Any,
    slide_width_pt: float,
    slide_height_pt: float,
    box: Box | None = None,
) -> str:
    if not getattr(shape, "has_table", False):
        return ""
    if box is None:
        return ""
    left = float(box.left) / 12700 / slide_width_pt * 100
    top = float(box.top) / 12700 / slide_height_pt * 100
    width = float(box.width) / 12700 / slide_width_pt * 100
    height = float(box.height) / 12700 / slide_height_pt * 100
    rows: list[str] = []
    for row in shape.table.rows:
        cells = []
        for cell in row.cells:
            cells.append(
                f'<td dir="{_direction(cell.text)}">{escape(cell.text).replace(chr(10), "<br>")}</td>'
            )
        rows.append(f"<tr>{''.join(cells)}</tr>")
    return (
        f'<div class="pptx-table-box" style="left:{left:.3f}%;top:{top:.3f}%;'
        f'width:{width:.3f}%;height:{height:.3f}%">'
        f'<table>{"".join(rows)}</table></div>'
    )


def _pptx_picture_ocr(shape: Any, box: Box | None = None) -> tuple[str, str, str]:
    try:
        image_bytes = shape.image.blob
    except (AttributeError, ValueError):
        return "", "", ""
    words, state = ocr_image_words(image_bytes, allow_deskew=True)
    if not words:
        return "", "", state
    lines = ocr_lines_from_words(words)
    text = "\n".join(lines)
    if box is None:
        left = top = width = height = 0.0
    else:
        left = float(box.left) / 12700
        top = float(box.top) / 12700
        width = float(box.width) / 12700
        height = float(box.height) / 12700
    return text, f"{left:.3f},{top:.3f},{width:.3f},{height:.3f}", state


def _pptx_diagram_paragraphs(shape: Any, slide: Any) -> list[str]:
    try:
        from lxml import etree

        relation_ids = shape.element.find(".//{*}relIds")
        if relation_ids is None:
            return []
        data_rel_id = relation_ids.get(
            "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}dm"
        )
        if not data_rel_id:
            return []
        part = slide.part.related_part(data_rel_id)
        root = etree.fromstring(part.blob)
    except (AttributeError, KeyError, ValueError, etree.XMLSyntaxError):
        return []
    paragraphs: list[str] = []
    for paragraph in root.xpath('.//*[local-name()="p"]'):
        text = "".join(paragraph.xpath('.//*[local-name()="t"]/text()')).strip()
        if text:
            paragraphs.append(text)
    return paragraphs


def _pptx_diagram_html(
    shape: Any,
    paragraphs: list[str],
    slide_width_pt: float,
    slide_height_pt: float,
    box: Box | None = None,
) -> str:
    direction = "rtl" if _contains_arabic(" ".join(paragraphs)) else "ltr"
    items = "".join(f"<p>{escape(paragraph)}</p>" for paragraph in paragraphs)
    if box is None:
        return f'<div class="pptx-flow-block" dir="{direction}">{items}</div>'
    left = float(box.left) / 12700 / slide_width_pt * 100
    top = float(box.top) / 12700 / slide_height_pt * 100
    width = float(box.width) / 12700 / slide_width_pt * 100
    height = float(box.height) / 12700 / slide_height_pt * 100
    return (
        f'<div class="pptx-diagram-box" dir="{direction}" '
        f'style="left:{left:.3f}%;top:{top:.3f}%;width:{width:.3f}%;height:{height:.3f}%">'
        f"{items}</div>"
    )


def import_pptx(path: Path) -> ImportedDocument:
    try:
        from pptx import Presentation
    except ImportError as exc:  # pragma: no cover - depends on installed package
        raise ValueError("PowerPoint 读取组件尚未安装。") from exc

    presentation = Presentation(path)
    slide_width_pt = float(presentation.slide_width) / 12700
    slide_height_pt = float(presentation.slide_height) / 12700
    slides_html: list[str] = []
    plain_parts: list[str] = []

    for slide_index, slide in enumerate(presentation.slides, start=1):
        blocks_html: list[str] = []
        slide_texts: list[str] = []
        for shape, box in iter_positioned_shapes(slide.shapes):
            if getattr(shape, "has_text_frame", False):
                text = shape.text_frame.text.strip()
                if text:
                    slide_texts.append(text)
                    blocks_html.append(
                        _pptx_text_box_html(shape, slide_width_pt, slide_height_pt, box)
                    )
            elif getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    for cell in row.cells:
                        if cell.text.strip():
                            slide_texts.append(cell.text.strip())
                blocks_html.append(
                    _pptx_table_html(shape, slide_width_pt, slide_height_pt, box)
                )
            elif getattr(shape, "shape_type", None) is not None and "PICTURE" in str(
                shape.shape_type
            ).upper():
                ocr_text, position, _ocr_state = _pptx_picture_ocr(shape, box)
                if ocr_text:
                    slide_texts.append(ocr_text)
                    left, top, width, height = (float(value) for value in position.split(","))
                    blocks_html.append(
                        f'<div class="pptx-ocr-block" dir="{_direction(ocr_text)}" '
                        f'style="left:{left / slide_width_pt * 100:.3f}%;'
                        f'top:{top / slide_height_pt * 100:.3f}%;'
                        f'width:{width / slide_width_pt * 100:.3f}%;'
                        f'height:{height / slide_height_pt * 100:.3f}%">'
                        f"{escape(ocr_text).replace(chr(10), '<br>')}</div>"
                    )
            else:
                diagram_paragraphs = _pptx_diagram_paragraphs(shape, slide)
                if diagram_paragraphs:
                    slide_texts.extend(diagram_paragraphs)
                    blocks_html.append(
                        _pptx_diagram_html(
                            shape,
                            diagram_paragraphs,
                            slide_width_pt,
                            slide_height_pt,
                            box,
                        )
                    )

        notes_text = ""
        try:
            if slide.has_notes_slide:
                notes_text = slide.notes_slide.notes_text_frame.text.strip()
        except (AttributeError, ValueError):
            notes_text = ""
        if notes_text:
            slide_texts.append(notes_text)
        notes_html = (
            f'<aside class="pptx-notes"><b>备注</b><p>{escape(notes_text)}</p></aside>'
            if notes_text
            else ""
        )
        slides_html.append(
            f'<section class="pptx-slide-wrap">'
            f'<div class="pptx-slide-number">幻灯片 {slide_index}</div>'
            f'<div class="pptx-slide" data-page="{slide_index}" '
            f'style="aspect-ratio:{slide_width_pt:.5f}/{slide_height_pt:.5f}">'
            f'{"".join(blocks_html)}</div>{notes_html}</section>'
        )
        if slide_texts:
            plain_parts.append("\n".join(slide_texts))

    title = path.stem.strip() or "未命名文稿"
    plain = "\n\n".join(plain_parts)
    html = f'<article class="pptx-source">{"".join(slides_html)}</article>'
    return ImportedDocument(
        title=title,
        filename=path.name,
        source_type="pptx",
        html=html,
        plain_text=plain,
        word_count=len(ARABIC_WORD_RE.findall(plain)),
        glossary=[],
    )


def import_image(path: Path) -> ImportedDocument:
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:  # pragma: no cover - depends on installed package
        raise ValueError("图片读取组件尚未安装。") from exc
    try:
        with Image.open(path) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
            width, height = image.size
            output = io.BytesIO()
            image.save(output, format="JPEG", quality=86, optimize=True)
            jpeg_bytes = output.getvalue()
    except Exception as exc:
        raise ValueError(f"无法读取这张图片：{type(exc).__name__}: {exc}") from exc

    ocr_words, _state = ocr_image_words(jpeg_bytes)
    positioned = [
        {
            "text": word["text"],
            "x0": word["left"],
            "y0": word["top"],
            "x1": word["left"] + word["width"],
            "y1": word["top"] + word["height"],
            "confidence": word["confidence"],
        }
        for word in ocr_words
    ]
    overlay = _pdf_words_html(positioned, float(width), float(height))
    image_data = base64.b64encode(jpeg_bytes).decode("ascii")
    notice = (
        ""
        if positioned
        else '<div class="pdf-ocr-missing">本机未安装 OCR 引擎，或没有从图片中识别到文字。</div>'
    )
    html = (
        '<article class="pdf-source image-source">'
        f'<section class="pdf-page" data-page="1" style="aspect-ratio:{width}/{height}">'
        f'<img class="pdf-page-image" src="data:image/jpeg;base64,{image_data}" '
        f'alt="{escape(path.name)}" draggable="false">'
        f'<div class="pdf-page-text" data-page-text="1">{overlay}</div>'
        f"{notice}</section></article>"
    )
    plain = " ".join(word["text"] for word in positioned)
    return ImportedDocument(
        title=path.stem.strip() or "未命名文稿",
        filename=path.name,
        source_type="image",
        html=html,
        plain_text=plain,
        word_count=len(ARABIC_WORD_RE.findall(plain)),
        glossary=[],
    )


def _convert_legacy_ppt(path: Path) -> ImportedDocument:
    resource_root = Path(getattr(sys, "_MEIPASS", PROJECT_ROOT))
    script_path = resource_root / "tools" / "convert_ppt.ps1"
    powershell = shutil.which("powershell.exe") or shutil.which("pwsh.exe")
    if not script_path.is_file() or not powershell:
        raise ValueError(
            "旧版 .ppt 需要本机安装 Microsoft PowerPoint 才能自动转换；"
            "也可以先手动另存为 .pptx 或 PDF。"
        )
    temp_dir = Path(tempfile.mkdtemp(prefix="arabic_reader_ppt_"))
    converted_path = temp_dir / "converted.pdf"
    try:
        completed = subprocess.run(
            [
                powershell,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script_path),
                "-SourcePath",
                str(path),
                "-OutputPath",
                str(converted_path),
            ],
            capture_output=True,
            text=True,
            timeout=180,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if completed.returncode != 0 or not converted_path.is_file():
            raise ValueError(
                "旧版 .ppt 自动转换失败。请确认本机安装了 Microsoft PowerPoint，"
                "或先手动另存为 .pptx／PDF。"
            )
        # Route the exported slides through the PDF pipeline. This preserves the
        # original slide rendering and lets the text layer/OCR handle legacy
        # compatibility graphics without format-specific extraction code.
        imported = import_pdf(converted_path)
        imported.title = path.stem.strip() or imported.title
        imported.filename = path.name
        return imported
    except subprocess.TimeoutExpired as exc:
        raise ValueError("旧版 .ppt 转换超时，请先手动另存为 .pptx／PDF。") from exc
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def import_document(path: Path) -> ImportedDocument:
    suffix = path.suffix.lower()
    if suffix == ".docx":
        return import_docx(path)
    if suffix in {".txt", ".md"}:
        return import_txt(path)
    if suffix == ".pdf":
        return import_pdf(path)
    if suffix == ".pptx":
        return import_pptx(path)
    if suffix == ".ppt":
        return _convert_legacy_ppt(path)
    if suffix in {".png", ".jpg", ".jpeg"}:
        return import_image(path)
    if suffix == ".ppt":
        raise ValueError("暂不支持旧版 .ppt，请先在 PowerPoint 或 WPS 中另存为 .pptx 或 PDF。")
    raise ValueError("当前支持 .docx、.pdf、.ppt、.pptx、.png、.jpg、.txt 和 .md 文稿。")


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

