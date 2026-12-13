#!/usr/bin/env python3
"""weread CLI —— 微信读书个人阅读外脑统一命令入口（与 Skill、Web 共享同一套 lib 与 knowledge.db）。

核心用法：
    weread status                           检查 Key、知识库、沉淀笔记与向量索引状态
    weread sync [--force]                   增量/全量同步微信读书并补建向量索引
    weread books [关键词]                   列出或搜索书架上的书（附划线/批注/沉淀数）
    weread book "<书名或book_id>"            拉取单书完整深聊上下文（批注/划线/已有沉淀/跨书呼应）
    weread recall "<想法或问题>"            语义召回相关沉淀笔记、批注与划线
    weread note save --book|--topic ...     保存深聊沉淀笔记并立即向量化，参与后续召回
    weread note list / show / delete        管理已沉淀的单书与跨书专题笔记
    weread concepts [--extract]             概念地图（概念簇 + 最强关联）
    weread export --out <vault 目录>        导出为 Obsidian markdown（含书与专题沉淀）
    weread ima [--list | --kb <名称>]       增量同步「读完」的书到腾讯 ima 知识库

可 `| pbcopy`，或被 Claude Code / OpenClaw / Cursor / Alfred / Raycast / Obsidian 等调用。
"""
import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "lib"))

CHINA_TZ = timezone(timedelta(hours=8))

MIN_SIM = 0.60  # 召回相关度下限：宁缺毋滥。对沉淀笔记与批注按提权后有效分判定，
                # 避免高含金量个人思考在阈值边缘被误筛；纯关键词回退无 similarity 时不过滤。

_TYPE_LABELS = {
    "note":      "沉淀笔记",
    "review":    "批注",
    "highlight": "划线",
}


def _fmt_ts(ts):
    if not ts:
        return ""
    return datetime.fromtimestamp(int(ts), CHINA_TZ).strftime("%Y-%m-%d")


def _fmt_ts_full(ts):
    if not ts:
        return ""
    return datetime.fromtimestamp(int(ts), CHINA_TZ).strftime("%Y-%m-%d %H:%M")


def _split_csv(raw):
    if not raw:
        return []
    return [x.strip().strip("《》") for x in re.split(r"[,，、;；]+", raw) if x.strip()]


def _source_label(item):
    st = item.get("source_type")
    if st == "note":
        kind = "专题沉淀" if item.get("note_kind") == "topic" else "沉淀笔记"
        sec = item.get("section")
        return f"{kind}·{sec}" if sec else kind
    return _TYPE_LABELS.get(st, "划线")


def _format_ref(item):
    st = item.get("source_type")
    title = item.get("book_title") or ""
    if st == "note" and item.get("note_kind") == "topic":
        return f"专题「{title}」"
    return f"《{title}》"


def _detect_api_key():
    from knowledge_base import data_dir
    key_file = data_dir() / "api_key"
    if key_file.exists() and key_file.read_text(encoding="utf-8").strip():
        return True, str(key_file)
    if os.environ.get("WEREAD_API_KEY", "").strip():
        return True, "env:WEREAD_API_KEY"
    env_path = _ROOT / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("WEREAD_API_KEY=") and line.split("=", 1)[1].strip():
                return True, str(env_path)
    return False, None


# ── status / sync ──────────────────────────────────────────────────────────

