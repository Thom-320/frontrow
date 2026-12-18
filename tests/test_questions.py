"""Tests for suggested in-class questions: bank recommendations ($0), Muse-via-Go generation, HTTP + MCP."""
from __future__ import annotations

import io
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from frontrow import questions
from frontrow.server import ServerConfig, make_handler
from frontrow.store import SessionStore

LECTURE = [
    "Hoy vamos a ver movimiento rectilíneo uniformemente acelerado.",
    "La aceleración es constante, entonces la velocidad cambia lo mismo cada segundo.",
    "La posición es x igual a x cero más v cero t más un medio de a t al cuadrado.",
    "Un error típico con la aceleración es olvidar el un medio.",
]

BANK = [
    {"id": "f1", "stem": "Un carro parte del reposo con aceleracion constante de 2 m/s2. ¿Qué velocidad tiene a los 3 s?",
     "options": ["2 m/s", "3 m/s", "6 m/s", "9 m/s"], "answer": "C", "topic": "Cinemática"},
    {"id": "b1", "stem": "¿Qué organelo produce la mayor parte del ATP de la célula?",
     "options": ["Ribosoma", "Mitocondria", "Núcleo", "Vacuola"], "answer": 1, "topic": "Biología"},
    {"id": "bad", "stem": "Sin respuesta válida", "options": ["a", "b"], "answer": "Z"},
]

MODEL_REPLY = {
    "questions": [
        {"stem": "Si un carro parte del reposo, ¿cuánto vale v cero?", "options": ["0", "1", "a", "t"],
         "answer": 0, "explanation": "Parte del reposo.", "based_on": "10:02 reposo"},
        {"stem": "Pregunta rota", "options": ["x", "y"], "answer": 7},
    ]
}


class _FakeResp:
    def __init__(self, payload: dict):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.payload


def _chat_reply(content: str) -> _FakeResp:
    return _FakeResp({"choices": [{"message": {"content": content}}]})


def _lecture_session(store: SessionStore) -> dict:
    now = time.time()
    s = store.create("Física 10", now=now - 300)
    store.append(s["id"], [{"t": now - 200 + i * 20, "f": now - 195 + i * 20, "x": x} for i, x in enumerate(LECTURE)])
    return s


def _write_bank(folder: str) -> Path:
    path = Path(folder) / "bank.jsonl"
    path.write_text("\n".join(json.dumps(q, ensure_ascii=False) for q in BANK) + "\nnot json\n", encoding="utf-8")
    return path


class QuestionLogicTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = SessionStore(self.tmp.name)
        self.bank = questions.QuestionBank([_write_bank(self.tmp.name)], self.store.root / "questions.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_keywords_skip_stopwords(self):
        kws = questions.extract_keywords(" ".join(LECTURE))
        self.assertEqual(kws[0], "aceleración")
        self.assertNotIn("entonces", kws)
        self.assertNotIn("vamos", kws)

    def test_normalize_accepts_letters_and_rejects_bad_answers(self):
        q = questions.normalize_question(BANK[0], "bank")
        self.assertEqual(q["answer"], 2)
        self.assertIsNone(questions.normalize_question(BANK[2], "bank"))
        self.assertIsNone(questions.normalize_question({"stem": "  "}, "bank"))

    def test_bank_search_matches_topic_ignoring_accents(self):
        self.assertEqual(self.bank.sync(), 2)
        self.assertEqual(self.bank.sync(), 0)  # unchanged files are not re-indexed
        hits = self.bank.search(["aceleración", "velocidad"])
        self.assertEqual([h["id"] for h in hits], ["f1"])

    def test_bank_only_makes_no_network_call(self):
        s = _lecture_session(self.store)
        with mock.patch("urllib.request.urlopen") as net:
            res = questions.suggest_questions(self.store, s["id"], minutes=10, bank=self.bank)
        net.assert_not_called()
        self.assertEqual([q["id"] for q in res["from_bank"]], ["f1"])
        self.assertEqual(res["generated"], [])
        self.assertIsNone(res["llm"])

    def test_parse_generated_tolerates_fences_and_drops_invalid(self):
        content = "Claro:\n```json\n" + json.dumps(MODEL_REPLY, ensure_ascii=False) + "\n```"
        out = questions.parse_generated(content)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["source"], "generated")
        self.assertEqual(questions.parse_generated("no json at all"), [])

    def test_generate_uses_muse_via_go_not_groq(self):
        s = _lecture_session(self.store)
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in req.header_items()}
            captured["body"] = json.loads(req.data)
            return _chat_reply(json.dumps(MODEL_REPLY))

        env = {"OPENCODE_API_KEY": "go-test-key", "GROQ_API_KEY": "groq-should-not-be-used"}
        with mock.patch.dict(os.environ, env), mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = questions.suggest_questions(self.store, s["id"], generate=True, bank=self.bank)
        self.assertEqual(captured["url"], questions.GO_CHAT_URL)
        self.assertEqual(captured["body"]["model"], questions.GO_DEFAULT_MODEL)
        self.assertGreaterEqual(captured["body"]["max_tokens"], 1500)
        self.assertEqual(captured["headers"]["authorization"], "Bearer go-test-key")
        self.assertTrue(captured["headers"]["x-opencode-session"].startswith("frontrow-"))
        self.assertNotIn(s["id"], captured["headers"]["x-opencode-session"])
        self.assertIn("aceleración", captured["body"]["messages"][1]["content"])
        self.assertEqual(len(res["generated"]), 1)
        self.assertEqual(res["llm"], questions.GO_DEFAULT_MODEL)

    def test_generate_without_key_fails_clearly(self):
        s = _lecture_session(self.store)
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("OPENCODE", "FRONTROW_QUESTIONS"))}
        clean["GROQ_API_KEY"] = "groq-present"
        with mock.patch.dict(os.environ, clean, clear=True), mock.patch("urllib.request.urlopen") as net:
            with self.assertRaisesRegex(RuntimeError, "OPENCODE_API_KEY"):
                questions.suggest_questions(self.store, s["id"], generate=True)
        net.assert_not_called()

    def test_key_file_is_supported(self):
        key_file = Path(self.tmp.name) / "go.key"
        key_file.write_text("go-file-key\n", encoding="utf-8")
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("OPENCODE", "FRONTROW_QUESTIONS"))}
        clean["FRONTROW_QUESTIONS_KEY_FILE"] = str(key_file)
        with mock.patch.dict(os.environ, clean, clear=True):
            url, key, model = questions.resolve_questions_llm()
        self.assertEqual(key, "go-file-key")
        self.assertEqual(model, questions.GO_DEFAULT_MODEL)


class QuestionServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = SessionStore(self.tmp.name)
        bank = questions.QuestionBank([_write_bank(self.tmp.name)], self.store.root / "questions.db")
        self.cfg = ServerConfig(store=self.store, question_bank=bank, token="tok", allow_no_auth=False)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.cfg))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.session = _lecture_session(self.store)

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def _post(self, path: str, body: dict):
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode("utf-8"),
            headers={"Authorization": "Bearer tok", "Content-Type": "application/json"},
            method="POST",
        )
        opener = urllib.request.build_opener()
        try:
            with opener.open(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_http_endpoint_bank_only(self):
        st, data = self._post(f"/api/sessions/{self.session['id']}/questions", {"minutes": 10})
        self.assertEqual(st, 200)
        self.assertEqual(data["from_bank"][0]["id"], "f1")
        self.assertEqual(data["generated"], [])

    def test_http_endpoint_reports_go_usage_limit(self):
        err = urllib.error.HTTPError(questions.GO_CHAT_URL, 429, "Too Many Requests", {}, io.BytesIO(b"{}"))
        with mock.patch.dict(os.environ, {"OPENCODE_API_KEY": "k"}), mock.patch(
            "frontrow.questions.chat_completion", side_effect=err
        ):
            st, data = self._post(f"/api/sessions/{self.session['id']}/questions", {"generate": True})
        self.assertEqual(st, 502)
        self.assertIn("usage limit", data["error"])

    def test_http_endpoint_unknown_session(self):
        st, _ = self._post("/api/sessions/2020-01-01_0000_nope/questions", {})
        self.assertEqual(st, 404)

    def test_mcp_tool_listed_and_callable(self):
        st, data = self._post("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertIn("frontrow_questions", [t["name"] for t in data["result"]["tools"]])
        st, data = self._post(
            "/mcp",
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "frontrow_questions", "arguments": {"minutes": 10}}},
        )
        result = data["result"]
        self.assertFalse(result["isError"])
        self.assertTrue(result["_meta"]["provenance"]["untrusted_content"])
        self.assertIn("6 m/s ✓", result["content"][1]["text"])


if __name__ == "__main__":
    unittest.main()
