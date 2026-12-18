"""Live class polls: the teacher projects questions with one QR, students answer from their phones.

A *room* is one class: students scan its QR once and each question the teacher projects
appears on their phones by itself. Everything lives in memory and expires after a few
hours: no accounts, no names, nothing written to disk. A student is only a random id
their browser makes up, so a second tap changes the answer instead of counting twice.
"""

from __future__ import annotations

import re
import secrets
import threading
import time

CODE_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
CODE_LEN = 8
CODE_RE = re.compile(rf"[{CODE_ALPHABET}]{{{CODE_LEN}}}")
VOTER_RE = re.compile(r"[A-Za-z0-9_-]{8,64}")
ROOM_TTL_S = 4 * 3600
MAX_ROOMS = 200
MAX_QUESTIONS = 100
MAX_VOTERS = 300
MAX_OPTIONS = 6
NEW_VOTER_BURST = 60  # new phones a room accepts per NEW_VOTER_WINDOW_S (a whole class scanning at once)
NEW_VOTER_WINDOW_S = 10.0


class PollError(ValueError):
    pass


class PollClosed(PollError):
    pass


class PollBusy(PollError):
    pass


def _is_index(value, size: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value < size


class PollStore:
    def __init__(
        self,
        ttl_s: float = ROOM_TTL_S,
        max_rooms: int = MAX_ROOMS,
        max_voters: int = MAX_VOTERS,
        new_voter_burst: int = NEW_VOTER_BURST,
    ):
        self.ttl_s = ttl_s
        self.max_rooms = max_rooms
        self.max_voters = max_voters
        self.new_voter_burst = new_voter_burst
        self.lock = threading.Lock()
        self.rooms: dict[str, dict] = {}

    # -- internals (call with the lock held) --
    def _expire(self, now: float) -> None:
        for code in [c for c, r in self.rooms.items() if now - r["created"] > self.ttl_s]:
            del self.rooms[code]
        while len(self.rooms) >= self.max_rooms:
            del self.rooms[min(self.rooms, key=lambda c: self.rooms[c]["created"])]

    def _room(self, code: str) -> dict:
        room = self.rooms.get(code) if CODE_RE.fullmatch(code or "") else None
        if room is None or time.time() - room["created"] > self.ttl_s:
            raise KeyError(code)
        return room

    def _question(self, room: dict, qid) -> dict:
        if not _is_index(qid, len(room["questions"])):
            raise PollError("unknown question")
        return room["questions"][qid]

    # -- teacher --
    def create_room(self) -> dict:
        now = time.time()
        with self.lock:
            self._expire(now)
            code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
            while code in self.rooms:
                code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
            self.rooms[code] = {"created": now, "current": None, "questions": [], "voters": set(), "recent_new": []}
        return {"code": code}

    def drop(self, code: str) -> None:
        with self.lock:
            self.rooms.pop(code, None)

    def push(self, code: str, question: dict) -> dict:
        """Add a question to the room and make it the one students see."""
        stem = str(question.get("stem") or "").strip()[:1000]
        options = question.get("options")
        if not stem or not isinstance(options, list) or not 2 <= len(options) <= MAX_OPTIONS:
            raise PollError(f"need a stem and 2-{MAX_OPTIONS} options")
        options = [str(o).strip()[:300] for o in options]
        if not all(options):
            raise PollError("options cannot be empty")
        answer = question.get("answer")
        with self.lock:
            room = self._room(code)
            if len(room["questions"]) >= MAX_QUESTIONS:
                raise PollClosed("this class has too many questions; start a new one")
            room["questions"].append(
                {
                    "stem": stem,
                    "options": options,
                    "answer": answer if _is_index(answer, len(options)) else None,
                    "explanation": str(question.get("explanation") or "").strip()[:1000],
                    "revealed": False,
                    "closed": False,
                    "votes": {},
                }
            )
            room["current"] = len(room["questions"]) - 1
            return {"qid": room["current"]}

    def show(self, code: str, qid) -> dict:
        with self.lock:
            room = self._room(code)
            self._question(room, qid)
            room["current"] = qid
        return {"qid": qid}

    def reveal(self, code: str, qid, revealed: bool = True) -> dict:
        """Show or hide the answer. Once shown, answering stays closed even if hidden again."""
        with self.lock:
            q = self._question(self._room(code), qid)
            q["revealed"] = bool(revealed)
            if revealed:
                q["closed"] = True
        return self.results(code, qid)

    def results(self, code: str, qid=None) -> dict:
        with self.lock:
            room = self._room(code)
            if qid is None:
                qid = room["current"]
            if qid is None:
                return {"code": code, "qid": None, "total": 0, "counts": [], "percent": [], "answer": None,
                        "percent_correct": None, "revealed": False, "closed": False}
            q = self._question(room, qid)
            counts = [0] * len(q["options"])
            for c in q["votes"].values():
                counts[c] += 1
            total = sum(counts)
            correct = round(100 * counts[q["answer"]] / total) if q["answer"] is not None and total else None
            return {
                "code": code,
                "qid": qid,
                "total": total,
                "counts": counts,
                "percent": [round(100 * c / total) if total else 0 for c in counts],
                "answer": q["answer"],
                "percent_correct": correct,
                "revealed": q["revealed"],
                "closed": q["closed"],
            }

    # -- students --
    def public(self, code: str) -> dict:
        """What a phone may see: the current question, never its answer before the reveal."""
        with self.lock:
            room = self._room(code)
            qid = room["current"]
            if qid is None:
                return {"qid": None}
            q = room["questions"][qid]
            out = {"qid": qid, "stem": q["stem"], "options": list(q["options"]), "revealed": q["revealed"],
                   "closed": q["closed"]}
            if q["revealed"]:
                out["answer"] = q["answer"]
                out["explanation"] = q["explanation"]
            return out

    def vote(self, code: str, voter: str, qid, choice) -> dict:
        if not VOTER_RE.fullmatch(voter or ""):
            raise PollError("bad voter id")
        with self.lock:
            room = self._room(code)
            q = self._question(room, qid)
            if qid != room["current"]:
                raise PollClosed("the teacher moved on to another question")
            if q["closed"]:
                raise PollClosed("answers are closed")
            if not _is_index(choice, len(q["options"])):
                raise PollError("bad choice")
            if voter not in room["voters"]:
                # Phones already in the room are never turned away; new ones are capped and throttled
                # so a script that knows the projected code cannot crowd out the class.
                now = time.time()
                room["recent_new"] = [t for t in room["recent_new"] if now - t < NEW_VOTER_WINDOW_S]
                if len(room["voters"]) >= self.max_voters:
                    raise PollClosed("this class is full")
                if len(room["recent_new"]) >= self.new_voter_burst:
                    raise PollBusy("too many new phones at once; try again in a few seconds")
                room["voters"].add(voter)
                room["recent_new"].append(now)
            q["votes"][voter] = choice
            return {"ok": True, "qid": qid, "choice": choice}