def _status(args):
    from knowledge_base import (
        init_db, _conn, get_db_path, get_sync_state,
        count_sources, count_embeddings, get_primary_model,
    )
    init_db()
    db_path = get_db_path()
    has_key, key_source = _detect_api_key()

    with _conn(db_path) as c:
        books_total    = c.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        books_finished = c.execute("SELECT COUNT(*) FROM books WHERE finish_time IS NOT NULL").fetchone()[0]
        books_reading  = c.execute("""
            SELECT COUNT(*) FROM books b
            WHERE b.finish_time IS NULL
              AND (EXISTS (SELECT 1 FROM highlights h WHERE h.book_id = b.book_id)
                OR EXISTS (SELECT 1 FROM reviews r WHERE r.book_id = b.book_id))
        """).fetchone()[0]
        highlights = c.execute("SELECT COUNT(*) FROM highlights").fetchone()[0]
        reviews    = c.execute("SELECT COUNT(*) FROM reviews").fetchone()[0]
        notes_book = c.execute("SELECT COUNT(*) FROM notes WHERE kind='book'").fetchone()[0]
        notes_topic = c.execute("SELECT COUNT(*) FROM notes WHERE kind='topic'").fetchone()[0]
        summaries  = c.execute(
            "SELECT COUNT(*) FROM summaries WHERE summary_type='book_completion' AND content NOT LIKE '[pending%'"
        ).fetchone()[0]
        concepts   = c.execute("SELECT COUNT(DISTINCT tag) FROM concepts").fetchone()[0]

    last_sync_raw = get_sync_state("last_sync_ts")
    last_sync_ts = int(last_sync_raw) if last_sync_raw else None

    import importlib.util
    from embedding import _load_api_config
    api_embed_cfg = _load_api_config()
    has_local_embed = (
        importlib.util.find_spec("fastembed") is not None
        and importlib.util.find_spec("numpy") is not None
    )
    runtime_embed = bool(api_embed_cfg or has_local_embed)
    stored_model = get_primary_model()
    embed_model = (
        (api_embed_cfg["model"] if api_embed_cfg else None)
        or stored_model
        or ("BAAI/bge-small-zh-v1.5" if has_local_embed else None)
    )
    total_src = count_sources()
    have_vec = count_embeddings(stored_model or embed_model) if (stored_model or embed_model) else 0

    info = {
        "skill_dir": str(_ROOT),
        "db_path": str(db_path),
        "api_key_configured": has_key,
        "api_key_source": key_source,
        "last_sync_ts": last_sync_ts,
        "last_sync": _fmt_ts_full(last_sync_ts),
        "books": {"total": books_total, "finished": books_finished, "reading": books_reading},
        "highlights": highlights,
        "reviews": reviews,
        "notes": {"book": notes_book, "topic": notes_topic, "total": notes_book + notes_topic},
        "summaries": summaries,
        "concept_tags": concepts,
        "embedding": {
            "runtime_available": runtime_embed,
            "model": embed_model,
            "embedded": have_vec,
            "total_sources": total_src,
            "pending": max(0, total_src - have_vec),
        },
    }

    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return

    out = [
        "## 微信读书知识库状态",
        "",
        f"- **API Key**：{'已配置 (' + key_source + ')' if has_key else '未配置（到 https://weread.qq.com/r/weread-skills 获取并写入 data/api_key）'}",
        f"- **数据库**：`{db_path}`",
        f"- **上次同步**：{info['last_sync'] or '尚未同步'}",
        f"- **书架**：{books_total} 本（读完 {books_finished} · 在读 {books_reading}）",
        f"- **阅读记录**：{highlights} 条划线 · {reviews} 条批注 · {notes_book + notes_topic} 篇沉淀笔记（单书 {notes_book} / 专题 {notes_topic}）· {summaries} 篇读后总结 · {concepts} 个概念",
    ]
    if embed_model:
        runtime_tag = "可用" if runtime_embed else "仅已有向量（当前环境未装 fastembed/API）"
        out.append(f"- **语义索引**：{embed_model}（{runtime_tag} · 已嵌入 {have_vec}/{total_src}）")
    else:
        out.append("- **语义索引**：未启用（当前走关键词检索；`pip install fastembed` 或配 `data/embedding.json` 可升级语义召回）")
    print("\n".join(out))


def _sync(args):
    from sync import sync_all
    res = sync_all(force=args.force, verbose=not args.json)
    embedded = 0
    if not args.no_embed:
        try:
            from embedding import backfill
            embedded = backfill(verbose=not args.json)
        except Exception as e:
            if not args.json:
                print(f"[sync] 跳过语义索引更新：{e}", file=sys.stderr)
    out = {**res, "embedded": embedded}
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(f"同步完成：检查 {res['books_checked']} 本书，新增 {res['new_highlights']} 条划线、"
              f"{res['new_reviews']} 条批注，补建向量 {embedded} 条。")


# ── books / book (深聊上下文包) ────────────────────────────────────────────

def _books(args):
    from knowledge_base import init_db, find_books
    init_db()
    status = None if args.status == "all" else args.status
    rows = find_books(query=args.query, status=status, limit=args.limit)
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    if not rows:
        hint = f"「{args.query}」" if args.query else ""
        print(f"没有找到匹配的书{hint}。")
        return
    title = f"## 书架检索「{args.query}」· {len(rows)} 本" if args.query else f"## 最近活跃书籍 · {len(rows)} 本"
    out = [title, ""]
    for b in rows:
        st = f"读完 {_fmt_ts(b['finish_time'])}" if b.get("finish_time") else (
            "在读" if (b["highlight_count"] or b["review_count"]) else "未读")
        meta = [st, f"{b['highlight_count']} 划线", f"{b['review_count']} 批注"]
        if b["note_count"]:
            meta.append(f"{b['note_count']} 沉淀")
        elif b["has_summary"]:
            meta.append("有总结")
        author = f" · {b['author']}" if b.get("author") else ""
        out.append(f"- **《{b['title']}》**{author} (`{b['book_id']}`) — {' · '.join(meta)}")
    print("\n".join(out))


def _sample_highlights(hls, max_n):
    if not max_n or len(hls) <= max_n:
        return hls, False
    step = len(hls) / float(max_n)
    return [hls[int(i * step)] for i in range(max_n)], True


