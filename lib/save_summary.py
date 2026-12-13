#!/usr/bin/env python3
"""
lib/save_summary.py — 写回命令：agent 合成总结后落库（修 [pending] 占位坑）。

用法：
  python3 lib/save_summary.py --book-id 3300076267 --content "总结文本"
  python3 lib/save_summary.py --type daily --date 2026-06-07 --content "..."
  echo "笔记正文" | python3 lib/save_summary.py --book-id 3300076267 --stdin --as-note
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from knowledge_base import save_summary, save_note


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--book-id", default=None)
    ap.add_argument("--type", default="book_completion",
                    choices=["book_completion", "daily"])
    ap.add_argument("--date", default=None)
    ap.add_argument("--content", default=None)
    ap.add_argument("--stdin", action="store_true", help="从标准输入读取正文")
    ap.add_argument("--as-note", action="store_true",
                    help="同时存为沉淀笔记并向量化，参与后续语义召回")
    a = ap.parse_args()
    content = sys.stdin.read().strip() if a.stdin else (a.content or "").strip()
    if not content:
        print("ERR: content is empty (pass --content or --stdin)", file=sys.stderr)
        sys.exit(1)
    if a.as_note and a.book_id:
        note = save_note(title="", content=content, kind="book", book_id=a.book_id,
                         sync_summary=True)
        embedded = 0
        try:
            from embedding import embed_note
            embedded = embed_note(note["note_id"])
        except Exception:
            embedded = 0
        print(f"OK: saved note {note['note_id']} ({note['chunk_count']} chunks, {embedded} embedded) and summary for {a.book_id}")
        return
    save_summary(a.type, content, book_id=a.book_id, date=a.date)
    print(f"OK: saved {a.type} for {a.book_id or a.date}")


if __name__ == "__main__":
    main()
