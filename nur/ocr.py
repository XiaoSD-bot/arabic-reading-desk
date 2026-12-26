from __future__ import annotations

import io
import os
import re
import shutil
import sys
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent.parent
ARABIC_WORD_RE = re.compile(r"[\u0621-\u063a\u0641-\u064a\u066e-\u06d3]+")
ARABIC_DIACRITICS_RE = re.compile(r"[\u064b-\u065f\u0670\u0640\u06d6-\u06ed]")


def find_tesseract() -> str | None:
    candidates = [
        os.environ.get("TESSERACT_CMD"),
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


def _languages(executable: str) -> str:
    tessdata = Path(executable).parent / "tessdata"
    available = {
        path.stem for path in tessdata.glob("*.traineddata") if path.is_file()
    } if tessdata.is_dir() else set()
    preferred = [language for language in ("ara", "chi_sim", "eng") if language in available]
    return "+".join(preferred) if preferred else "eng"


def _data_to_words(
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
        if deskew and (arabic := "".join(ARABIC_WORD_RE.findall(text))):
            if len(arabic) < 3:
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


def _quality(words: list[dict[str, Any]]) -> int:
    score = 0.0
    for word in words:
        letters = len(ARABIC_WORD_RE.findall(word["text"])) + len(
            re.findall(r"[A-Za-z]", word["text"])
        )
        confidence = max(0.0, min(100.0, float(word.get("confidence") or 0))) / 100
        score += letters * confidence
    return int(round(score))


def _normalize_arabic(value: str) -> str:
    value = ARABIC_DIACRITICS_RE.sub("", value)
    return (
        value.replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ى", "ي")
        .replace("ة", "ه")
    )


def _dotless_arabic(value: str) -> str:
    table = str.maketrans(
        {
            "ب": "ٮ",
            "ت": "ٮ",
            "ث": "ٮ",
            "ن": "ٮ",
            "ي": "ٮ",
            "ى": "ٮ",
            "ج": "ح",
            "خ": "ح",
            "د": "د",
            "ذ": "د",
            "ر": "ر",
            "ز": "ر",
            "س": "س",
            "ش": "س",
            "ص": "ص",
            "ض": "ص",
            "ط": "ط",
            "ظ": "ظ",
            "ع": "ع",
            "غ": "ع",
            "ف": "ف",
            "ق": "ف",
        }
    )
    normalized = _normalize_arabic(value).translate(table)
    return normalized[2:] if normalized.startswith("ال") else normalized


def _consensus_vertical_labels(
    observations: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Vote across deskew angles for images made of short, mostly single-word labels."""
    clusters: list[dict[str, Any]] = []
    for observation in observations:
        text = observation["text"]
        arabic = "".join(ARABIC_WORD_RE.findall(text))
        if len(arabic) < 4 or len(ARABIC_WORD_RE.findall(text)) > 2:
            continue
        normalized = _normalize_arabic(arabic)
        skeleton = _dotless_arabic(normalized)
        target = None
        for cluster in clusters:
            if abs(len(skeleton) - len(cluster["norm"])) > 2:
                continue
            if SequenceMatcher(None, skeleton, cluster["norm"]).ratio() >= 0.72:
                target = cluster
                break
        if target is None:
            target = {"norm": skeleton, "items": []}
            clusters.append(target)
        target["items"].append(observation)

    consensus: list[dict[str, Any]] = []
    for cluster in clusters:
        items = cluster["items"]
        variants: dict[str, float] = {}
        angles: set[int] = set()
        for item in items:
            angles.add(item["angle"])
            variants[item["text"]] = variants.get(item["text"], 0.0) + max(
                1.0, float(item["confidence"])
            )
        representative_text = max(variants, key=variants.get)
        matching = [item for item in items if item["text"] == representative_text]
        best = max(matching, key=lambda item: float(item["confidence"]))
        if float(best["confidence"]) < 68 and not (
            len(angles) >= 3 and float(best["confidence"]) >= 60
        ):
            continue
        y_ratio = sum(
            (item["top"] + item["height"] / 2) / max(1, item["canvas_height"])
            for item in items
        ) / len(items)
        x_ratio = sum(
            (item["left"] + item["width"] / 2) / max(1, item["canvas_width"])
            for item in items
        ) / len(items)
        consensus.append(
            {
                **best,
                "text": representative_text,
                "_y": y_ratio,
                "_x": x_ratio,
            }
        )
    consensus.sort(key=lambda item: (item["_y"], -item["_x"]))
    lines: list[list[dict[str, Any]]] = []
    for item in consensus:
        if not lines or abs(item["_y"] - lines[-1][0]["_y"]) > 0.045:
            lines.append([item])
        else:
            lines[-1].append(item)
    ordered: list[dict[str, Any]] = []
    for index, line in enumerate(lines):
        line.sort(key=lambda item: item["_x"], reverse=True)
        for item in line:
            item["block"] = 0
            item["paragraph"] = 0
            item["line"] = index
            item.pop("_x", None)
            item.pop("_y", None)
            ordered.append(item)
    return ordered


def image_words(
    image_bytes: bytes,
    *,
    allow_deskew: bool = False,
) -> tuple[list[dict[str, Any]], str]:
    executable = find_tesseract()
    if not executable:
        return [], "not-installed"
    try:
        import pytesseract
        from PIL import Image, ImageOps

        pytesseract.pytesseract.tesseract_cmd = executable
        image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        language = _languages(executable)
        baseline = pytesseract.image_to_data(
            image,
            lang=language,
            config="--psm 3",
            output_type=pytesseract.Output.DICT,
        )
    except Exception as exc:
        return [], f"{type(exc).__name__}: {exc}"
    words = _data_to_words(baseline)
    if not allow_deskew or _quality(words) >= 6:
        return words, language

    try:
        deskew_language = "ara" if "ara" in language.split("+") else language
        gray = ImageOps.autocontrast(ImageOps.grayscale(image))
        gray = gray.resize((gray.width * 2, gray.height * 2), Image.Resampling.LANCZOS)
        best_words = words
        best_score = _quality(words)
        best_angle = 0
        observations: list[dict[str, Any]] = []
        for angle in range(-20, 21, 2):
            rotated = gray.rotate(
                angle,
                expand=True,
                fillcolor=255,
                resample=Image.Resampling.BICUBIC,
            )
            data = pytesseract.image_to_data(
                rotated,
                lang=deskew_language,
                config="--psm 11",
                output_type=pytesseract.Output.DICT,
            )
            candidate_words = _data_to_words(data, deskew=True)
            for candidate in candidate_words:
                observations.append(
                    {
                        **candidate,
                        "angle": angle,
                        "canvas_width": rotated.width,
                        "canvas_height": rotated.height,
                    }
                )
            score = _quality(candidate_words)
            if score > best_score:
                best_words = candidate_words
                best_score = score
                best_angle = angle

        # For a vertical list of Arabic labels, consensus across angles recovers
        # words that a single skew correction may split or misread.
        line_keys = {
            (word["block"], word["paragraph"], word["line"]) for word in best_words
        }
        words_per_line = len(best_words) / max(1, len(line_keys))
        if len(best_words) >= 3 and words_per_line <= 1.5:
            consensus = _consensus_vertical_labels(observations)
            if len(consensus) >= min(3, len(best_words)):
                return consensus, f"{language}+consensus"
        return best_words, f"{language}+deskew{best_angle}"
    except Exception:
        return words, language


def lines_from_words(words: list[dict[str, Any]]) -> list[str]:
    lines: dict[tuple[int, int, int], list[str]] = {}
    order: list[tuple[int, int, int]] = []
    for word in words:
        key = (
            int(word.get("block") or 0),
            int(word.get("paragraph") or 0),
            int(word.get("line") or 0),
        )
        if key not in lines:
            lines[key] = []
            order.append(key)
        lines[key].append(word["text"])
    return [" ".join(lines[key]) for key in order if lines[key]]