def _book(args):
    """拉取单本书的完整深聊上下文：元信息 + 已有沉淀/总结 + 概念 + 全部批注 + 分章划线 + 跨书呼应。"""
    from knowledge_base import (
        init_db, find_books, get_highlights_for_book, get_reviews_for_book,
        get_latest_summary, get_notes_for_book, get_book_concepts,
    )
    init_db()
    matches = find_books(query=args.query, limit=6)
    if not matches:
        print(f"书架里没有找到与「{args.query}」匹配的书。可先运行 `weread sync` 或 `weread books` 查看书架。", file=sys.stderr)
        sys.exit(1)

    b = matches[0]
    bid = b["book_id"]
    others = matches[1:] if len(matches) > 1 and matches[0]["book_id"] != args.query else []

    hls_all = get_highlights_for_book(bid)
    revs = get_reviews_for_book(bid)
    notes = get_notes_for_book(bid)
    summ = get_latest_summary("book_completion", book_id=bid)
    tags = get_book_concepts(bid)

    echoes = []
    if args.echoes > 0:
        try:
            from embedding import book_cross_echoes
            echoes = book_cross_echoes(bid, max_results=args.echoes)
        except Exception:
            echoes = []

    max_hl = None if args.all else args.max_highlights
    hls_shown, sampled = _sample_highlights(hls_all, max_hl)

    payload = {
        "book": b,
        "concepts": tags,
        "notes": notes,
        "summary": summ["content"] if summ else None,
        "reviews": revs,
        "highlights": hls_shown,
        "highlights_total": len(hls_all),
        "highlights_sampled": sampled,
        "cross_book_echoes": echoes,
        "other_candidates": [
            {"book_id": x["book_id"], "title": x["title"], "author": x.get("author", "")}
            for x in others[:4]
        ],
    }

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    status_str = f"读完于 {_fmt_ts(b['finish_time'])}" if b.get("finish_time") else (
        "在读" if (hls_all or revs) else "未开始")
    meta = " · ".join(x for x in [b.get("author"), b.get("category"), status_str] if x)
    out = [
        f"# 《{b.get('title')}》",
        f"> {meta} · `book_id={bid}` · {len(hls_all)} 划线 · {len(revs)} 批注 · {len(notes)} 沉淀笔记",
        "",
    ]
    if others:
        cands = "、".join(f"《{x['title']}》(`{x['book_id']}`)" for x in others[:3])
        out += [f"> 其他相近候选：{cands}", ""]
    if tags:
        out += [f"**本书概念**：{' · '.join(tags[:16])}", ""]

    if notes:
        out.append(f"## 已有沉淀笔记（{len(notes)}）")
        out.append("")
        for n in notes:
            out.append(f"### {n['title']} (`{n['note_id']}` · 更新于 {_fmt_ts(n['updated_at'])})")
            out.append("")
            out.append(n["content"].strip())
            out.append("")
    elif summ and summ.get("content"):
        out += ["## 已有读后总结", "", summ["content"].strip(), ""]

    if revs:
        out += [f"## 我的批注 / 想法（{len(revs)}，权重最高）", ""]
        for r in revs:
            abs_txt = " ".join((r.get("abstract") or "").split())
            rev_txt = " ".join((r.get("content") or "").split())
            if abs_txt:
                out.append(f"> 原文：{abs_txt}")
            out.append(f"- **批注**：{rev_txt}")
            out.append("")

    if hls_shown:
        hdr = f"## 个人划线（展示 {len(hls_shown)}/{len(hls_all)} 条" + (
            "，按全书均匀采样；传 `--all` 查看全部）" if sampled else "）")
        out.append(hdr)
        cur_ch = object()
        for h in hls_shown:
            ch = h.get("chapter_title") or ""
            if ch != cur_ch:
                cur_ch = ch
                out += ["", f"### {ch}"] if ch else [""]
            out.append(f"- {' '.join((h.get('content') or '').split())}")
        out.append("")
    else:
        out += ["## 个人划线", "", "（本书暂无划线）", ""]

    if echoes:
        out += [f"## 跨书呼应与过往沉淀（{len(echoes)} 条，供对话参照）", ""]
        for e in echoes:
            label = _source_label(e)
            ref = _format_ref(e)
            sim = f" · {round(e['similarity'] * 100)}%" if e.get("similarity") is not None else ""
            days = f" · {e['days_ago']} 天前" if e.get("days_ago") is not None else ""
            txt = " ".join((e.get("content") or "").split())
            if len(txt) > 220:
                txt = txt[:220] + "…"
            out.append(f"- **{ref}**（{label}{days}{sim}）")
            out.append(f"  > {txt}")
            if e.get("anchor_content"):
                anc = " ".join(e["anchor_content"].split())
                if len(anc) > 100:
                    anc = anc[:100] + "…"
                out.append(f"  ↳ 呼应本书：{anc}")
        out.append("")

    print("\n".join(out).rstrip())


# ── recall ─────────────────────────────────────────────────────────────────

