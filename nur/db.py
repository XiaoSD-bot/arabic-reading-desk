from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "nur.db"
ARABIC_WORD_RE = re.compile(
    r"[\u0621-\u063a\u0641-\u064a\u066e-\u06d3\u064b-\u065f\u0670\u0640\u06d6-\u06ed]+"
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def database_path() -> Path:
    configured = os.environ.get("NUR_DB_PATH")
    if configured:
        return Path(configured).expanduser().resolve()
    if getattr(sys, "frozen", False):
        local_app_data = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
        return local_app_data / "ArabicReadingDesk" / "data" / "nur.db"
    return DEFAULT_DB_PATH


def connect() -> sqlite3.Connection:
    path = database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    filename TEXT NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'docx',
    html TEXT NOT NULL,
    plain_text TEXT NOT NULL,
    word_count INTEGER NOT NULL DEFAULT 0,
    glossary_count INTEGER NOT NULL DEFAULT 0,
    is_demo INTEGER NOT NULL DEFAULT 0,
    progress REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    last_opened_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lexicon_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER,
    arabic TEXT NOT NULL,
    arabic_norm TEXT NOT NULL,
    lemma TEXT,
    lemma_norm TEXT NOT NULL,
    lemma_diacritized TEXT,
    root TEXT,
    pos TEXT,
    meaning_zh TEXT NOT NULL,
    usage_json TEXT NOT NULL DEFAULT '{}',
    source_kind TEXT NOT NULL,
    source_label TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_lexicon_doc ON lexicon_entries(document_id);
CREATE INDEX IF NOT EXISTS idx_lexicon_arabic_norm ON lexicon_entries(arabic_norm);
CREATE INDEX IF NOT EXISTS idx_lexicon_lemma_norm ON lexicon_entries(lemma_norm);

CREATE TABLE IF NOT EXISTS lookup_cache (
    cache_key TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS morphology_overrides (
    surface_norm TEXT PRIMARY KEY,
    candidate_lemma_norm TEXT NOT NULL,
    candidate_pos TEXT NOT NULL,
    candidate_root TEXT NOT NULL,
    selected_candidate_index INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS token_lemma_cache (
    token_norm TEXT PRIMARY KEY,
    lemmas_json TEXT NOT NULL,
    analyzed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS vocabulary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_key TEXT NOT NULL UNIQUE,
    lemma TEXT NOT NULL,
    lemma_diacritized TEXT,
    root TEXT,
    pos TEXT,
    meaning_zh TEXT NOT NULL,
    usage_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'new',
    ease REAL NOT NULL DEFAULT 2.5,
    interval_days REAL NOT NULL DEFAULT 0,
    due_at TEXT NOT NULL,
    reps INTEGER NOT NULL DEFAULT 0,
    lapses INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_reviewed_at TEXT
);

CREATE TABLE IF NOT EXISTS encounters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vocab_id INTEGER NOT NULL,
    document_id INTEGER,
    selected_form TEXT NOT NULL,
    sentence TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY(vocab_id) REFERENCES vocabulary(id) ON DELETE CASCADE,
    FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_encounters_vocab ON encounters(vocab_id);

CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vocab_id INTEGER NOT NULL,
    rating TEXT NOT NULL,
    interval_before REAL NOT NULL,
    interval_after REAL NOT NULL,
    reviewed_at TEXT NOT NULL,
    FOREIGN KEY(vocab_id) REFERENCES vocabulary(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


BUILTIN_LEXICON = [
    {
        "arabic": "كِتَاب",
        "lemma": "كتاب",
        "lemma_diacritized": "كِتَاب",
        "root": "ك ت ب",
        "pos": "noun",
        "meaning_zh": "书；书籍",
        "usage": {
            "notes": ["可数名词，复数为 كُتُب。", "常与动词 قرأ（读）、فتح（打开）搭配。"],
            "collocations": [
                {"arabic": "كِتَابٌ جَدِيدٌ", "chinese": "一本新书"},
                {"arabic": "قَرَأَ كِتَابًا", "chinese": "读一本书"},
            ],
            "examples": [
                {"arabic": "هَذَا كِتَابٌ مُفِيدٌ.", "chinese": "这是一本有用的书。"}
            ],
        },
    },
    {
        "arabic": "قَرَأَ",
        "lemma": "قرأ",
        "lemma_diacritized": "قَرَأَ",
        "root": "ق ر أ",
        "pos": "verb",
        "meaning_zh": "读；阅读",
        "usage": {
            "notes": ["现在式为 يَقْرَأُ，命令式为 اِقْرَأْ。", "可直接接宾语，如 قرأ الكتاب。"],
            "collocations": [
                {"arabic": "يَقْرَأُ كُلَّ يَوْمٍ", "chinese": "每天阅读"},
                {"arabic": "قِرَاءَةٌ مُتَأَنِّيَةٌ", "chinese": "细读"},
            ],
            "examples": [
                {"arabic": "يَقْرَأُ الطَّالِبُ الْكِتَابَ.", "chinese": "学生读这本书。"}
            ],
        },
    },
    {
        "arabic": "طَالِب",
        "lemma": "طالب",
        "lemma_diacritized": "طَالِب",
        "root": "ط ل ب",
        "pos": "noun",
        "meaning_zh": "学生；求学者",
        "usage": {
            "notes": ["阴性为 طَالِبَة，复数常见 طُلَّاب。"],
            "collocations": [
                {"arabic": "طَالِبٌ جَامِعِيٌّ", "chinese": "大学生"},
                {"arabic": "طُلَّابُ اللُّغَةِ الْعَرَبِيَّةِ", "chinese": "阿拉伯语学习者"},
            ],
            "examples": [
                {"arabic": "الطَّالِبُ مُجْتَهِدٌ.", "chinese": "这个学生很勤奋。"}
            ],
        },
    },
    {
        "arabic": "مَكْتَبَة",
        "lemma": "مكتبة",
        "lemma_diacritized": "مَكْتَبَة",
        "root": "ك ت ب",
        "pos": "noun",
        "meaning_zh": "图书馆；书房；书架",
        "usage": {
            "notes": ["表示场所时可根据语境理解为图书馆或书房。", "复数常见 مَكْتَبَات。"],
            "collocations": [
                {"arabic": "مَكْتَبَةٌ جَامِعِيَّةٌ", "chinese": "大学图书馆"},
                {"arabic": "فِي الْمَكْتَبَةِ", "chinese": "在图书馆里"},
            ],
            "examples": [
                {"arabic": "نَقْرَأُ فِي الْمَكْتَبَةِ.", "chinese": "我们在图书馆阅读。"}
            ],
        },
    },
    {
        "arabic": "كَتَبَ",
        "lemma": "كتب",
        "lemma_diacritized": "كَتَبَ",
        "root": "ك ت ب",
        "pos": "verb",
        "meaning_zh": "写；书写",
        "usage": {
            "notes": ["现在式为 يَكْتُبُ，命令式为 اُكْتُبْ。"],
            "collocations": [
                {"arabic": "كَتَبَ رِسَالَةً", "chinese": "写了一封信"},
                {"arabic": "يَكْتُبُ مَلَاحَظَاتٍ", "chinese": "写笔记"},
            ],
            "examples": [
                {"arabic": "أَكْتُبُ مَلَاحَظَاتِي بِالْعَرَبِيَّةِ.", "chinese": "我用阿拉伯语写笔记。"}
            ],
        },
    },
    {
        "arabic": "لُغَة",
        "lemma": "لغة",
        "lemma_diacritized": "لُغَة",
        "root": "",
        "pos": "noun",
        "meaning_zh": "语言",
        "usage": {
            "notes": ["复数常见 لُغَات；表示“某语言”时常用 لغة + 形容词。"],
            "collocations": [
                {"arabic": "اللُّغَةُ الْعَرَبِيَّةُ", "chinese": "阿拉伯语"},
                {"arabic": "تَلَقِّي اللُّغَةِ", "chinese": "语言习得"},
            ],
            "examples": [
                {"arabic": "اللُّغَةُ جِسْرٌ بَيْنَ الثَّقَافَاتِ.", "chinese": "语言是文化之间的桥梁。"}
            ],
        },
    },
    {
        "arabic": "اِقْتِصَاد",
        "lemma": "اقتصاد",
        "lemma_diacritized": "اِقْتِصَاد",
        "root": "ق ص د",
        "pos": "noun",
        "meaning_zh": "经济；经济学",
        "usage": {
            "notes": ["表示“某一国家的经济”时常见 اقتصاد + 名词。"],
            "collocations": [
                {"arabic": "الِاقْتِصَادُ الْعَالَمِيُّ", "chinese": "世界经济"},
                {"arabic": "تَنْمِيَةُ الِاقْتِصَادِ", "chinese": "经济发展"},
            ],
            "examples": [
                {"arabic": "الِاقْتِصَادُ يَتَأَثَّرُ بِالتِّكْنُولُوجِيَا.", "chinese": "经济受到技术的影响。"}
            ],
        },
    },
    {
        "arabic": "عِلْم",
        "lemma": "علم",
        "lemma_diacritized": "عِلْم",
        "root": "ع ل م",
        "pos": "noun",
        "meaning_zh": "知识；科学；学科",
        "usage": {
            "notes": ["复数 عُلُوم 常表示“各门科学、学科”。", "注意 عِلْم 与 عَلَم、عَلِمَ 的元音不同。"],
            "collocations": [
                {"arabic": "لُغَةُ الْعُلُومِ", "chinese": "科学语言"},
                {"arabic": "طَالِبُ عِلْمٍ", "chinese": "求知者"},
            ],
            "examples": [
                {"arabic": "الْعِلْمُ نُورٌ.", "chinese": "知识是光。"}
            ],
        },
    },
    {
        "arabic": "قِرَاءَة",
        "lemma": "قراءة",
        "lemma_diacritized": "قِرَاءَة",
        "root": "ق ر أ",
        "pos": "noun",
        "meaning_zh": "阅读；读法",
        "usage": {
            "notes": ["由动词 قرأ 派生的名词，常与形容词或正偏组合连用。"],
            "collocations": [
                {"arabic": "الْقِرَاءَةُ الْيَوْمِيَّةُ", "chinese": "每日阅读"},
                {"arabic": "قِرَاءَةٌ مُتَأَنِّيَةٌ", "chinese": "仔细阅读"},
            ],
            "examples": [
                {"arabic": "الْقِرَاءَةُ تُوَسِّعُ الْمَعْرِفَةَ.", "chinese": "阅读拓展知识。"}
            ],
        },
    },
    {
        "arabic": "فَهِمَ",
        "lemma": "فهم",
        "lemma_diacritized": "فَهِمَ",
        "root": "ف ه م",
        "pos": "verb",
        "meaning_zh": "理解；明白",
        "usage": {
            "notes": ["现在式为 يَفْهَمُ，名词形式 فَهْم 表示“理解”。"],
            "collocations": [
                {"arabic": "فَهِمَ النَّصَّ", "chinese": "理解了课文"},
                {"arabic": "فَهْمُ الْمَقْصُودِ", "chinese": "理解意图"},
            ],
            "examples": [
                {"arabic": "أَفْهَمُ الْفِكْرَةَ الْعَامَّةَ.", "chinese": "我理解大意。"}
            ],
        },
    },
]


DEMO_HTML = """
<article class="source-article" dir="rtl" lang="ar">
  <p class="source-kicker" dir="ltr">READING NOTE · 01</p>
  <h1>الْقِرَاءَةُ تَفْتَحُ نَافِذَةً</h1>
  <p class="source-lead">يَقْرَأُ الطَّالِبُ كِتَابًا جَدِيدًا فِي الْمَكْتَبَةِ، ثُمَّ يَكْتُبُ مَلَاحَظَاتِهِ عَنْ لُغَةِ الْعُلُومِ وَالِاقْتِصَادِ.</p>
  <p>يَرَى الطَّالِبُ أَنَّ الْقِرَاءَةَ الْيَوْمِيَّةَ تُسَاعِدُهُ عَلَى فَهْمِ النُّصُوصِ الْعَرَبِيَّةِ. وَكُلَّمَا فَهِمَ كَلِمَةً جَدِيدَةً، كَتَبَهَا فِي دَفْتَرِهِ.</p>
  <blockquote>كُلُّ كَلِمَةٍ تَفْهَمُهَا الْيَوْمَ تُصْبِحُ جِسْرًا إِلَى نَصٍّ جَدِيدٍ غَدًا.</blockquote>
</article>
"""


def _seed_builtin_lexicon(conn: sqlite3.Connection) -> None:
    count = conn.execute(
        "SELECT COUNT(*) FROM lexicon_entries WHERE source_kind = 'builtin'"
    ).fetchone()[0]
    if count:
        return
    now = utc_now()
    for item in BUILTIN_LEXICON:
        conn.execute(
            """
            INSERT INTO lexicon_entries (
                arabic, arabic_norm, lemma, lemma_norm, lemma_diacritized,
                root, pos, meaning_zh, usage_json, source_kind, source_label,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'builtin', ?, ?, ?)
            """,
            (
                item["arabic"],
                normalize_key(item["arabic"]),
                item["lemma"],
                normalize_key(item["lemma"]),
                item.get("lemma_diacritized", ""),
                item.get("root", ""),
                item.get("pos", ""),
                item["meaning_zh"],
                json.dumps(item.get("usage", {}), ensure_ascii=False),
                "内置示范词库",
                now,
                now,
            ),
        )


def _seed_demo_document(conn: sqlite3.Connection) -> None:
    exists = conn.execute("SELECT 1 FROM documents WHERE is_demo = 1 LIMIT 1").fetchone()
    if exists:
        conn.execute(
            "UPDATE documents SET html = ?, filename = ? WHERE is_demo = 1",
            (DEMO_HTML.strip(), "阿语阅读台 示范文稿"),
        )
        return
    now = utc_now()
    plain = (
        "الْقِرَاءَةُ تَفْتَحُ نَافِذَةً "
        "يَقْرَأُ الطَّالِبُ كِتَابًا جَدِيدًا فِي الْمَكْتَبَةِ، ثُمَّ يَكْتُبُ مَلَاحِظَاتِهِ "
        "عَنْ لُغَةِ الْعُلُومِ وَالِاقْتِصَادِ. يَرَى الطَّالِبُ أَنَّ الْقِرَاءَةَ الْيَوْمِيَّةَ "
        "تُسَاعِدُهُ عَلَى فَهْمِ النُّصُوصِ الْعَرَبِيَّةِ. وَكُلَّمَا فَهِمَ كَلِمَةً جَدِيدَةً، "
        "كَتَبَهَا فِي دَفْتَرِهِ. كُلُّ كَلِمَةٍ تَفْهَمُهَا الْيَوْمَ تُصْبِحُ جِسْرًا إِلَى نَصٍّ جَدِيدٍ غَدًا."
    )
    conn.execute(
        """
        INSERT INTO documents (
            title, filename, source_type, html, plain_text, word_count,
            glossary_count, is_demo, created_at, last_opened_at
        ) VALUES (?, ?, 'demo', ?, ?, ?, 10, 1, ?, ?)
        """,
        (
            "第一封阅读样张 · القراءة",
            "阿语阅读台 示范文稿",
            DEMO_HTML.strip(),
            plain,
            len(ARABIC_WORD_RE.findall(plain)),
            now,
            now,
        ),
    )


def normalize_key(value: str) -> str:
    """Normalize Arabic only for indexing; the original text is never changed."""
    value = value or ""
    translations = str.maketrans(
        {
            "أ": "ا",
            "إ": "ا",
            "آ": "ا",
            "ٱ": "ا",
            "ى": "ي",
            "ئ": "ي",
            "ؤ": "و",
            "ة": "ه",
        }
    )
    value = value.translate(translations)
    value = "".join(
        ch
        for ch in value
        if not (
            "\u064b" <= ch <= "\u065f"
            or ch in "\u0670\u0640\u06d6\u06d7\u06d8\u06d9\u06da\u06db\u06dc\u06df\u06e0\u06e1\u06e2\u06e3\u06e4\u06e7\u06e8\u06ea\u06eb\u06ec\u06ed"
        )
    )
    return " ".join(value.split()).strip()


def init_db() -> None:
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        _seed_builtin_lexicon(conn)
        _seed_demo_document(conn)
        conn.commit()
    finally:
        conn.close()


def rows_to_dicts(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]

