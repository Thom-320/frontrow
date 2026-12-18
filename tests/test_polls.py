"""Tests for answering from phones: QR encoder, in-memory class rooms, public student endpoints."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from frontrow import polls, qr
from frontrow.server import ServerConfig, make_handler
from frontrow.store import SessionStore

QUESTION = {"stem": "¿Cuánto vale v cero si parte del reposo?", "options": ["0", "1", "a", "t"], "answer": 0,
            "explanation": "Parte del reposo."}


class QrTests(unittest.TestCase):
    def test_sizes_grow_with_text(self):
        self.assertEqual(len(qr.encode("a")), 21)
        self.assertEqual(len(qr.encode("https://example.ts.net/p/abcd2345")), 29)
        with self.assertRaises(ValueError):
            qr.encode("x" * 400)

    def test_svg_is_standalone(self):
        out = qr.svg("hello")
        self.assertTrue(out.startswith("<svg") and 'viewBox="0 0 29 29"' in out)

    @unittest.skipUnless(shutil.which("zbarimg"), "zbarimg not installed")
    def test_zbar_decodes_urls(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("pillow not installed")
        with tempfile.TemporaryDirectory() as tmp:
            for i, text in enumerate(["https://x.ts.net/p/k7m2p9qx", "http://192.168.1.20:8796/p/abcdefgh", "y" * 150]):
                mod = qr.encode(text)
                n, sc = len(mod) + 8, 6
                img = Image.new("L", (n * sc, n * sc), 255)
                for y, row in enumerate(mod):
                    for x, dark in enumerate(row):
                        if dark:
                            img.paste(0, ((x + 4) * sc, (y + 4) * sc, (x + 5) * sc, (y + 5) * sc))
                path = Path(tmp) / f"q{i}.png"
                img.save(path)
                out = subprocess.run(["zbarimg", "-q", "--raw", str(path)], capture_output=True, text=True).stdout
                self.assertEqual(out.rstrip("\n"), text)


class PollStoreTests(unittest.TestCase):
    def setUp(self):
        self.store = polls.PollStore()
        self.code = self.store.create_room()["code"]
        self.qid = self.store.push(self.code, QUESTION)["qid"]

    def test_answer_hidden_until_reveal(self):
        view = self.store.public(self.code)
        self.assertNotIn("answer", view)
        self.assertNotIn("explanation", view)
        self.store.reveal(self.code, self.qid)
        view = self.store.public(self.code)
        self.assertEqual(view["answer"], 0)
        self.assertEqual(view["explanation"], "Parte del reposo.")

    def test_one_vote_per_phone_and_percentages(self):
        self.store.vote(self.code, "phone-aaaa", self.qid, 1)
        self.store.vote(self.code, "phone-aaaa", self.qid, 0)  # changed mind: not counted twice
        self.store.vote(self.code, "phone-bbbb", self.qid, 0)
        self.store.vote(self.code, "phone-cccc", self.qid, 2)
        self.store.vote(self.code, "phone-dddd", self.qid, 3)
        r = self.store.results(self.code)
        self.assertEqual(r["total"], 4)
        self.assertEqual(r["counts"], [2, 0, 1, 1])
        self.assertEqual(r["percent"], [50, 0, 25, 25])
        self.assertEqual(r["percent_correct"], 50)

    def test_votes_close_on_reveal_and_on_next_question(self):
        self.store.reveal(self.code, self.qid)
        with self.assertRaises(polls.PollClosed):
            self.store.vote(self.code, "phone-aaaa", self.qid, 0)
        nxt = self.store.push(self.code, {**QUESTION, "stem": "Otra"})["qid"]
        self.assertEqual(self.store.public(self.code)["qid"], nxt)
        self.store.vote(self.code, "phone-aaaa", nxt, 1)
        with self.assertRaises(polls.PollClosed):
            self.store.vote(self.code, "phone-aaaa", self.qid, 0)  # not the current question

    def test_hiding_the_answer_does_not_reopen_voting(self):
        self.store.reveal(self.code, self.qid, True)
        self.store.reveal(self.code, self.qid, False)
        self.store.show(self.code, self.qid)
        self.assertNotIn("answer", self.store.public(self.code))
        self.assertTrue(self.store.public(self.code)["closed"])
        with self.assertRaises(polls.PollClosed):
            self.store.vote(self.code, "phone-aaaa", self.qid, 1)

    def test_rejects_bad_input(self):
        for bad in ({"stem": "", "options": ["a", "b"]}, {"stem": "x", "options": ["a"]}, {"stem": "x", "options": ["a", ""]}):
            with self.assertRaises(polls.PollError):
                self.store.push(self.code, bad)
        for voter, choice in (("short", 0), ("phone-aaaa", 9), ("phone-aaaa", True), ("phone-aaaa", "0")):
            with self.assertRaises(polls.PollError):
                self.store.vote(self.code, voter, self.qid, choice)
        with self.assertRaises(KeyError):
            self.store.public("zzzzzzzz")
        with self.assertRaises(KeyError):
            self.store.public("../../etc")

    def test_voter_cap_never_locks_out_known_phones(self):
        store = polls.PollStore(max_voters=2)
        code = store.create_room()["code"]
        qid = store.push(code, QUESTION)["qid"]
        store.vote(code, "phone-aaaa", qid, 0)
        store.vote(code, "phone-bbbb", qid, 0)
        with self.assertRaises(polls.PollClosed):
            store.vote(code, "phone-cccc", qid, 0)
        store.vote(code, "phone-aaaa", qid, 1)  # existing phones can still change
        nxt = store.push(code, {**QUESTION, "stem": "Otra"})["qid"]
        store.vote(code, "phone-bbbb", nxt, 2)  # and answer the next question

    def test_new_phones_are_throttled(self):
        store = polls.PollStore(new_voter_burst=3)
        code = store.create_room()["code"]
        qid = store.push(code, QUESTION)["qid"]
        for i in range(3):
            store.vote(code, f"phone-{i:04d}", qid, 0)
        with self.assertRaises(polls.PollBusy):
            store.vote(code, "phone-late", qid, 0)
        store.vote(code, "phone-0000", qid, 1)
        with mock.patch("frontrow.polls.time.time", return_value=time.time() + polls.NEW_VOTER_WINDOW_S + 1):
            store.vote(code, "phone-late", qid, 0)

    def test_rooms_expire(self):
        store = polls.PollStore(ttl_s=10)
        code = store.create_room()["code"]
        with mock.patch("frontrow.polls.time.time", return_value=time.time() + 11):
            with self.assertRaises(KeyError):
                store.public(code)


class PollServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = ServerConfig(store=SessionStore(self.tmp.name), token="tok", allow_no_auth=False)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.cfg))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def _req(self, method: str, path: str, body=None, headers=None):
        req = urllib.request.Request(self.base + path, method=method, headers=headers or {},
                                     data=None if body is None else json.dumps(body).encode("utf-8"))
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                raw, status, ctype = r.read(), r.status, r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            raw, status, ctype = exc.read(), exc.code, exc.headers.get("Content-Type", "")
        return status, (json.loads(raw) if "json" in ctype else raw.decode("utf-8"))

    def _teacher(self, method: str, path: str, body=None):
        return self._req(method, path, body, {"Authorization": "Bearer tok", "Content-Type": "application/json"})

    def _student_vote(self, code: str, body: dict, headers=None):
        hdrs = {"X-Frontrow": "1", "Content-Type": "application/json"} if headers is None else headers
        return self._req("POST", f"/api/p/{code}/vote", body, hdrs)

    def test_full_class_flow(self):
        st, room = self._teacher("POST", "/api/polls", {"base": "https://clase.example.ts.net"})
        self.assertEqual(st, 201)
        code = room["code"]
        self.assertEqual(room["url"], f"https://clase.example.ts.net/p/{code}")
        self.assertTrue(room["qr_svg"].startswith("<svg"))

        st, page = self._req("GET", f"/p/{code}")  # no token: students have no account
        self.assertEqual(st, 200)
        self.assertIn("Frontrow", page)
        self.assertEqual(self._req("GET", f"/api/p/{code}")[1], {"qid": None})

        st, pushed = self._teacher("POST", f"/api/polls/{code}/questions", QUESTION)
        self.assertEqual((st, pushed), (201, {"qid": 0}))
        st, view = self._req("GET", f"/api/p/{code}")
        self.assertEqual(view["stem"], QUESTION["stem"])
        self.assertNotIn("answer", view)

        self.assertEqual(self._student_vote(code, {"voter": "phone-aaaa", "qid": 0, "choice": 0})[0], 200)
        self.assertEqual(self._student_vote(code, {"voter": "phone-bbbb", "qid": 0, "choice": 2})[0], 200)
        st, res = self._teacher("GET", f"/api/polls/{code}?qid=0")
        self.assertEqual((res["total"], res["percent"]), (2, [50, 0, 50, 0]))

        st, res = self._teacher("POST", f"/api/polls/{code}/reveal", {"qid": 0, "revealed": True})
        self.assertEqual(res["percent_correct"], 50)
        self.assertEqual(self._req("GET", f"/api/p/{code}")[1]["answer"], 0)
        self.assertEqual(self._student_vote(code, {"voter": "phone-cccc", "qid": 0, "choice": 0})[0], 409)

    def test_teacher_endpoints_need_auth(self):
        self.assertEqual(self._req("POST", "/api/polls", {}, {"X-Frontrow": "1"})[0], 401)
        code = self.cfg.polls.create_room()["code"]
        self.assertEqual(self._req("GET", f"/api/polls/{code}")[0], 401)
        self.assertEqual(self._req("POST", f"/api/polls/{code}/reveal", {"qid": 0}, {"X-Frontrow": "1"})[0], 401)

    def test_student_vote_needs_header_and_same_origin(self):
        code = self.cfg.polls.create_room()["code"]
        self.cfg.polls.push(code, QUESTION)
        body = {"voter": "phone-aaaa", "qid": 0, "choice": 0}
        self.assertEqual(self._student_vote(code, body, {"Content-Type": "application/json"})[0], 403)
        evil = {"X-Frontrow": "1", "Content-Type": "application/json", "Origin": "https://evil.example"}
        self.assertEqual(self._student_vote(code, body, evil)[0], 403)
        self.assertEqual(self._student_vote(code, body)[0], 200)

    def test_unknown_room_and_bad_codes(self):
        self.assertEqual(self._req("GET", "/api/p/zzzzzzzz")[0], 404)
        self.assertEqual(self._req("GET", "/p/not-a-code")[0], 401)  # not a poll page: falls through to auth
        self.assertEqual(self._student_vote("zzzzzzzz", {"voter": "phone-aaaa", "qid": 0, "choice": 0})[0], 404)

    def test_base_url_is_validated(self):
        st, room = self._teacher("POST", "/api/polls", {"base": "javascript:alert(1)"})
        self.assertEqual(st, 201)
        self.assertTrue(room["url"].startswith("http://127.0.0.1:"))
        st, room = self._teacher("POST", "/api/polls", {"base": "https://host.example/frontrow"})
        self.assertEqual(room["url"], f"https://host.example/frontrow/p/{room['code']}")

    def test_bad_teacher_input_is_rejected_cleanly(self):
        code = self.cfg.polls.create_room()["code"]
        self.cfg.polls.push(code, QUESTION)
        self.assertEqual(self._teacher("GET", f"/api/polls/{code}?qid=%C2%B2")[0], 200)  # "²" is not a qid
        st, _ = self._teacher("POST", f"/api/polls/{code}/reveal", {"qid": 0, "revealed": "false"})
        self.assertEqual(st, 400)
        rooms = len(self.cfg.polls.rooms)
        st, _ = self._teacher("POST", "/api/polls", {"base": "https://h.example/" + "/".join(["a" * 64] * 4)})
        if st == 400:  # URL too long for the QR: no orphan room left behind
            self.assertEqual(len(self.cfg.polls.rooms), rooms)

    def test_configured_origin_wins(self):
        self.cfg.origin = "https://frontrow.example.com"
        st, room = self._teacher("POST", "/api/polls", {"base": "http://localhost:8796"})
        self.assertEqual(room["url"], f"https://frontrow.example.com/p/{room['code']}")


if __name__ == "__main__":
    unittest.main()