def _recall(args):
    from knowledge_base import init_db
    from embedding import explore_search, _source_boost
    init_db()
    stypes = None if args.type == "all" else [args.type]
    r = explore_search(args.query, limit=args.limit, source_types=stypes)
    raw_hl = r.get("highlights", [])

    filtered = []
    for h in raw_hl:
        sim = h.get("similarity")
        if sim is None:
            # 关键词回退模式没有 similarity，直接保留
            filtered.append(h)
        elif sim + _source_boost(h) >= args.min_sim:
            filtered.append(h)

    hl = filtered[:args.limit]
    r["highlights"] = hl

    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return
    if not hl:
        print(f"没有与「{args.query}」足够相关的记录（可尝试换个完整问题，或调低 `--min-sim`）。")
        return
    out = [f"## 与「{args.query}」相关的阅读记忆 · {len(hl)} 条", ""]
    for h in hl:
        kind = _source_label(h)
        ref = _format_ref(h)
        sim_part = f" · {round(h['similarity'] * 100)}%" if h.get("similarity") is not None else ""
        text = " ".join((h.get("content") or "").split())
        if len(text) > 240:
            text = text[:240] + "…"
        out += [f"> {text}", f"  — {ref} · {kind}{sim_part}", ""]
    if r.get("concepts"):
        out.append("相关概念  " + " · ".join(r["concepts"]))
    print("\n".join(out))


# ── note (深聊沉淀管理) ────────────────────────────────────────────────────

def _note_save(args):
    from knowledge_base import init_db, find_books, save_note
    init_db()

    if not args.book and not args.topic:
        print("请指定 `--book <书名或book_id>`（单书沉淀）或 `--topic <专题名>`（跨书专题沉淀）。", file=sys.stderr)
        sys.exit(1)

    if args.stdin:
        content = sys.stdin.read()
    elif args.file:
        content = Path(args.file).expanduser().read_text(encoding="utf-8")
    elif args.content:
        content = args.content
    else:
        print("请通过 `--stdin`、`--file <路径>` 或 `--content <文本>` 提供笔记正文。", file=sys.stderr)
        sys.exit(1)

    content = content.strip()
    if not content:
        print("笔记正文为空，未保存。", file=sys.stderr)
        sys.exit(1)

    book_id = None
    kind = "topic" if args.topic and not args.book else "book"
    title = (args.title or "").strip()

    if args.book:
        matches = find_books(query=args.book, limit=3)
        if not matches:
            print(f"书架里找不到与「{args.book}」匹配的书。可先 `weread books {args.book}` 确认书名或 book_id。", file=sys.stderr)
            sys.exit(1)
        b = matches[0]
        book_id = b["book_id"]
        if not title:
            title = b["title"]
        if args.topic:
            kind = "topic"
            title = args.topic.strip()
    else:
        title = title or args.topic.strip()

    note_id = args.id
    if not note_id and args.new:
        ts = int(time.time())
        note_id = f"{kind}_{book_id or 't'}_{ts}"

    related = _split_csv(args.related)
    tags = _split_csv(args.tags)

    note = save_note(
        title=title,
        content=content,
        kind=kind,
        book_id=book_id,
        related_books=related,
        tags=tags,
        note_id=note_id,
        sync_summary=not args.no_sync_summary,
    )

    embedded = 0
    try:
        from embedding import embed_note
        embedded = embed_note(note["note_id"])
    except Exception as e:
        print(f"[note] 向量化跳过：{e}", file=sys.stderr)

    result = {**note, "embedded_chunks": embedded}
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    kind_cn = "单书沉淀" if note["kind"] == "book" else "跨书专题沉淀"
    print(f"已保存{kind_cn}：{note['title']} (`{note['note_id']}`)")
    print(f"- 切块：{note['chunk_count']} 段 · 已向量化：{embedded} 段（可直接被 `weread recall` 与跨书呼应召回）")
    if note.get("file_path"):
        print(f"- Markdown 镜像：`{note['file_path']}`")


def _note_list(args):
    from knowledge_base import init_db, find_books, list_notes
    init_db()
    book_id = None
    if args.book:
        ms = find_books(query=args.book, limit=1)
        if ms:
            book_id = ms[0]["book_id"]
        else:
            book_id = args.book
    kind = None if args.kind == "all" else args.kind
    notes = list_notes(kind=kind, book_id=book_id, limit=args.limit)
    if args.json:
        print(json.dumps(notes, ensure_ascii=False, indent=2))
        return
    if not notes:
        print("还没有沉淀笔记。和 AI 深聊完一本书或一个主题后，用 `weread note save` 存进来。")
        return
    out = [f"## 已沉淀的阅读笔记 · {len(notes)} 篇", ""]
    for n in notes:
        tag_str = (" · " + "/".join(n["tags"][:5])) if n.get("tags") else ""
        kind_cn = "专题" if n["kind"] == "topic" else "单书"
        out.append(f"- **[{kind_cn}] {n['title']}** (`{n['note_id']}`) · {_fmt_ts(n['updated_at'])}{tag_str}")
    print("\n".join(out))


