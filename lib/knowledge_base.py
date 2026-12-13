#!/usr/bin/env python3
"""
knowledge_base.py — SQLite knowledge store for weread-skill-plus

Tables:
  books       — book metadata + reading state
  highlights  — personal highlights  (/book/bookmarklist)
  reviews     — personal annotations (/review/list/mine)
  concepts    — LLM-extracted concept tags (cross-book connections)
  summaries   — cached daily/book summaries
  notes       — deep-dialogue reading notes (book notes & cross-book topic notes)
  note_chunks — section/paragraph chunks of notes for semantic recall
  sync_state  — incremental sync cursors

Default DB path: ~/.weread-skill-plus/knowledge.db
Override via env: WEREAD_KB_PATH
"""

import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import List, Optional


# ── Path ───────────────────────────────────────────────────────────────────

_SKILL_ROOT = Path(__file__).parent.parent  # lib/ → project root
DEFAULT_DB_PATH = _SKILL_ROOT / "data" / "knowledge.db"


def data_dir() -> Path:
    """数据目录的单一来源：key / 配置 / db 全走这里。
    WEREAD_DATA_DIR 环境变量优先——打包后由 launcher 落到 ~/.weread-skill-plus/
    （Path.home() 跨 Mac/Win 通用）；未设则项目根 data/，普通用法行为不变。"""
    env = os.environ.get("WEREAD_DATA_DIR")
    d = Path(env).expanduser() if env else _SKILL_ROOT / "data"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_db_path() -> Path:
    env = os.environ.get("WEREAD_KB_PATH")
    if env:
        return Path(env).expanduser()
    return data_dir() / "knowledge.db"


_SSL_CTX = None


def ssl_context():
    """所有 urllib HTTPS 请求共用的 SSL context（缓存一次）。
    优先用 certifi 的 CA bundle——修非系统 Python(Homebrew/python.org/pyenv)
    连 i.weread.qq.com 时 CERTIFICATE_VERIFY_FAILED（它们用 OpenSSL，不带根证书库；
    系统 /usr/bin/python3 走 LibreSSL+钥匙串才无此问题，curl 同样走系统证书）。
    没装 certifi 则回退系统默认 context（系统 python 本就能连）。"""
    global _SSL_CTX
    if _SSL_CTX is None:
        import ssl
        try:
            import certifi
            _SSL_CTX = ssl.create_default_context(cafile=certifi.where())
        except Exception:
            _SSL_CTX = ssl.create_default_context()
    return _SSL_CTX


@contextmanager
def _conn(db_path: Path = None):
    if db_path is None:
        db_path = get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ── Schema ─────────────────────────────────────────────────────────────────

_SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    book_id         TEXT PRIMARY KEY,
    title           TEXT NOT NULL DEFAULT '',
    author          TEXT NOT NULL DEFAULT '',
    category        TEXT NOT NULL DEFAULT '',
    cover           TEXT NOT NULL DEFAULT '',
    progress        INTEGER NOT NULL DEFAULT 0,
    finish_time     INTEGER,
    last_read_time  INTEGER,
    highlight_count INTEGER NOT NULL DEFAULT 0,
    review_count    INTEGER NOT NULL DEFAULT 0,
    updated_at      INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS highlights (
    highlight_id  TEXT PRIMARY KEY,
    book_id       TEXT NOT NULL REFERENCES books(book_id),
    content       TEXT NOT NULL,
    chapter_uid   INTEGER,
    chapter_title TEXT NOT NULL DEFAULT '',
    range_val     TEXT NOT NULL DEFAULT '',
    create_time   INTEGER,
    synced_at     INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_highlights_book    ON highlights(book_id);
CREATE INDEX IF NOT EXISTS idx_highlights_created ON highlights(create_time);

CREATE TABLE IF NOT EXISTS reviews (
    review_id     TEXT PRIMARY KEY,
    book_id       TEXT NOT NULL REFERENCES books(book_id),
    content       TEXT NOT NULL,
    abstract      TEXT NOT NULL DEFAULT '',
    chapter_uid   INTEGER,
    range_val     TEXT NOT NULL DEFAULT '',
    create_time   INTEGER,
    synced_at     INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reviews_book    ON reviews(book_id);
CREATE INDEX IF NOT EXISTS idx_reviews_created ON reviews(create_time);

CREATE TABLE IF NOT EXISTS concepts (
    concept_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    tag           TEXT NOT NULL,
    source_type   TEXT NOT NULL CHECK(source_type IN ('highlight', 'review')),
    source_id     TEXT NOT NULL,
    book_id       TEXT NOT NULL REFERENCES books(book_id),
    created_at    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_concepts_tag  ON concepts(tag);
CREATE INDEX IF NOT EXISTS idx_concepts_book ON concepts(book_id);

CREATE TABLE IF NOT EXISTS summaries (
    summary_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    summary_type  TEXT NOT NULL CHECK(summary_type IN ('daily', 'book_completion')),
    book_id       TEXT,
    date          TEXT,
    content       TEXT NOT NULL,
    created_at    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notes (
    note_id       TEXT PRIMARY KEY,
    kind          TEXT NOT NULL DEFAULT 'book' CHECK(kind IN ('book', 'topic')),
    title         TEXT NOT NULL,
    book_id       TEXT,
    related_books TEXT NOT NULL DEFAULT '[]',
    tags          TEXT NOT NULL DEFAULT '[]',
    content       TEXT NOT NULL,
    file_path     TEXT NOT NULL DEFAULT '',
    created_at    INTEGER NOT NULL,
    updated_at    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notes_book    ON notes(book_id);
CREATE INDEX IF NOT EXISTS idx_notes_kind    ON notes(kind);
CREATE INDEX IF NOT EXISTS idx_notes_updated ON notes(updated_at);

CREATE TABLE IF NOT EXISTS note_chunks (
    chunk_id    TEXT PRIMARY KEY,
    note_id     TEXT NOT NULL REFERENCES notes(note_id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL,
    section     TEXT NOT NULL DEFAULT '',
    content     TEXT NOT NULL,
    book_id     TEXT NOT NULL DEFAULT '',
    updated_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_note_chunks_note ON note_chunks(note_id);

CREATE TABLE IF NOT EXISTS embeddings (
    source_type TEXT NOT NULL,           -- 'highlight' | 'review' | 'note'
    source_id   TEXT NOT NULL,
    book_id     TEXT NOT NULL,
    model       TEXT NOT NULL,           -- which model produced this vector
    dim         INTEGER NOT NULL,
    vec         BLOB NOT NULL,           -- numpy float32 bytes
    created_at  INTEGER NOT NULL,
    PRIMARY KEY (source_type, source_id, model)
);
CREATE INDEX IF NOT EXISTS idx_embeddings_model ON embeddings(model);
CREATE INDEX IF NOT EXISTS idx_embeddings_book  ON embeddings(book_id);
"""


def _has_table(conn, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def init_db(db_path: Path = None):
    """Create all tables and indexes if they don't exist."""
    with _conn(db_path) as c:
        c.executescript(_SCHEMA)
        # 迁移：老库 reviews 表补 abstract 列（批注对应的划线原文）。幂等。
        cols = [r[1] for r in c.execute("PRAGMA table_info(reviews)").fetchall()]
        if "abstract" not in cols:
            c.execute("ALTER TABLE reviews ADD COLUMN abstract TEXT NOT NULL DEFAULT ''")
            # 清空 review 增量游标：下次同步会重新拉取所有批注以回填 abstract
            c.execute("DELETE FROM sync_state WHERE key LIKE 'review_synckey_%'")


# ── Books ──────────────────────────────────────────────────────────────────

def upsert_book(book: dict, db_path: Path = None):
    """Insert or update a book record. finish_time is never overwritten with NULL."""
    with _conn(db_path) as c:
        c.execute("""
            INSERT INTO books
              (book_id, title, author, category, cover,
               progress, finish_time, last_read_time,
               highlight_count, review_count, updated_at)
            VALUES (:book_id, :title, :author, :category, :cover,
                    :progress, :finish_time, :last_read_time,
                    :highlight_count, :review_count, :updated_at)
            ON CONFLICT(book_id) DO UPDATE SET
                title           = excluded.title,
                author          = excluded.author,
                category        = excluded.category,
                cover           = excluded.cover,
                progress        = excluded.progress,
                finish_time     = COALESCE(excluded.finish_time, books.finish_time),
                last_read_time  = excluded.last_read_time,
                highlight_count = excluded.highlight_count,
                review_count    = excluded.review_count,
                updated_at      = excluded.updated_at
        """, {
            "book_id":         book["book_id"],
            "title":           book.get("title", ""),
            "author":          book.get("author", ""),
            "category":        book.get("category", ""),
            "cover":           book.get("cover", ""),
            "progress":        book.get("progress", 0),
            "finish_time":     book.get("finish_time"),
            "last_read_time":  book.get("last_read_time"),
            "highlight_count": book.get("highlight_count", 0),
            "review_count":    book.get("review_count", 0),
            "updated_at":      int(time.time()),
        })


def get_book(book_id: str, db_path: Path = None) -> Optional[dict]:
    with _conn(db_path) as c:
        row = c.execute("SELECT * FROM books WHERE book_id=?", (book_id,)).fetchone()
        return dict(row) if row else None


def get_all_books(db_path: Path = None) -> List[dict]:
    with _conn(db_path) as c:
        return [dict(r) for r in c.execute("SELECT * FROM books").fetchall()]


def find_books(query: str = None, status: str = None, limit: int = 20,
               db_path: Path = None) -> List[dict]:
    """按书名/作者/book_id 查找或列出书架书籍，附带真实划线/批注/沉淀笔记计数。"""
    with _conn(db_path) as c:
        books = [dict(r) for r in c.execute("SELECT * FROM books").fetchall()]
        hc = dict(c.execute(
            "SELECT book_id, COUNT(*) FROM highlights GROUP BY book_id").fetchall())
        rc = dict(c.execute(
            "SELECT book_id, COUNT(*) FROM reviews GROUP BY book_id").fetchall())
        sc = set(r[0] for r in c.execute(
            "SELECT DISTINCT book_id FROM summaries "
            "WHERE summary_type='book_completion' AND book_id IS NOT NULL "
            "AND content NOT LIKE '[pending%'").fetchall())
        nc = {}
        if _has_table(c, "notes"):
            nc = dict(c.execute(
                "SELECT book_id, COUNT(*) FROM notes "
                "WHERE book_id IS NOT NULL GROUP BY book_id").fetchall())

    for b in books:
        bid = b["book_id"]
        b["highlight_count"] = hc.get(bid, 0)
        b["review_count"]    = rc.get(bid, 0)
        b["note_count"]      = nc.get(bid, 0)
        b["has_summary"]     = bid in sc

    if status == "finished":
        books = [b for b in books if b.get("finish_time")]
    elif status == "reading":
        books = [b for b in books if not b.get("finish_time") and (
            b["highlight_count"] > 0 or b["review_count"] > 0)]
    elif status == "noted":
        books = [b for b in books if b["note_count"] > 0 or b["has_summary"]]

    q = (query or "").strip().strip("《》\"' ")
    if q:
        q_low = q.lower()
        exact_id = [b for b in books if b["book_id"] == q]
        if exact_id:
            return exact_id
        exact_title = [b for b in books
                       if (b.get("title") or "").strip().lower() == q_low]
        if exact_title:
            return exact_title[:limit]
        books = [
            b for b in books
            if q_low in (b.get("title") or "").lower()
            or q_low in (b.get("author") or "").lower()
        ]
        # 优先标题前缀/命中，其次有划线/完读与最近阅读
        def match_key(b):
            t = (b.get("title") or "").lower()
            title_hit = 2 if t.startswith(q_low) else (1 if q_low in t else 0)
            engaged = 1 if (b.get("finish_time") or b["highlight_count"] > 0 or b["note_count"] > 0) else 0
            return (title_hit, engaged, b["note_count"], b["highlight_count"], b.get("last_read_time") or 0)
        books.sort(key=match_key, reverse=True)
    else:
        def list_key(b):
            engaged = 1 if (b.get("finish_time") or b["highlight_count"] > 0 or b["note_count"] > 0) else 0
            return (engaged, b.get("last_read_time") or 0, b.get("finish_time") or 0)
        books.sort(key=list_key, reverse=True)

    return books[:limit]


def get_book_concepts(book_id: str, db_path: Path = None) -> List[str]:
    """某本书的概念标签（去重，按支持划线数倒序）。"""
    with _conn(db_path) as c:
        rows = c.execute("""
            SELECT tag, COUNT(*) AS cnt FROM concepts
            WHERE book_id=? GROUP BY tag ORDER BY cnt DESC, tag ASC
        """, (book_id,)).fetchall()
        return [r[0] for r in rows]


def get_newly_finished_books(since_ts: int = None,
                              db_path: Path = None) -> List[dict]:
    """Return books where finish_time is set but no book_completion summary exists yet.

    since_ts: if given, only return books whose finish_time >= since_ts.
              Use this to avoid triggering summaries for books finished long ago
              on a cold start.
    """
    time_clause = "AND b.finish_time >= ?" if since_ts is not None else ""
    params = (since_ts,) if since_ts is not None else ()
    with _conn(db_path) as c:
        rows = c.execute(f"""
            SELECT b.* FROM books b
            WHERE b.finish_time IS NOT NULL
              {time_clause}
              AND NOT EXISTS (
                  SELECT 1 FROM summaries s
                  WHERE s.summary_type = 'book_completion'
                    AND s.book_id = b.book_id
              )
        """, params).fetchall()
        return [dict(r) for r in rows]


# ── Highlights ─────────────────────────────────────────────────────────────

def insert_highlight(h: dict, db_path: Path = None) -> bool:
    """Returns True if newly inserted, False if already existed."""
    with _conn(db_path) as c:
        cur = c.execute("""
            INSERT OR IGNORE INTO highlights
              (highlight_id, book_id, content, chapter_uid, chapter_title,
               range_val, create_time, synced_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            h["highlight_id"],
            h["book_id"],
            h["content"],
            h.get("chapter_uid"),
            h.get("chapter_title", ""),
            h.get("range_val", ""),
            h.get("create_time"),
            int(time.time()),
        ))
        return cur.rowcount > 0


def get_highlights_since(since_ts: int, db_path: Path = None) -> List[dict]:
    """Get highlights created after since_ts, with book title/author joined."""
    with _conn(db_path) as c:
        rows = c.execute("""
            SELECT h.*, b.title AS book_title, b.author AS book_author
            FROM highlights h
            JOIN books b ON h.book_id = b.book_id
            WHERE h.create_time > ?
            ORDER BY h.create_time ASC
        """, (since_ts,)).fetchall()
        return [dict(r) for r in rows]


def get_highlights_for_book(book_id: str, db_path: Path = None) -> List[dict]:
    with _conn(db_path) as c:
        rows = c.execute("""
            SELECT * FROM highlights WHERE book_id=? ORDER BY create_time ASC
        """, (book_id,)).fetchall()
        return [dict(r) for r in rows]


# ── Reviews ────────────────────────────────────────────────────────────────

def insert_review(r: dict, db_path: Path = None) -> bool:
    """Returns True if newly inserted, False if already existed."""
    with _conn(db_path) as c:
        cur = c.execute("""
            INSERT OR IGNORE INTO reviews
              (review_id, book_id, content, abstract, chapter_uid, range_val,
               create_time, synced_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            r["review_id"],
            r["book_id"],
            r["content"],
            r.get("abstract", ""),
            r.get("chapter_uid"),
            r.get("range_val", ""),
            r.get("create_time"),
            int(time.time()),
        ))
        return cur.rowcount > 0


def update_review_abstract(review_id: str, abstract: str, db_path: Path = None) -> None:
    """回填已存在批注的划线原文（仅当原值为空时写入），用于老数据补 abstract。"""
    if not abstract:
        return
    with _conn(db_path) as c:
        c.execute("UPDATE reviews SET abstract=? WHERE review_id=? AND abstract=''",
                  (abstract, review_id))


def get_reviews_since(since_ts: int, db_path: Path = None) -> List[dict]:
    """Get reviews created after since_ts, with book title/author joined."""
    with _conn(db_path) as c:
        rows = c.execute("""
            SELECT rv.*, b.title AS book_title, b.author AS book_author
            FROM reviews rv
            JOIN books b ON rv.book_id = b.book_id
            WHERE rv.create_time > ?
            ORDER BY rv.create_time ASC
        """, (since_ts,)).fetchall()
        return [dict(r) for r in rows]


def get_reviews_for_book(book_id: str, db_path: Path = None) -> List[dict]:
    with _conn(db_path) as c:
        rows = c.execute("""
            SELECT * FROM reviews WHERE book_id=? ORDER BY create_time ASC
        """, (book_id,)).fetchall()
        return [dict(r) for r in rows]


def get_random_record(before_ts: int, db_path: Path = None) -> Optional[dict]:
    """Pick one random record from history (before before_ts).
    Prefers reviews (user's own thoughts); falls back to highlights longer than 40 chars.
    """
    with _conn(db_path) as c:
        # 1. Try a random review first
        row = c.execute("""
            SELECT r.content, b.title AS book_title, b.author,
                   r.create_time, 'review' AS source_type
            FROM reviews r JOIN books b ON r.book_id = b.book_id
            WHERE r.create_time < ? AND length(r.content) > 10
            ORDER BY RANDOM() LIMIT 1
        """, (before_ts,)).fetchone()
        if row:
            return dict(row)
        # 2. Fall back to highlights with a minimum length to avoid fragments
        row = c.execute("""
            SELECT h.content, b.title AS book_title, b.author,
                   h.create_time, 'highlight' AS source_type
            FROM highlights h JOIN books b ON h.book_id = b.book_id
            WHERE h.create_time < ? AND length(h.content) > 40
            ORDER BY RANDOM() LIMIT 1
        """, (before_ts,)).fetchone()
        return dict(row) if row else None


# ── Concepts ───────────────────────────────────────────────────────────────

def insert_concepts(source_type: str, source_id: str, book_id: str,
                    tags: List[str], db_path: Path = None):
    """Store LLM-extracted concept tags for a highlight or review."""
    now = int(time.time())
    with _conn(db_path) as c:
        c.executemany("""
            INSERT INTO concepts (tag, source_type, source_id, book_id, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, [(tag.strip(), source_type, source_id, book_id, now) for tag in tags if tag.strip()])


def get_concept_highlights(tag: str, db_path: Path = None) -> List[dict]:
    """某概念关联的划线（跨书），供图谱点击概念时的侧栏。"""
    with _conn(db_path) as c:
        rows = c.execute("""
            SELECT DISTINCT h.content, b.title AS book_title, e.book_id
            FROM concepts e
            JOIN highlights h ON e.source_type='highlight' AND h.highlight_id=e.source_id
            JOIN books b ON e.book_id = b.book_id
            WHERE e.tag = ?
            ORDER BY b.title
        """, (tag,)).fetchall()
        return [dict(r) for r in rows]


def get_distinct_concept_tags(db_path: Path = None) -> List[str]:
    with _conn(db_path) as c:
        return [r[0] for r in c.execute("SELECT DISTINCT tag FROM concepts").fetchall()]


def get_books_needing_concepts(db_path: Path = None, include_done: bool = False,
                               finished_only: bool = True) -> List[dict]:
    """有划线、需要抽概念的书。
    finished_only=True（默认）：只抽已读完的，避免在读期间概念不稳、也省 API。
    include_done=False 只返回还没抽过的；True 返回全部（换模型重抽用）。"""
    cond = "EXISTS (SELECT 1 FROM highlights h WHERE h.book_id = b.book_id)"
    if finished_only:
        cond += " AND b.finish_time IS NOT NULL"
    if not include_done:
        cond += " AND NOT EXISTS (SELECT 1 FROM concepts cc WHERE cc.book_id = b.book_id)"
    with _conn(db_path) as c:
        rows = c.execute(f"SELECT b.* FROM books b WHERE {cond}").fetchall()
        return [dict(r) for r in rows]


def replace_book_concepts(book_id: str, concepts: List[dict], db_path: Path = None):
    """写入一本书的概念（先删旧、可重跑）。concepts: [{name, highlight_ids:[...]}]，
    每个概念按其支持划线落多行 concept↔highlight；无划线则落一条 book 级。"""
    now = int(time.time())
    with _conn(db_path) as c:
        c.execute("DELETE FROM concepts WHERE book_id=?", (book_id,))
        for con in concepts:
            name = (con.get("name") or "").strip()
            if not name:
                continue
            hids = con.get("highlight_ids") or []
            if hids:
                c.executemany("""
                    INSERT INTO concepts (tag, source_type, source_id, book_id, created_at)
                    VALUES (?, 'highlight', ?, ?, ?)
                """, [(name, h, book_id, now) for h in hids])
            else:
                c.execute("""
                    INSERT INTO concepts (tag, source_type, source_id, book_id, created_at)
                    VALUES (?, 'book', ?, ?, ?)
                """, (name, book_id, book_id, now))


def find_related_by_concepts(tags: List[str], exclude_book_id: str = None,
                              limit: int = 5, db_path: Path = None) -> List[dict]:
    """Find highlights/reviews from other books that share concept tags.

    Returns records sorted by number of matching tags (most overlap first).
    """
    if not tags:
        return []
    ph = ",".join("?" * len(tags))
    params = list(tags)
    exclude_clause = ""
    if exclude_book_id:
        exclude_clause = "AND c.book_id != ?"
        params.append(exclude_book_id)
    params.append(limit)
    with _conn(db_path) as c:
        rows = c.execute(f"""
            SELECT c.source_type, c.source_id, c.book_id,
                   b.title AS book_title,
                   GROUP_CONCAT(c.tag, ', ') AS matched_tags,
                   COUNT(*) AS match_count
            FROM concepts c
            JOIN books b ON c.book_id = b.book_id
            WHERE c.tag IN ({ph})
              {exclude_clause}
            GROUP BY c.source_id
            ORDER BY match_count DESC
            LIMIT ?
        """, params).fetchall()

        results = []
        for row in rows:
            r = dict(row)
            source = None
            with _conn(db_path) as c2:
                if r["source_type"] == "highlight":
                    source = c2.execute(
                        "SELECT content FROM highlights WHERE highlight_id=?",
                        (r["source_id"],)
                    ).fetchone()
                else:
                    source = c2.execute(
                        "SELECT content FROM reviews WHERE review_id=?",
                        (r["source_id"],)
                    ).fetchone()
            if source:
                r["content"] = source["content"]
            results.append(r)
        return results


# ── Keyword search (for cross-book echoes) ────────────────────────────────

def search_content(keyword: str, exclude_book_ids: List[str] = None,
                   before_ts: int = None, limit: int = 3,
                   db_path: Path = None) -> List[dict]:
    """LIKE search across highlights and reviews from other books.

    Returns list of dicts with: content, book_title, author, create_time,
    source_type ('highlight'|'review'), matched_kw.
    """
    pattern = f"%{keyword}%"
    exclude_clause = ""
    time_clause = ""
    base_params: List = [pattern]

    if exclude_book_ids:
        ph = ",".join("?" * len(exclude_book_ids))
        exclude_clause = f"AND h.book_id NOT IN ({ph})"
    if before_ts:
        time_clause = "AND h.create_time < ?"

    with _conn(db_path) as c:
        hl_params = list(base_params)
        if exclude_book_ids:
            hl_params.extend(exclude_book_ids)
        if before_ts:
            hl_params.append(before_ts)
        hl_params.append(limit)

        highlights = c.execute(f"""
            SELECT h.content, b.book_id, b.title AS book_title, b.author,
                   h.create_time, 'highlight' AS source_type
            FROM highlights h
            JOIN books b ON h.book_id = b.book_id
            WHERE h.content LIKE ?
              {exclude_clause.replace('h.book_id', 'h.book_id')}
              {time_clause}
            ORDER BY h.create_time DESC
            LIMIT ?
        """, hl_params).fetchall()

        rv_clause = exclude_clause.replace("h.book_id", "r.book_id")
        rv_time   = time_clause.replace("h.create_time", "r.create_time")
        rv_params = list(base_params)
        if exclude_book_ids:
            rv_params.extend(exclude_book_ids)
        if before_ts:
            rv_params.append(before_ts)
        rv_params.append(limit)

        reviews = c.execute(f"""
            SELECT r.content, b.book_id, b.title AS book_title, b.author,
                   r.create_time, 'review' AS source_type
            FROM reviews r
            JOIN books b ON r.book_id = b.book_id
            WHERE r.content LIKE ?
              {rv_clause}
              {rv_time}
            ORDER BY r.create_time DESC
            LIMIT ?
        """, rv_params).fetchall()

    results = []
    for row in list(highlights) + list(reviews):
        d = dict(row)
        d["matched_kw"] = keyword
        results.append(d)

    # 同时检索沉淀笔记切片（用户深聊后的个人观点），让无 embedding 环境也能召回笔记
    with _conn(db_path) as c:
        if _has_table(c, "note_chunks") and _has_table(c, "notes"):
            nc_params: List = [pattern]
            nc_excl = ""
            nc_time = ""
            if exclude_book_ids:
                ph = ",".join("?" * len(exclude_book_ids))
                nc_excl = f"AND (nc.book_id = '' OR nc.book_id NOT IN ({ph}))"
                nc_params.extend(exclude_book_ids)
            if before_ts:
                nc_time = "AND nc.updated_at < ?"
                nc_params.append(before_ts)
            nc_params.append(limit)
            note_rows = c.execute(f"""
                SELECT nc.content, nc.book_id,
                       COALESCE(NULLIF(b.title, ''), n.title, '') AS book_title,
                       COALESCE(b.author, '') AS author,
                       nc.updated_at AS create_time,
                       'note' AS source_type,
                       nc.note_id, n.kind AS note_kind, nc.section
                FROM note_chunks nc
                JOIN notes n ON nc.note_id = n.note_id
                LEFT JOIN books b ON nc.book_id = b.book_id
                WHERE nc.content LIKE ?
                  {nc_excl}
                  {nc_time}
                ORDER BY nc.updated_at DESC
                LIMIT ?
            """, nc_params).fetchall()
            for row in note_rows:
                d = dict(row)
                d["matched_kw"] = keyword
                results.insert(0, d)
    return results


# ── Deep-dialogue Reading Notes (沉淀笔记) ──────────────────────────────────

_FRONTMATTER_RE = re.compile(r"\A---\s*\n.*?\n---\s*\n?", re.DOTALL)
_HEADING_RE     = re.compile(r"^(?:#{1,4}\s+(.+?)\s*#*|【(.+?)】)\s*$")
_SENT_SPLIT_RE  = re.compile(r"(?<=[。！？.!?])\s*")


def _strip_frontmatter(text: str) -> str:
    return _FRONTMATTER_RE.sub("", (text or "").lstrip(), count=1).strip()


def _safe_note_slug(name: str, fallback: str = "note") -> str:
    s = re.sub(r'[/\\:*?"<>|\s]+', "-", (name or "").strip()).strip("-.")
    return s[:60] or fallback


def chunk_note_content(content: str, max_chars: int = 320) -> List[dict]:
    """把长沉淀笔记按小节与段落切成语义切片，适配中文 embedding 模型窗口。
    返回 [{section, content}, ...]。"""
    body = _strip_frontmatter(content)
    if not body:
        return []

    sections = []
    cur_section = ""
    buf = []

    for line in body.splitlines():
        m = _HEADING_RE.match(line.strip())
        if m:
            if buf:
                sections.append((cur_section, "\n".join(buf).strip()))
                buf = []
            cur_section = (m.group(1) or m.group(2) or "").strip()
        else:
            buf.append(line)
    if buf:
        sections.append((cur_section, "\n".join(buf).strip()))

    chunks: List[dict] = []

    def _emit(sec: str, txt: str):
        t = txt.strip()
        if not t:
            return
        if sec and not t.startswith(f"【{sec}】"):
            t = f"【{sec}】{t}"
        chunks.append({"section": sec, "content": t})

    for sec, sec_body in sections:
        if not sec_body:
            continue
        paras = [p.strip() for p in re.split(r"\n\s*\n", sec_body) if p.strip()]
        acc = ""
        for p in paras:
            # 过长单段先按句切分
            if len(p) > max_chars:
                if acc:
                    _emit(sec, acc); acc = ""
                sents = [s.strip() for s in _SENT_SPLIT_RE.split(p) if s.strip()]
                sub = ""
                for s in sents:
                    if sub and len(sub) + len(s) + 1 > max_chars:
                        _emit(sec, sub); sub = s
                    else:
                        sub = f"{sub} {s}".strip() if sub else s
                    while len(sub) > max_chars * 1.5:
                        _emit(sec, sub[:max_chars])
                        sub = sub[max_chars:].strip()
                if sub:
                    _emit(sec, sub)
                continue

            if acc and len(acc) + len(p) + 1 > max_chars:
                _emit(sec, acc)
                acc = p
            else:
                acc = f"{acc}\n{p}".strip() if acc else p
        if acc:
            _emit(sec, acc)

    # 过滤极短碎片，但保底至少留 1 条
    meaningful = [c for c in chunks if len(c["content"]) >= 12]
    if meaningful:
        return meaningful
    return chunks[:1] if chunks else [{"section": "", "content": body[:max_chars]}]


def notes_dir(db_path: Path = None) -> Path:
    """沉淀笔记的 Markdown 镜像目录：默认 data/notes/，自定义 db_path 时跟随其父目录。"""
    base = db_path.parent if db_path is not None else data_dir()
    d = base / "notes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _render_note_file(note: dict, book_title: str = "") -> str:
    title = (note["title"] or "").replace('"', '\\"')
    fm = [
        "---",
        f'note_id: "{note["note_id"]}"',
        f'kind: "{note["kind"]}"',
        f'title: "{title}"',
    ]
    if note.get("book_id"):
        fm.append(f'book_id: "{note["book_id"]}"')
    if book_title:
        bt = book_title.replace('"', '\\"')
        fm.append(f'book_title: "{bt}"')
    rel = note.get("related_books") or []
    if rel:
        fm.append("related_books:")
        for r in rel:
            fm.append(f'  - "{str(r).replace(chr(34), "")}"')
    tags = note.get("tags") or []
    if tags:
        fm.append("tags:")
        for t in tags:
            fm.append(f'  - "{str(t).replace(chr(34), "")}"')
    from datetime import datetime, timezone, timedelta
    ts = datetime.fromtimestamp(
        note["updated_at"], timezone(timedelta(hours=8))
    ).strftime("%Y-%m-%d %H:%M")
    fm.append(f'updated_at: "{ts}"')
    fm.append("---")
    return "\n".join(fm) + "\n\n" + note["content"].strip() + "\n"


def _hydrate_note(row) -> dict:
    d = dict(row)
    for k in ("related_books", "tags"):
        try:
            d[k] = json.loads(d.get(k) or "[]")
        except Exception:
            d[k] = []
    return d


def save_note(title: str, content: str, kind: str = "book",
              book_id: str = None, related_books: List[str] = None,
              tags: List[str] = None, note_id: str = None,
              sync_summary: bool = True, write_file: bool = True,
              db_path: Path = None) -> dict:
    """保存深聊沉淀笔记（支持单书笔记 kind='book' 与跨书专题笔记 kind='topic'）。
    同时：写 SQLite notes + 切块写 note_chunks + 清旧向量 + 落盘 Markdown 镜像。
    单书笔记默认同步更新 summaries(book_completion)，让导出与面板保持一致。"""
    init_db(db_path)
    clean_content = _strip_frontmatter(content)
    if not clean_content:
        raise ValueError("笔记内容为空")
    if kind not in ("book", "topic"):
        raise ValueError("kind 必须是 'book' 或 'topic'")

    now = int(time.time())
    clean_title = (title or "").strip()
    book_title = ""
    if book_id:
        b = get_book(book_id, db_path=db_path)
        if b:
            book_title = b.get("title") or ""
            if not clean_title:
                clean_title = book_title
    if not clean_title:
        clean_title = f"读书笔记-{now}"

    if not note_id:
        if kind == "book" and book_id:
            note_id = f"book_{book_id}"
        else:
            digest = hashlib.sha1(clean_title.encode("utf-8")).hexdigest()[:10]
            note_id = f"topic_{digest}"

    rel_list = [str(x).strip() for x in (related_books or []) if str(x).strip()]
    tag_list = [str(x).strip() for x in (tags or []) if str(x).strip()]

    existing = get_note(note_id, db_path=db_path)
    created_at = existing["created_at"] if existing else now

    file_path = ""
    if write_file:
        ndir = notes_dir(db_path)
        if existing and existing.get("file_path") and Path(existing["file_path"]).exists():
            fp = Path(existing["file_path"])
        else:
            prefix = "book" if kind == "book" else "topic"
            fname = f"{prefix}-{_safe_note_slug(clean_title, note_id)}.md"
            fp = ndir / fname
            if fp.exists() and (not existing or existing.get("file_path") != str(fp)):
                fp = ndir / f"{prefix}-{_safe_note_slug(clean_title, note_id)}-{note_id[-6:]}.md"
        file_path = str(fp)

    chunks = chunk_note_content(clean_content)
    chunk_book_id = book_id or ""

    with _conn(db_path) as c:
        c.execute("""
            INSERT INTO notes
              (note_id, kind, title, book_id, related_books, tags, content,
               file_path, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(note_id) DO UPDATE SET
                kind          = excluded.kind,
                title         = excluded.title,
                book_id       = excluded.book_id,
                related_books = excluded.related_books,
                tags          = excluded.tags,
                content       = excluded.content,
                file_path     = excluded.file_path,
                updated_at    = excluded.updated_at
        """, (
            note_id, kind, clean_title, book_id,
            json.dumps(rel_list, ensure_ascii=False),
            json.dumps(tag_list, ensure_ascii=False),
            clean_content, file_path, created_at, now,
        ))
        # 清掉该笔记的旧切片与旧向量，避免编辑后留下幽灵召回
        c.execute("DELETE FROM note_chunks WHERE note_id=?", (note_id,))
        c.execute(
            "DELETE FROM embeddings WHERE source_type='note' AND (source_id=? OR source_id LIKE ?)",
            (note_id, f"{note_id}#%"),
        )
        for idx, ch in enumerate(chunks):
            c.execute("""
                INSERT INTO note_chunks
                  (chunk_id, note_id, chunk_index, section, content, book_id, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                f"{note_id}#{idx}", note_id, idx,
                ch["section"], ch["content"], chunk_book_id, now,
            ))

    if kind == "book" and book_id and sync_summary:
        save_summary("book_completion", clean_content, book_id=book_id, db_path=db_path)

    note_obj = {
        "note_id": note_id,
        "kind": kind,
        "title": clean_title,
        "book_id": book_id,
        "book_title": book_title,
        "related_books": rel_list,
        "tags": tag_list,
        "content": clean_content,
        "file_path": file_path,
        "created_at": created_at,
        "updated_at": now,
        "chunk_count": len(chunks),
    }

    if write_file and file_path:
        Path(file_path).write_text(_render_note_file(note_obj, book_title=book_title), encoding="utf-8")

    return note_obj


def get_note(note_id: str, db_path: Path = None) -> Optional[dict]:
    with _conn(db_path) as c:
        if not _has_table(c, "notes"):
            return None
        row = c.execute("SELECT * FROM notes WHERE note_id=?", (note_id,)).fetchone()
        return _hydrate_note(row) if row else None


def find_note(query: str, db_path: Path = None) -> Optional[dict]:
    """按 note_id、精确标题或模糊标题找一条笔记。"""
    q = (query or "").strip().strip("《》\"' ")
    if not q:
        return None
    with _conn(db_path) as c:
        if not _has_table(c, "notes"):
            return None
        row = c.execute("SELECT * FROM notes WHERE note_id=?", (q,)).fetchone()
        if row:
            return _hydrate_note(row)
        row = c.execute(
            "SELECT * FROM notes WHERE lower(title)=lower(?) ORDER BY updated_at DESC LIMIT 1",
            (q,),
        ).fetchone()
        if row:
            return _hydrate_note(row)
        row = c.execute(
            "SELECT * FROM notes WHERE title LIKE ? ORDER BY updated_at DESC LIMIT 1",
            (f"%{q}%",),
        ).fetchone()
        return _hydrate_note(row) if row else None


def get_notes_for_book(book_id: str, db_path: Path = None) -> List[dict]:
    with _conn(db_path) as c:
        if not _has_table(c, "notes"):
            return []
        rows = c.execute(
            "SELECT * FROM notes WHERE book_id=? ORDER BY updated_at DESC",
            (book_id,),
        ).fetchall()
        return [_hydrate_note(r) for r in rows]


def list_notes(kind: str = None, book_id: str = None, limit: int = 50,
               db_path: Path = None) -> List[dict]:
    with _conn(db_path) as c:
        if not _has_table(c, "notes"):
            return []
        clauses, params = [], []
        if kind:
            clauses.append("n.kind=?")
            params.append(kind)
        if book_id:
            clauses.append("n.book_id=?")
            params.append(book_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        rows = c.execute(f"""
            SELECT n.*, COALESCE(b.title, '') AS book_title
            FROM notes n
            LEFT JOIN books b ON n.book_id = b.book_id
            {where}
            ORDER BY n.updated_at DESC
            LIMIT ?
        """, params).fetchall()
        return [_hydrate_note(r) for r in rows]


def get_note_chunks(note_id: str, db_path: Path = None) -> List[dict]:
    with _conn(db_path) as c:
        if not _has_table(c, "note_chunks"):
            return []
        rows = c.execute("""
            SELECT 'note' AS source_type, chunk_id AS source_id,
                   content, book_id, note_id, section
            FROM note_chunks
            WHERE note_id=?
            ORDER BY chunk_index ASC
        """, (note_id,)).fetchall()
        return [dict(r) for r in rows]


def delete_note(note_id: str, db_path: Path = None) -> bool:
    existing = get_note(note_id, db_path=db_path)
    if not existing:
        return False
    with _conn(db_path) as c:
        c.execute(
            "DELETE FROM embeddings WHERE source_type='note' AND (source_id=? OR source_id LIKE ?)",
            (note_id, f"{note_id}#%"),
        )
        c.execute("DELETE FROM note_chunks WHERE note_id=?", (note_id,))
        c.execute("DELETE FROM notes WHERE note_id=?", (note_id,))
    fp = existing.get("file_path")
    if fp and Path(fp).exists():
        try:
            Path(fp).unlink()
        except OSError:
            pass
    return True


# ── Summaries ──────────────────────────────────────────────────────────────

def save_summary(summary_type: str, content: str,
                 book_id: str = None, date: str = None,
                 db_path: Path = None):
    """Upsert: 一本书（或一天）只保留一条最新总结，避免重复堆积。"""
    with _conn(db_path) as c:
        if book_id is not None:
            c.execute("DELETE FROM summaries WHERE summary_type=? AND book_id=?",
                      (summary_type, book_id))
        elif date is not None:
            c.execute("DELETE FROM summaries WHERE summary_type=? AND date=?",
                      (summary_type, date))
        c.execute("""
            INSERT INTO summaries (summary_type, book_id, date, content, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (summary_type, book_id, date, content, int(time.time())))


def get_latest_summary(summary_type: str, book_id: str = None,
                        date: str = None, db_path: Path = None) -> Optional[dict]:
    """最新的真实总结。忽略 [pending 占位记录（视为无总结）。"""
    with _conn(db_path) as c:
        row = c.execute("""
            SELECT * FROM summaries
            WHERE summary_type = ?
              AND (book_id IS NULL OR book_id = ?)
              AND (date IS NULL OR date = ?)
              AND content NOT LIKE '[pending%'
            ORDER BY created_at DESC LIMIT 1
        """, (summary_type, book_id, date)).fetchone()
        return dict(row) if row else None


def get_books_needing_summary(db_path: Path = None, include_done: bool = False) -> List[dict]:
    """读完的书。include_done=False 只返回尚无真实总结的；True 返回全部（换模型重生成用）。
    「读后总结」顾名思义只对读完的书；在读的书（仅有划线）不计入。"""
    cond = "b.finish_time IS NOT NULL"
    if not include_done:
        cond += (" AND NOT EXISTS (SELECT 1 FROM summaries s WHERE s.summary_type='book_completion'"
                 " AND s.book_id=b.book_id AND s.content NOT LIKE '[pending%')")
    with _conn(db_path) as c:
        rows = c.execute(
            f"SELECT b.* FROM books b WHERE {cond} "
            "ORDER BY b.finish_time DESC NULLS LAST, b.last_read_time DESC").fetchall()
        return [dict(r) for r in rows]


def load_book_embeddings(book_id: str, model: str, source_type: str = "highlight",
                         db_path: Path = None) -> List[dict]:
    """某本书某类型的向量（提取式速览用）。返回 source_id / vec / content。"""
    with _conn(db_path) as c:
        rows = c.execute("""
            SELECT e.source_id, e.vec,
                   COALESCE(h.content, r.content) AS content
            FROM embeddings e
            LEFT JOIN highlights h ON e.source_type='highlight' AND h.highlight_id=e.source_id
            LEFT JOIN reviews   r ON e.source_type='review'    AND r.review_id=e.source_id
            WHERE e.book_id=? AND e.model=? AND e.source_type=?
        """, (book_id, model, source_type)).fetchall()
        return [dict(r) for r in rows]


# ── Sync State ─────────────────────────────────────────────────────────────

def get_sync_state(key: str, default: str = None, db_path: Path = None) -> Optional[str]:
    with _conn(db_path) as c:
        row = c.execute("SELECT value FROM sync_state WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default


def set_sync_state(key: str, value: str, db_path: Path = None):
    with _conn(db_path) as c:
        c.execute("""
            INSERT INTO sync_state (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """, (key, str(value)))


# ── Embeddings (optional semantic layer) ─────────────────────────────────────

def upsert_embedding(source_type: str, source_id: str, book_id: str,
                     model: str, dim: int, vec_blob: bytes, db_path: Path = None):
    """Store one vector (float32 bytes). Overwrites if same (source, model)."""
    with _conn(db_path) as c:
        c.execute("""
            INSERT OR REPLACE INTO embeddings
              (source_type, source_id, book_id, model, dim, vec, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (source_type, source_id, book_id, model, dim, vec_blob, int(time.time())))


def count_embeddings(model: str = None, db_path: Path = None) -> int:
    with _conn(db_path) as c:
        if model:
            return c.execute("SELECT COUNT(*) FROM embeddings WHERE model=?",
                             (model,)).fetchone()[0]
        return c.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0]


def get_primary_model(db_path: Path = None) -> Optional[str]:
    """Model name with the most stored vectors. Lets read-only consumers
    (web insight endpoints) use embeddings without a runtime embedding source."""
    with _conn(db_path) as c:
        row = c.execute("""
            SELECT model FROM embeddings
            GROUP BY model ORDER BY COUNT(*) DESC LIMIT 1
        """).fetchone()
        return row["model"] if row else None


def count_sources(db_path: Path = None) -> int:
    """Total embeddable records (highlights + reviews + note_chunks)."""
    with _conn(db_path) as c:
        h = c.execute("SELECT COUNT(*) FROM highlights").fetchone()[0]
        r = c.execute("SELECT COUNT(*) FROM reviews").fetchone()[0]
        n = c.execute("SELECT COUNT(*) FROM note_chunks").fetchone()[0] if _has_table(c, "note_chunks") else 0
        return h + r + n


def get_sources_missing_embedding(model: str, limit: int = None,
                                  db_path: Path = None) -> List[dict]:
    """Highlights/reviews/note_chunks that have no embedding for the given model yet."""
    with _conn(db_path) as c:
        has_notes = _has_table(c, "note_chunks")
        q = """
            SELECT 'highlight' AS source_type, h.highlight_id AS source_id,
                   h.content AS content, h.book_id AS book_id
            FROM highlights h
            WHERE NOT EXISTS (
                SELECT 1 FROM embeddings e
                WHERE e.source_type='highlight' AND e.source_id=h.highlight_id AND e.model=?)
            UNION ALL
            SELECT 'review', r.review_id, r.content, r.book_id
            FROM reviews r
            WHERE NOT EXISTS (
                SELECT 1 FROM embeddings e
                WHERE e.source_type='review' AND e.source_id=r.review_id AND e.model=?)
        """
        params: List = [model, model]
        if has_notes:
            q += """
                UNION ALL
                SELECT 'note', nc.chunk_id, nc.content, nc.book_id
                FROM note_chunks nc
                WHERE NOT EXISTS (
                    SELECT 1 FROM embeddings e
                    WHERE e.source_type='note' AND e.source_id=nc.chunk_id AND e.model=?)
            """
            params.append(model)
        if limit:
            q += " LIMIT ?"
            params.append(limit)
        return [dict(r) for r in c.execute(q, params).fetchall()]


def load_search_embeddings(model: str, exclude_book_ids: List[str] = None,
                           before_ts: int = None, include_notes: bool = True,
                           require_book: bool = False,
                           db_path: Path = None) -> List[dict]:
    """Load stored vectors (for a model) joined with their source content/book/note.

    Returns dicts: source_type, source_id, book_id, vec(bytes), book_title,
    author, content, create_time, note_id, note_kind, section.
    """
    with _conn(db_path) as c:
        has_notes = include_notes and _has_table(c, "note_chunks") and _has_table(c, "notes")
        clauses = ["e.model = ?"]
        params: List = [model]
        if not has_notes:
            clauses.append("e.source_type IN ('highlight', 'review')")
        if exclude_book_ids:
            ph = ",".join("?" * len(exclude_book_ids))
            if has_notes:
                clauses.append(f"(e.book_id = '' OR e.book_id NOT IN ({ph}))")
            else:
                clauses.append(f"e.book_id NOT IN ({ph})")
            params.extend(exclude_book_ids)
        if require_book:
            clauses.append("b.book_id IS NOT NULL")

        if has_notes:
            clauses.append("COALESCE(h.content, r.content, nc.content) IS NOT NULL")
            if before_ts:
                clauses.append("COALESCE(h.create_time, r.create_time, nc.updated_at) < ?")
                params.append(before_ts)
            where = " AND ".join(clauses)
            q = f"""
                SELECT e.source_type, e.source_id, e.book_id, e.vec,
                       COALESCE(NULLIF(b.title, ''), n.title, '') AS book_title,
                       COALESCE(b.author, '') AS author,
                       COALESCE(h.content, r.content, nc.content) AS content,
                       COALESCE(h.create_time, r.create_time, nc.updated_at) AS create_time,
                       COALESCE(nc.note_id, '') AS note_id,
                       COALESCE(n.kind, '') AS note_kind,
                       COALESCE(nc.section, '') AS section
                FROM embeddings e
                LEFT JOIN books b        ON e.book_id = b.book_id
                LEFT JOIN highlights h   ON e.source_type='highlight' AND h.highlight_id=e.source_id
                LEFT JOIN reviews r      ON e.source_type='review'    AND r.review_id=e.source_id
                LEFT JOIN note_chunks nc ON e.source_type='note'      AND nc.chunk_id=e.source_id
                LEFT JOIN notes n        ON nc.note_id = n.note_id
                WHERE {where}
            """
        else:
            clauses.append("COALESCE(h.content, r.content) IS NOT NULL")
            if before_ts:
                clauses.append("COALESCE(h.create_time, r.create_time) < ?")
                params.append(before_ts)
            where = " AND ".join(clauses)
            q = f"""
                SELECT e.source_type, e.source_id, e.book_id, e.vec,
                       b.title AS book_title, b.author AS author,
                       COALESCE(h.content, r.content) AS content,
                       COALESCE(h.create_time, r.create_time) AS create_time,
                       '' AS note_id, '' AS note_kind, '' AS section
                FROM embeddings e
                JOIN books b ON e.book_id = b.book_id
                LEFT JOIN highlights h ON e.source_type='highlight' AND h.highlight_id=e.source_id
                LEFT JOIN reviews   r ON e.source_type='review'    AND r.review_id=e.source_id
                WHERE {where}
            """
        return [dict(r) for r in c.execute(q, params).fetchall()]


# ── CLI ────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    db_path = get_db_path()
    init_db(db_path)
    print(f"OK: database initialized at {db_path}")

    # Quick stats
    with _conn(db_path) as c:
        stats = {
            "books":      c.execute("SELECT COUNT(*) FROM books").fetchone()[0],
            "highlights": c.execute("SELECT COUNT(*) FROM highlights").fetchone()[0],
            "reviews":    c.execute("SELECT COUNT(*) FROM reviews").fetchone()[0],
            "notes":      c.execute("SELECT COUNT(*) FROM notes").fetchone()[0] if _has_table(c, "notes") else 0,
            "concepts":   c.execute("SELECT COUNT(*) FROM concepts").fetchone()[0],
            "summaries":  c.execute("SELECT COUNT(*) FROM summaries").fetchone()[0],
        }
    for k, v in stats.items():
        print(f"  {k}: {v}")
