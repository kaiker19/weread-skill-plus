"""离线回归测试。运行 python3 -m unittest discover -s web/tests。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class DashboardTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict(os.environ, WEREAD_DATA_DIR=directory.name,
                         WEREAD_KB_PATH="", WEREAD_READONLY="0")
        env.start()
        self.addCleanup(env.stop)
        import server
        import knowledge_base as kb
        self.server = server
        self.kb = kb
        self.file = Path(directory.name) / "llm.json"
        self.use_patch(patch.object(server, "_LLM_CFG", self.file))
        self.use_patch(patch.object(server, "READONLY", False))
        self.use_patch(patch.object(server, "_job", dict(server._job)))
        kb.init_db()
        kb.upsert_book({"book_id": "b", "title": "测试书", "finish_time": 1})

    def use_patch(self, mock):
        self.addCleanup(mock.stop)
        return mock.start()

    def save(self, endpoint, key="", fmt="openai"):
        return self.server.save_llm_settings(self.server.LLMSettings(
            endpoint=endpoint, model="demo", api_key=key, format=fmt))

    def test_config_consistency_and_failed_change(self):
        self.file.write_text(json.dumps({"api_key": "sample"}))
        self.assertFalse(self.server.get_llm_settings()["configured"])
        self.assertFalse(self.server.capabilities()["llm"])
        with patch("llm.chat", side_effect=["好的", "  "]), patch("embedding._resolve_source") as load:
            self.assertTrue(self.save("http://localhost:11434/v1")["ok"])
            original = self.file.read_bytes()
            self.assertFalse(self.save("http://other.local/v1")["ok"])
            self.assertEqual(original, self.file.read_bytes())
            self.assertTrue(self.server.get_llm_settings()["configured"])
            self.assertTrue(self.server.capabilities()["llm"])
            load.assert_not_called()

    def test_key_only_reused_on_same_service(self):
        endpoint = "https://example.invalid/v1"
        reply = {"choices": [{"message": {"content": "好的"}}]}
        with patch("llm._post", return_value=reply) as post:
            self.assertTrue(self.save(endpoint, "sample")["ok"])
            self.assertTrue(self.save(endpoint + "/")["ok"])
            self.assertEqual(post.call_args.args[1]["Authorization"], "Bearer sample")
            self.assertFalse(self.save(endpoint, fmt="anthropic")["ok"])
            self.assertFalse(self.save("https://other.invalid/v1")["ok"])
            self.assertEqual(post.call_count, 2)
            self.assertTrue(self.save("http://localhost:11434/v1")["ok"])
            self.assertNotIn("Authorization", post.call_args.args[1])
            self.assertFalse(self.server.get_llm_settings()["has_key"])

    def test_notes_without_highlights_leave_summary_intact(self):
        self.kb.save_summary("book_completion", "原总结", book_id="b")
        self.assertEqual(self.server.backfill_pending()["concepts"], 0)
        for text in ("第一篇", "第二篇"):
            self.server.create_note(self.server.NoteIn(book_id="b", content=text))
        notes = self.server.recent_notes("b")
        self.assertEqual({n["content"] for n in notes}, {"第一篇", "第二篇"})
        self.assertEqual(len(list(self.file.parent.glob("notes/*.md"))), 2)
        self.assertNotIn("file_path", notes[0])
        self.assertEqual(self.kb.get_latest_summary("book_completion", book_id="b")["content"], "原总结")
        with patch.object(self.server, "READONLY", True):
            with self.assertRaises(self.server.HTTPException) as exc:
                self.server.recent_notes()
            self.assertEqual(exc.exception.status_code, 403)

    def test_graph_updates_and_empty_retry_preserves_existing_nodes(self):
        with self.kb._conn() as c:
            c.execute("INSERT INTO highlights (highlight_id, book_id, content, synced_at) "
                      "VALUES ('h', 'b', '原文', 1)")
        self.assertEqual(self.server.graph()["nodes"], [])
        self.assertEqual(self.server.backfill_pending()["concepts"], 1)
        concepts = [{"name": "观察", "highlight_ids": ["h"]}]
        with patch("llm.extract_concepts", side_effect=[concepts, []]):
            for expected_failures in (0, 1):
                self.server._job["running"] = True
                self.server._run_backfill("concepts", force=True)
                self.assertEqual(self.server._job["fail"], expected_failures)
                self.assertEqual(self.server.graph()["nodes"][0]["id"], "观察")