def _note_show(args):
    from knowledge_base import init_db, find_note
    init_db()
    n = find_note(args.target)
    if not n:
        print(f"没有找到沉淀笔记「{args.target}」。", file=sys.stderr)
        sys.exit(1)
    if args.json:
        print(json.dumps(n, ensure_ascii=False, indent=2))
        return
    kind_cn = "跨书专题沉淀" if n["kind"] == "topic" else "单书沉淀"
    meta = [kind_cn, f"`{n['note_id']}`", f"更新于 {_fmt_ts_full(n['updated_at'])}"]
    if n.get("tags"):
        meta.append("标签：" + " / ".join(n["tags"]))
    if n.get("related_books"):
        meta.append("关联书：" + "、".join(n["related_books"]))
    print(f"# {n['title']}\n> {' · '.join(meta)}\n\n{n['content'].strip()}")


def _note_delete(args):
    from knowledge_base import init_db, delete_note
    init_db()
    ok = delete_note(args.note_id)
    if not ok:
        print(f"未找到 note_id=`{args.note_id}`。", file=sys.stderr)
        sys.exit(1)
    print(f"已删除沉淀笔记 `{args.note_id}` 及其向量切片。")


# ── concepts ───────────────────────────────────────────────────────────────

def _extract_concepts():
    """用 data/llm.json 配的 LLM 给缺概念的书抽概念（与网页版同一套逻辑）。"""
    sys.path.insert(0, str(_ROOT / "web"))
    from llm import extract_concepts, llm_available
    from knowledge_base import (get_books_needing_concepts, get_highlights_for_book,
                                get_distinct_concept_tags, replace_book_concepts)
    if not llm_available():
        print("抽取概念需要 LLM：在 data/llm.json 配置 {endpoint, api_key, model, format}。", file=sys.stderr)
        return
    books = get_books_needing_concepts()
    print(f"[concepts] 待抽 {len(books)} 本已读书…", file=sys.stderr)
    for i, b in enumerate(books, 1):
        try:
            cons = extract_concepts(b["title"], get_highlights_for_book(b["book_id"]),
                                    get_distinct_concept_tags())
            if cons is not None:
                replace_book_concepts(b["book_id"], cons)
            print(f"[concepts] {i}/{len(books)} {b['title'][:18]} → {len(cons or [])} 个", file=sys.stderr)
        except Exception as e:
            print(f"[concepts] {i}/{len(books)} {b['title'][:18]} 失败: {str(e)[:60]}", file=sys.stderr)


def _concepts(args):
    from knowledge_base import init_db
    init_db()
    if args.extract:
        _extract_concepts()
    from embedding import build_concept_graph
    g = build_concept_graph()
    nodes, links = g.get("nodes", []), g.get("links", [])
    if args.json:
        print(json.dumps(g, ensure_ascii=False, indent=2))
        return
    if not nodes:
        print("还没有概念。先 `weread concepts --extract`（需 data/llm.json 配 LLM），或用网页版生成。")
        return
    val = {n["id"]: n.get("val", 1) for n in nodes}
    # union-find 把语义相近的概念聚成簇
    parent = {n["id"]: n["id"] for n in nodes}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for l in links:
        a, b = l.get("source"), l.get("target")
        if a in parent and b in parent:
            parent[find(a)] = find(b)
    from collections import defaultdict
    clusters = defaultdict(list)
    for n in nodes:
        clusters[find(n["id"])].append(n["id"])
    cl = sorted(clusters.values(), key=lambda c: -sum(val[x] for x in c))
    out = [f"## 你的概念地图 · {len(nodes)} 个概念 · {len(links)} 条关联", "",
           "### 概念簇（语义相近的聚在一起，越靠前越核心）"]
    shown = 0
    for c in cl:
        if len(c) < 2:
            continue
        names = sorted(c, key=lambda x: -val[x])
        shown += 1
        out.append(f"**{shown}.** " + " · ".join(names[:12]))
        if shown >= 12:
            break
    singles = sorted([c[0] for c in cl if len(c) == 1], key=lambda x: -val[x])
    if singles:
        out += ["", "**独立概念**　" + " · ".join(singles[:15])]
    top = sorted(links, key=lambda l: -l.get("value", 0))[:10]
    if top:
        out += ["", "### 最强关联"]
        for l in top:
            out.append(f"- {l['source']} ↔ {l['target']}　{round(l.get('value', 0) * 100)}%")
    print("\n".join(out))


# ── export / ima ───────────────────────────────────────────────────────────

def _safe_filename(name):
    name = re.sub(r'[/\\:*?"<>|]', " ", name or "").strip()
    return name[:80] or "untitled"


def _book_tags(bid):
    from knowledge_base import get_book_concepts
    return get_book_concepts(bid)


def _book_body(b, hls, revs, summ, tags, notes=None, wiki_links=True):
    """书正文 markdown：标题 + 元信息 + 沉淀笔记/读后总结 + 按章节划线 + 批注 + 概念。
    wiki_links：概念是否用 [[双链]]（Obsidian 用，ima 用纯文本）。"""
    body = [f"# {b.get('title') or ''}"]
    meta = " · ".join(x for x in [b.get("author"), b.get("category")] if x)
    body += [f"> {meta}", ""] if meta else [""]
    notes = notes or []
    if notes:
        body += ["## 深度沉淀笔记", ""]
        for idx, n in enumerate(notes):
            if len(notes) > 1:
                body += [f"### {n['title']}", ""]
            body += [n["content"].strip(), ""]
    elif summ and summ.get("content"):
        body += ["## 读后总结", "", summ["content"].strip(), ""]
    if hls:
        body.append(f"## 划线（{len(hls)}）")
        cur = object()
        for h in hls:
            ch = h.get("chapter_title") or ""
            if ch != cur:
                cur = ch
                body += ["", f"### {ch}"] if ch else [""]
            body.append(f"- {' '.join((h.get('content') or '').split())}")
        body.append("")
    if revs:
        body.append(f"## 我的批注（{len(revs)}）")
        for r in revs:
            body.append(f"- {' '.join((r.get('content') or '').split())}")
        body.append("")
    if tags:
        cs = " ".join(f"[[{t}]]" for t in tags) if wiki_links else "  ".join(tags)
        body += ["---", "概念  " + cs]
    return "\n".join(body)


def _render_md(b, hls, revs, summ, tags, notes=None):
    """一本书 → Obsidian markdown：frontmatter + 正文（含概念 [[双链]]）。"""
    title = (b.get("title") or "").replace('"', '\\"')
    fm = ["---", f'title: "{title}"']
    if b.get("author"):   fm.append(f'author: "{(b["author"] or "").replace(chr(34), "")}"')
    if b.get("category"): fm.append(f'category: "{b["category"]}"')
    fm.append(f'book_id: "{b["book_id"]}"')
    fm.append("source: 微信读书")
    if b.get("finish_time"):
        fm.append("finished: " + _fmt_ts(b["finish_time"]))
    all_tags = list(tags)
    for n in (notes or []):
        for t in (n.get("tags") or []):
            if t not in all_tags:
                all_tags.append(t)
    fm.append("tags:")
    for t in ["微信读书"] + all_tags:
        fm.append(f'  - "{t}"')
    fm.append("---")
    return "\n".join(fm) + "\n\n" + _book_body(b, hls, revs, summ, all_tags, notes=notes, wiki_links=True) + "\n"


def _render_topic_md(n):
    title = (n.get("title") or "").replace('"', '\\"')
    fm = [
        "---",
        f'title: "{title}"',
        f'note_id: "{n["note_id"]}"',
        "source: 微信读书深聊沉淀",
        f'updated: "{_fmt_ts(n.get("updated_at"))}"',
    ]
    tags = n.get("tags") or []
    fm.append("tags:")
    for t in ["微信读书", "专题沉淀"] + tags:
        fm.append(f'  - "{t}"')
    fm.append("---")
    body = [f"# {n['title']}", ""]
    if n.get("related_books"):
        links = " ".join(f"[[{bk}]]" for bk in n["related_books"])
        body += [f"> 关联书目：{links}", ""]
    body.append(n["content"].strip())
    if tags:
        body += ["", "---", "概念  " + " ".join(f"[[{t}]]" for t in tags)]
    return "\n".join(fm) + "\n\n" + "\n".join(body) + "\n"


def _export(args):
    from knowledge_base import (init_db, get_all_books, get_highlights_for_book,
                                get_reviews_for_book, get_latest_summary,
                                get_notes_for_book, list_notes)
    init_db()
    out = Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    used = set()
    for b in get_all_books():
        bid = b["book_id"]
        hls, revs = get_highlights_for_book(bid), get_reviews_for_book(bid)
        notes = get_notes_for_book(bid)
        if not hls and not revs and not notes:
            continue
        summ = get_latest_summary("book_completion", book_id=bid)
        name = _safe_filename(b.get("title") or bid)
        if name in used:                 # 仅「同名不同书」才加 book_id 区分；
            name = f"{name}_{bid}"        # 同一本书重导用同一文件名 → 直接覆盖，不再翻倍
        used.add(name)
        (out / (name + ".md")).write_text(
            _render_md(b, hls, revs, summ, _book_tags(bid), notes=notes), encoding="utf-8")
        n += 1

    # 导出跨书专题沉淀到 _专题笔记/
    topics = list_notes(kind="topic", limit=500)
    tn = 0
    if topics:
        tdir = out / "_专题笔记"
        tdir.mkdir(parents=True, exist_ok=True)
        tused = set()
        for t in topics:
            tname = _safe_filename(t.get("title") or t["note_id"])
            if tname in tused:
                tname = f"{tname}_{t['note_id'][-6:]}"
            tused.add(tname)
            (tdir / (tname + ".md")).write_text(_render_topic_md(t), encoding="utf-8")
            tn += 1

    extra = f" + {tn} 篇专题沉淀（_专题笔记/）" if tn else ""
    print(f"导出 {n} 本书{extra} → {out}/（在 Obsidian 里把该目录作为 vault 或拖进 vault 即可）")


def _ima_sync(args):
    """增量把书同步到 ima 知识库：本地记已导入的 book_id（ima 没有去重/删除接口，
    全靠这边跳过已导，避免重复笔记）。逐本落盘，中断可续。"""
    import ima
    from knowledge_base import (init_db, get_all_books, get_highlights_for_book,
                                get_reviews_for_book, get_latest_summary,
                                get_notes_for_book, data_dir)
    init_db()
    try:
        kbs = ima.list_knowledge_bases()
    except RuntimeError as e:
        print(str(e), file=sys.stderr)
        return
    if args.list or not args.kb:
        if not kbs:
            print("没有可用的 ima 知识库——先在 ima 客户端建一个（OpenAPI 不能建库）。")
            return
        print("可用知识库：" + "、".join(k["name"] for k in kbs))
        if not args.kb:
            print("用 `weread ima --kb <名称>` 增量导入。")
        return
    kb = next((k for k in kbs if k["name"] == args.kb), None)
    if not kb:
        print(f"没找到知识库「{args.kb}」。现有：" + "、".join(k["name"] for k in kbs))
        return
    kb_id = kb["id"]
    statef = data_dir() / "ima_synced.json"
    state = json.loads(statef.read_text(encoding="utf-8")) if statef.exists() else {}
    done = set(state.get(kb_id, {}))
    ok = skip = fail = 0
    fails = []
    for b in get_all_books():
        bid = b["book_id"]
        if not args.all and not b.get("finish_time"):
            continue  # 默认只同步「读完」的书：ima 无法更新，未读完的书划线还会变，
                      # 导进去就是过时副本、且 ima 删不掉。读完的书划线稳定，导一次即最终版。
        hls, revs = get_highlights_for_book(bid), get_reviews_for_book(bid)
        notes = get_notes_for_book(bid)
        if not hls and not revs and not notes:
            continue
        if bid in done:
            skip += 1
            continue
        summ = get_latest_summary("book_completion", book_id=bid)
        md = _book_body(b, hls, revs, summ, _book_tags(bid), notes=notes, wiki_links=False)
        r = ima.add_to_knowledge_base(md, kb_id, b["title"])
        if r.get("media_id"):
            ok += 1
            state.setdefault(kb_id, {})[bid] = r.get("note_id")
            statef.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
            print(f"  ✓ {b['title'][:26]}")
        else:
            fail += 1
            fails.append((b["title"], r.get("error"), r.get("stage")))
            print(f"  ✗ {b['title'][:26]}：{r.get('error')} @{r.get('stage')}")
        time.sleep(0.7)  # 限速防频控
    print(f"\n完成：新导入 {ok}，跳过(已导) {skip}，失败 {fail} → 知识库「{args.kb}」")
    for t, e, s in fails:
        print(f"  失败：{t} — {e} @{s}")


# ── CLI wiring ─────────────────────────────────────────────────────────────

def main():
    p = argparse.ArgumentParser(
        prog="weread",
        description="微信读书个人阅读外脑 CLI（深聊上下文 / 沉淀笔记 / 语义召回 / 概念地图 / 导出）",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    st = sub.add_parser("status", help="检查 API Key、知识库、沉淀笔记与语义索引状态")
    st.add_argument("--json", action="store_true", help="输出原始 JSON")
    st.set_defaults(func=_status)

    sy = sub.add_parser("sync", help="同步微信读书最新书架/划线/批注，并补建向量索引")
    sy.add_argument("--force", action="store_true", help="全量重新同步全部书籍")
    sy.add_argument("--no-embed", action="store_true", help="只同步数据，不跑增量向量嵌入")
    sy.add_argument("--json", action="store_true", help="输出原始 JSON")
    sy.set_defaults(func=_sync)

    bs = sub.add_parser("books", help="列出或搜索书架上的书（附划线/批注/沉淀数）")
    bs.add_argument("query", nargs="?", default=None, help="书名或作者关键词（可选）")
    bs.add_argument("--status", default="all", choices=["all", "finished", "reading", "noted"],
                    help="按阅读状态筛选（默认 all）")
    bs.add_argument("-n", "--limit", type=int, default=20, help="返回条数（默认 20）")
    bs.add_argument("--json", action="store_true", help="输出原始 JSON")
    bs.set_defaults(func=_books)

    bk = sub.add_parser("book", help="拉取单本书的完整深聊上下文（批注/划线/已有沉淀/跨书呼应）")
    bk.add_argument("query", help="书名关键词或 book_id")
    bk.add_argument("--max-highlights", type=int, default=120,
                    help="最多展示的划线数，超出按章节均匀采样（默认 120）")
    bk.add_argument("--all", action="store_true", help="输出全书所有划线不采样")
    bk.add_argument("--echoes", type=int, default=8, help="附带的跨书呼应条数（默认 8，0 为关闭）")
    bk.add_argument("--json", action="store_true", help="输出原始 JSON")
    bk.set_defaults(func=_book)

    rc = sub.add_parser("recall", help="按想法/问题/概念召回相关沉淀笔记、批注与划线")
    rc.add_argument("query", help="一个想法、问题、概念或一段话")
    rc.add_argument("-n", "--limit", type=int, default=8, help="返回条数（默认 8）")
    rc.add_argument("--min-sim", type=float, default=MIN_SIM,
                    help=f"有效相似度下限（默认 {MIN_SIM}；沉淀笔记/批注自动提权）")
    rc.add_argument("--type", default="all", choices=["all", "note", "review", "highlight"],
                    help="按记录类型筛选（默认 all）")
    rc.add_argument("--json", action="store_true", help="输出原始 JSON")
    rc.set_defaults(func=_recall)

    nt = sub.add_parser("note", help="管理深聊沉淀笔记（单书沉淀 / 跨书专题沉淀）")
    nt_sub = nt.add_subparsers(dest="note_cmd", required=True)

    ns = nt_sub.add_parser("save", help="保存一篇沉淀笔记并立即向量化，参与后续语义召回")
    ns.add_argument("--book", default=None, help="关联书名或 book_id（单书沉淀）")
    ns.add_argument("--topic", default=None, help="跨书专题名（跨书专题沉淀）")
    ns.add_argument("--title", default=None, help="自定义笔记标题（默认取书名或专题名）")
    ns.add_argument("--content", default=None, help="笔记正文 markdown")
    ns.add_argument("--file", default=None, help="从 markdown 文件读入正文")
    ns.add_argument("--stdin", action="store_true", help="从标准输入读入正文（推荐 Agent 用）")
    ns.add_argument("--related", default=None, help="关联书目列表，逗号分隔（跨书专题用）")
    ns.add_argument("--tags", default=None, help="概念标签列表，逗号分隔")
    ns.add_argument("--id", default=None, help="指定 note_id（覆盖更新）")
    ns.add_argument("--new", action="store_true", help="新建一条笔记，不覆盖同书/同专题已有笔记")
    ns.add_argument("--no-sync-summary", action="store_true",
                    help="单书沉淀不覆盖 summaries 表里的读后总结")
    ns.add_argument("--json", action="store_true", help="输出原始 JSON")
    ns.set_defaults(func=_note_save)

    nl = nt_sub.add_parser("list", help="列出已保存的沉淀笔记")
    nl.add_argument("--kind", default="all", choices=["all", "book", "topic"], help="筛选类型")
    nl.add_argument("--book", default=None, help="按书名或 book_id 筛选")
    nl.add_argument("-n", "--limit", type=int, default=30, help="最多显示条数")
    nl.add_argument("--json", action="store_true", help="输出原始 JSON")
    nl.set_defaults(func=_note_list)

    nsh = nt_sub.add_parser("show", help="查看某篇沉淀笔记全文")
    nsh.add_argument("target", help="note_id 或标题关键词")
    nsh.add_argument("--json", action="store_true", help="输出原始 JSON")
    nsh.set_defaults(func=_note_show)

    nd = nt_sub.add_parser("delete", help="删除某篇沉淀笔记及其向量切片")
    nd.add_argument("note_id", help="要删除的 note_id")
    nd.set_defaults(func=_note_delete)

    cc = sub.add_parser("concepts", help="你的概念地图（概念簇 + 最强关联）")
    cc.add_argument("--extract", action="store_true", help="先用 data/llm.json 的 LLM 抽概念再渲染")
    cc.add_argument("--json", action="store_true", help="输出概念图谱原始 JSON（nodes/links）")
    cc.set_defaults(func=_concepts)

    ec = sub.add_parser("export", help="导出为 Obsidian markdown（每本书一个 .md + 专题沉淀）")
    ec.add_argument("--out", default="weread-export",
                    help="导出目录（默认 ./weread-export，可指向 Obsidian vault 子目录）")
    ec.set_defaults(func=_export)

    mc = sub.add_parser("ima", help="增量同步「读完」的书到 ima 知识库（防重复、限速、可续）")
    mc.add_argument("--kb", help="目标知识库名称（不传则列出可用知识库）")
    mc.add_argument("--list", action="store_true", help="列出可用的 ima 知识库")
    mc.add_argument("--all", action="store_true",
                    help="连未读完的书也导（默认只导读完的——ima 无法更新，未读完的会过时）")
    mc.set_defaults(func=_ima_sync)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
