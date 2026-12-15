"""
Game rooms: every game the app hosts, online (2 to 5 players, each on their own
device) or on one device (a "local" room).

One Streamlit server process serves every browser session, so a single
RoomStore held in that process is the source of truth for all games. Each
browser only sends actions ("roll", "reroll", "score", "cross") and renders a
copy of the shared state; nothing game-related lives in a browser session.

With a repository (abaka/repository.py; the app uses one JSON file per room in
a save folder), every room is saved after each change and read back when someone
opens it, so games survive reloads, dropped sessions, code updates and server
restarts (as long as the storage does).

This module has no Streamlit dependency so it can be unit-tested directly.

It logs to the "abaka" logger: warnings (a failed save, an unreadable file) and,
with `report_every`, a stats line per period (the app: once a minute).
"""

from __future__ import annotations

import gc
import hashlib
import hmac
import logging
import os
import re
import secrets
import sys
import threading
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote
from typing import Any, Dict, List, Optional, Sequence, Set, Union

from . import bot
from .effects import celebration
from .engine import GameEngine
from .models import Category
from .repository import FileRepository
from .saving import engine_from_data, engine_to_data

# No 0/O or 1/I, so codes are easy to read aloud and type.
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 5
# Every game also has a secret key, so that a game's code alone (seen on a screen, said aloud,
# guessed) opens nothing: its link and its full code carry both, "K7M2Q-8XJ4PN2R" (owner,
# Backlog item 31). 8 characters of CODE_ALPHABET are 40 bits: a thousand guesses a second
# would take 17 years on average for one game, and games are deleted after 30 days unused.
KEY_LENGTH = 8
MIN_PLAYERS = 2
MAX_PLAYERS = 5
MAX_NAME_LENGTH = 20
ROOM_TTL_SECONDS = 30 * 24 * 60 * 60  # rooms nobody touched for 30 days are dropped (owner, 2026-12-07)

# Rooms in memory (with a save folder; the files stay on disk and are loaded again on demand).
IDLE_IN_MEMORY_SECONDS = 30 * 60      # no page has looked at the room for this long
FINISHED_IN_MEMORY_SECONDS = 10 * 60  # a finished game, sooner
MAX_ROOMS_IN_MEMORY = 2000            # beyond this, the rooms seen least recently leave first
SWEEP_EVERY_SECONDS = 60
DISK_SWEEP_EVERY_SECONDS = 60 * 60    # expired files are deleted this often
RESULTS_KEPT = 100                    # finished games a room remembers for its running score

# Reactions players send each other in an online game, and the effects everyone sees
# after a great throw or a bonus (abaka/effects.py says which). Both live in the room's
# memory only (never saved).
REACTIONS = ("lucky", "mrlucky", "nice", "wow", "ouch", "hurry", "gg", "haha", "fire",
             "argh", "seriously", "unfair", "clown")
REACTION_EVERY_SECONDS = 2.0          # one reaction per seat this often
EVENTS_KEPT = 20                      # recent reactions and effects a room keeps for the pages
CHAT_KEPT = 50                        # chat messages a room keeps (memory only; deleted when the game ends)
MAX_MESSAGE_LENGTH = 200
MESSAGES_PER_WINDOW = 3               # a player may send this many messages...
MESSAGE_WINDOW_SECONDS = 3.0          # ...in this many seconds (about one a second, a short burst allowed)
_CODE_PATTERN = re.compile("^[%s]{%d}$" % (CODE_ALPHABET, CODE_LENGTH))
_KEY_PATTERN = re.compile("^[%s]{%d}$" % (CODE_ALPHABET, KEY_LENGTH))
_UNCHECKED = object()  # RoomStore._get: the caller already holds a seat, no key needed
# The computer player (abaka/bot.py, Backlog item 33). It plays seats of same-device games,
# through the store's own moves, one step every COMPUTER_PACE_SECONDS, so a person sees its
# throw, the dice it keeps, its rerolls and its move. Pages and apps poll the room (seen()),
# and a poll makes the computer's next step once it is due.
COMPUTER_PACE_SECONDS = 1.0
# After a computer's move the next computer waits this many paces before it rolls, so a person
# reads what the first one threw and wrote (its dice stay on the table: abaka/turns.py).
COMPUTER_REST_PACES = 2.5
COMPUTER_BUSY_SECONDS = 10.0          # a step being worked out; another poll may take over after this
_COMPUTER = object()                  # the "token" the store plays a computer seat with (never a string)
# How well the computer plays (owner, Backlog item 34): abaka/bot.py names the levels and says how
# each thinks. A game made without a level, or saved before there were levels, plays COMPUTER_LEVEL.
COMPUTER_LEVELS = bot.LEVELS
COMPUTER_LEVEL = bot.DEFAULT_LEVEL
# A seat belongs to the device that took it (owner, Backlog item 37). Another device gets it only
# when it is let in: by the seat's own device while that is here, by another player once it is not.
CLUB_TABLE_SECONDS = 60.0             # a club's page lists a waiting game this long after its waiting room was last open
SEAT_HERE_SECONDS = 20.0              # a seat's device is "here" this long after its page last checked the game
ASK_KEPT_SECONDS = 30.0               # a request to be let in lives this long after its device last asked about it
ASK_AGAIN_SECONDS = 60.0              # after a refusal, that seat takes no new request this long
_DEVICE_PATTERN = re.compile(r"^[A-Za-z0-9_-]{16,128}$")

log = logging.getLogger("abaka")


class RoomError(ValueError):
    """
    A request the room refused; the message is safe to show to the player. What a caller does
    about a refusal depends on its class (the ones below), never on the words of its message:
    the API's error codes come from them (abaka/api.py).
    """


class NotFound(RoomError):
    """No game with this code, or the key given with it is wrong: the two are told alike."""

    def __init__(self, message: str = "Game not found. Check the code, or ask for a new invite.") -> None:
        super().__init__(message)


class NotSeated(RoomError):
    """The token holds no seat in this game (the seat was taken back on another device)."""

    def __init__(self, message: str = "You are not seated in this game.") -> None:
        super().__init__(message)


class TryAgain(RoomError):
    """The server cannot take the request just now (a code update, no room left): later it can."""


class NotFinished(RoomError):
    """A new game was asked for at a table whose game is still being played."""

    def __init__(self, message: str = "The current game is not finished yet.") -> None:
        super().__init__(message)


class TooFast(RoomError):
    """A reaction sent too soon after the last one from the same seat. Nothing was sent."""


class NotYours(RoomError):
    """The seat belongs to another device: this one has to ask to be let in (RoomStore.ask)."""


class OutdatedPage(RoomError):
    """A move made on a page drawn before the room's latest change (a double tap, or a
    move by someone else meanwhile). Nothing was changed; the page only needs redrawing."""


# Characters never kept in a name or a message: control characters, invisible format
# characters (such as right-to-left overrides), and halves of surrogate pairs. JSON can carry
# half a pair ("\ud83d") but UTF-8 cannot, so one in a name or a message would break every
# page and connection that shows it, and the game's row in the database.
_NEVER_KEPT = ("Cc", "Cf", "Cs")


def clean_name(name: str, fallback: str, limit: int = MAX_NAME_LENGTH) -> str:
    """Spaces collapsed, at most `limit` characters, no control, invisible or broken
    characters (_NEVER_KEPT); `fallback` if nothing is left."""
    visible = "".join(ch for ch in (name or "") if unicodedata.category(ch) not in _NEVER_KEPT)
    name = " ".join(visible.split())[:limit]
    return name or fallback


def clean_message(text: str) -> str:
    """A chat message: no control, invisible or broken characters (_NEVER_KEPT), spaces
    collapsed, at most MAX_MESSAGE_LENGTH characters. Empty if nothing is left."""
    visible = "".join(" " if ch.isspace() else ch for ch in (text or "")
                      if ch.isspace() or unicodedata.category(ch) not in _NEVER_KEPT)
    return " ".join(visible.split())[:MAX_MESSAGE_LENGTH]


def member_key(name: str) -> str:
    """Who a name is in a club: the same name, whatever its capitals and spacing (abaka/clubs.py)."""
    return " ".join(name.split()).casefold()


def normalize_code(code: str) -> str:
    return "".join((code or "").split()).upper()


def full_code(code: str, key: str) -> str:
    """What players share and type to open a game: its code and its key, "K7M2Q-8XJ4PN2R"."""
    return f"{code}-{key}"


def split_code(text: str) -> "tuple[str, str]":
    """
    (code, key) from what a player typed or pasted: a full code ("K7M2Q-8XJ4PN2R", any case,
    with or without the dash or spaces) or a game's link (its ?room=). The key is "" when
    only a code was given (or an old link, from before games had keys).
    """
    text = (text or "").strip()
    found = re.search(r"[?&]room=([^&#\s]*)", text)
    if found:
        text = unquote(found.group(1))
    plain = "".join(ch for ch in text.upper() if ch.isalnum())
    if len(plain) == CODE_LENGTH + KEY_LENGTH:
        return plain[:CODE_LENGTH], plain[CODE_LENGTH:]
    return plain, ""


def within_limit(times: List[float], now: float, limit: int, window: float) -> "tuple[bool, List[float]]":
    """
    A simple rate limit: (allowed, the times to keep). Allowed while fewer than `limit` of
    `times` fall in the last `window` seconds; an allowed event is added to the times.
    """
    recent = [x for x in times if now - x < window]
    if len(recent) < limit:
        return True, recent + [now]
    return False, recent


def is_valid_code(code: str) -> bool:
    """A well-formed game code. Codes become file names, so nothing else ever reaches the disk."""
    return bool(_CODE_PATTERN.match(code))


class RoomView:
    """A point-in-time copy of a room, safe to read without the store lock."""

    def __init__(self, code: str, names: List[str], engine: Optional[GameEngine],
                 version: int, games_played: int, capacity: int, local: bool = False,
                 club: Optional[str] = None, results: Optional[List[dict]] = None,
                 picked: tuple = (), rerolled: tuple = (), picks: int = 0, events: tuple = (),
                 chat: tuple = (), last_event_id: int = 0, key: str = "", computers: tuple = (),
                 computer_level: Optional[str] = None, asks: tuple = (), held: tuple = (),
                 free: tuple = ()) -> None:
        self.code = code
        # Seats of a game moved online that no device holds yet (Backlog item 43): the first
        # device with the game's link takes one (reclaim).
        self.free = free
        self.held = held              # per seat: whether a device holds it (False: taken before devices were kept)
        # Devices asking to be let in to a seat: {"seat", "open"}. The seat's own page answers
        # at any time; the other players only once it is `open` (the seat's device is not here).
        self.asks = asks
        self.computers = computers    # seats the computer plays (abaka/bot.py)
        self.computer_level = computer_level  # how well it plays (bot.LEVELS); None without computers
        self.key = key                # the game's secret key: show it only to its players (full_code)
        self.names = names            # seated players, in seat order (seat 0 created the game)
        self.engine = engine
        self.version = version
        self.games_played = games_played
        self.capacity = capacity      # how many players the game is for
        self.local = local            # a same-device game: one browser plays every seat
        self.club = club              # the club whose table this room's games count for, if any
        self.results = results or []  # finished games, oldest first: {"game": n, "scores": [...]}
        self.picked = picked          # dice the player whose turn it is has picked to roll again
        self.rerolled = rerolled      # dice the last move rolled again (empty if it was not a reroll)
        self.events = events          # recent reactions and effects, oldest first (see _Room.events)
        self.chat = chat              # this game's chat messages, oldest first (see _Room.chat)
        # Changes with the room, the picked dice, a new event or a chat message: what pages poll.
        self.seen = (version, picks, last_event_id)

    @property
    def started(self) -> bool:
        return self.engine is not None

    def series(self) -> "tuple[List[int], int]":
        """The running score at this table: wins per seat, and the number of drawn games."""
        return series_wins(self.results, len(self.names))


def series_wins(results: List[dict], players: int) -> "tuple[List[int], int]":
    """Wins per seat over finished games (a shared top score is a draw, not a win), and draws."""
    wins, draws = [0] * players, 0
    for result in results:
        scores = result["scores"]
        if len(scores) != players:
            continue
        best = max(scores)
        winners = [i for i, score in enumerate(scores) if score == best]
        if len(winners) == 1:
            wins[winners[0]] += 1
        else:
            draws += 1
    return wins, draws


class _Room:
    def __init__(self, code: str, capacity: int, local: bool = False) -> None:
        self.code = code
        self.key = _new_key()   # a game's code alone opens nothing (KEY_LENGTH)
        self.capacity = capacity
        self.local = local
        self.names: List[str] = []
        self.tokens: List[str] = []
        self.engine: Optional[GameEngine] = None
        self.version = 0
        self.games_played = 0
        self.club: Optional[str] = None
        self.results: List[dict] = []
        self.updated_at = time.time()
        self.last_seen = self.updated_at  # when a page last looked at it (not saved)
        # Shown to the other players while a turn goes on; not saved, and cleared by every move.
        self.picked: tuple = ()           # dice the player whose turn it is has picked
        self.rerolled: tuple = ()         # dice the latest move rolled again, if it was a reroll
        self.picks = 0                    # counts changes of `picked`, so pages notice them
        # Reactions and effects (not saved; a rematch clears them). Each is a dict with an
        # increasing "id" (from the clock in ms, so ids keep growing after the room is loaded
        # again), "kind" ("reaction" or "effect"), "seat", "at" and its details. Never changed.
        self.events: List[dict] = []
        self.last_event_id = 0
        self.reacted_at: Dict[int, List[float]] = {}  # per seat: when it sent its latest reaction
        # The game's chat (online games): {"id", "seat", "text", "at"}, never saved, deleted by
        # the move that ends the game. Its ids come from the same clock as the events.
        self.chat: List[dict] = []
        self.said_at: Dict[int, List[float]] = {}     # per seat: when it sent its latest messages
        # Seats the computer plays (saved), and its turn in progress (not saved): when it last
        # did something that is not a move (showing the dice it keeps), the reroll it showed
        # (room version, dice), and when a poll started working out its next step.
        self.computers: List[int] = []
        self.computer_level = COMPUTER_LEVEL   # how well it plays: one of bot.LEVELS (saved)
        self.computer_at = 0.0
        self.computer_plan: Optional[tuple] = None
        self.computer_busy = 0.0
        # Whose seat is whose (Backlog item 37). Per seat, the hash of the secret its device keeps
        # (saved; None: no device yet, as in a game saved before). Not saved: when each seat's
        # page last checked the game, the requests to be let in (per seat: "ticket", "device",
        # "polled", "open", "answer"), and when a seat last refused one.
        self.devices: List[Optional[str]] = []
        # Seats of a game moved from one device to online play that nobody has taken yet (saved).
        # The first device with the game's link takes one; until then it holds no device.
        self.free_seats: List[int] = []
        self.here: Dict[int, float] = {}
        self.asks: Dict[int, dict] = {}
        self.ask_refused: Dict[int, float] = {}

    def _next_id(self) -> "tuple[int, float]":
        now = time.time()
        self.last_event_id = max(self.last_event_id + 1, int(now * 1000))
        return self.last_event_id, now

    def add_event(self, event: dict) -> None:
        event_id, now = self._next_id()
        self.events = (self.events + [dict(event, id=event_id, at=now)])[-EVENTS_KEPT:]

    def add_message(self, seat: int, text: str) -> None:
        message_id, now = self._next_id()
        self.chat = (self.chat + [{"id": message_id, "seat": seat, "text": text, "at": now}])[-CHAT_KEPT:]

    def touch(self) -> None:
        self.version += 1
        self.updated_at = time.time()

    def to_data(self) -> dict:
        return {
            "code": self.code, "key": self.key, "capacity": self.capacity, "local": self.local,
            "names": list(self.names), "tokens": list(self.tokens),
            "engine": engine_to_data(self.engine) if self.engine is not None else None,
            "version": self.version, "games_played": self.games_played, "updated_at": self.updated_at,
            "club": self.club, "results": [dict(r, scores=list(r["scores"])) for r in self.results],
            "computers": list(self.computers), "computer_level": self.computer_level,
            "devices": list(self.devices), "free_seats": list(self.free_seats),
        }

    @classmethod
    def from_data(cls, d: dict) -> "_Room":
        room = cls(d["code"], int(d["capacity"]), bool(d.get("local", False)))
        # A game saved before games had keys gets one now (a new one, from _Room); the store saves it.
        room.key = d["key"] if _KEY_PATTERN.match(str(d.get("key") or "")) else room.key
        room.names = list(d["names"])
        room.tokens = list(d["tokens"])
        room.engine = engine_from_data(d["engine"]) if d.get("engine") else None
        room.version = int(d["version"])
        room.games_played = int(d["games_played"])
        room.updated_at = float(d["updated_at"])
        room.club = d.get("club")
        room.results = [{"game": int(r["game"]), "scores": [int(x) for x in r["scores"]]}
                        for r in d.get("results") or []]
        room.computers = sorted({int(x) for x in d.get("computers") or [] if 0 <= int(x) < len(room.names)})
        # A game saved before the computer had levels goes on as it played: at its best.
        level = d.get("computer_level")
        room.computer_level = level if level in COMPUTER_LEVELS else COMPUTER_LEVEL
        devices = [x if isinstance(x, str) else None for x in d.get("devices") or []]
        room.devices = (devices + [None] * len(room.names))[:len(room.names)]
        room.free_seats = sorted({int(x) for x in d.get("free_seats") or []
                                  if 0 <= int(x) < len(room.names) and room.devices[int(x)] is None})
        room.last_seen = time.time()
        return room


class RoomStore:
    """
    Thread-safe registry of rooms. Streamlit runs each session in its own thread.

    One lock guards the rooms. Engines are copy-on-write: a move works on a clone and
    installs it, and an installed engine is never changed again, so view() hands it
    out without copying (readers must not change it either). Rooms are saved after
    the lock is released (_write), so slow storage never holds up other games.
    """

    def __init__(self, starting_throw: bool = True, save_dir: Union[str, Path, None] = None,
                 report_every: Optional[float] = None, repository=None, on_game_over=None,
                 computer_pace: float = COMPUTER_PACE_SECONDS, club_check=None) -> None:
        """
        starting_throw: each game opens with the starting throw (lowest total goes first).
        save_dir: keep every room in a JSON file there (a FileRepository). Saved rooms are
            loaded when someone opens them, and rooms nobody looks at leave memory.
        report_every: log a stats line this often, in seconds (None: never). It is
            written by a poll, so a server nobody has open stays quiet.
        repository: where rooms are kept, instead of save_dir (see abaka/repository.py).
            Without either, rooms live in memory only.
        on_game_over: called with a result dict when a game ends (after the lock is
            released): room, game (its number in the room), club, names, scores, at.
            The app records club games with it (abaka/clubs.py).
        computer_pace: seconds between the computer's steps (tests: 0).
        club_check: called as club_check(club, name, device) before a name takes a seat in
            a club's online game, without the lock; it raises (any ValueError) when that
            name may not play from that device: a club member with a PIN
            (ClubStore.check_player). Its message becomes the refusal.
        """
        self.computer_pace = computer_pace
        self._lock = threading.Lock()
        self._rooms: Dict[str, _Room] = {}
        self._closed = 0  # counts rooms deleted for good (_unsave)
        self._closing: Set[str] = set()  # their codes, while storage is deleting them
        self._retired = False
        self.starting_throw = starting_throw
        self.on_game_over = on_game_over
        self.club_check = club_check
        if repository is None and save_dir is not None:
            repository = FileRepository(save_dir)
        self._repository = repository
        self.save_dir = getattr(repository, "folder", None)  # for files: the save folder
        self._last_sweep = time.time()
        self._last_disk_sweep = 0.0
        # The stats line: counts since the last one (_counts under self._lock; _saves, the
        # count, seconds in total, slowest and failures, under self._stats_lock).
        self.report_every = report_every
        self._counts: Dict[str, int] = {}
        self._stats_lock = threading.Lock()
        self._saves = [0, 0.0, 0.0, 0]
        self._counted_since = time.time()
        self._gc_full_runs = _full_collections()
        if repository is not None:
            self._clean_up_at_start()

    def retire(self) -> None:
        """
        This store's code has been replaced by an update (see abaka_ui.get_store): stop
        serving and free the rooms. The new store reads them back from disk, so writes
        already under way finish first.
        """
        with self._lock:
            self._retired = True
            self._rooms.clear()
        if self._repository is not None:
            self._repository.wait()
            close = getattr(self._repository, "close", None)  # a database connection
            if close is not None:
                close()
        log.info("store retired after a code update; the new store reads the games from disk")

    def storage(self) -> str:
        """
        Where games are kept, for the home page: "database", "files", "memory", or
        "database:<why>" when a database is set up but not in use (see
        PostgresRepository.status: password, unreachable, error, not connected yet).
        """
        repository = self._repository
        if repository is None:
            return "memory"
        status = getattr(repository, "status", None)
        if status is None:
            return "files"
        state = status()
        return "database" if state == "connected" else f"database:{state}"

    # ----- lobby -----
    def create(self, host_name: str, players: int = 2, club: Optional[str] = None,
               device: Optional[str] = None) -> "tuple[str, str]":
        """
        Open a new room for `players` players. Returns (room_code, seat_token) for the host.
        With `club`, its games count for that club's table. `device`: the secret the host's
        device keeps, which brings it back to its seat later (reclaim).
        """
        if not MIN_PLAYERS <= int(players) <= MAX_PLAYERS:
            raise RoomError(f"A game is for {MIN_PLAYERS} to {MAX_PLAYERS} players.")
        self._check_club_player(club, clean_name(host_name, "Player 1"), device)
        with self._lock:
            self._make_room_for_one_more()
            code = self._new_code()
            room = _Room(code, int(players))
            room.club = club
            self._rooms[code] = room
            self._count("created")
            token = self._seat(room, clean_name(host_name, "Player 1"), device)
            pending = self._snapshot(room)
        self._write(pending)
        return code, token

    def create_local(self, names: List[str], club: Optional[str] = None,
                     computers: Sequence[int] = (), level: Optional[str] = None) -> "tuple[str, str]":
        """
        A same-device game: every seat is played from one browser, and the game starts at once.
        It gets a code like an online game, so it can be continued later from its link or code.
        `computers`: the seats (positions in `names`) the computer plays. At least one seat is
        a person's, and games against the computer do not count for a club's table.
        `level`: how well the computer plays, one of COMPUTER_LEVELS (None: COMPUTER_LEVEL).
        """
        if not MIN_PLAYERS <= len(names) <= MAX_PLAYERS:
            raise RoomError(f"A game is for {MIN_PLAYERS} to {MAX_PLAYERS} players.")
        computers = sorted(set(computers))
        if any(not 0 <= seat < len(names) for seat in computers):
            raise RoomError("That seat does not exist.")
        if len(computers) == len(names):
            raise RoomError("At least one player must be a person.")
        if computers and club is not None:
            raise RoomError("Games against the computer do not count for a club.")
        if level is not None and level not in COMPUTER_LEVELS:
            raise RoomError("That level does not exist.")
        with self._lock:
            self._make_room_for_one_more()
            code = self._new_code()
            room = _Room(code, len(names), local=True)
            room.club = club
            token = secrets.token_urlsafe(16)
            room.names = [clean_name(n, f"Player {i}") for i, n in enumerate(names, 1)]
            room.tokens = [token] * len(names)  # one browser holds every seat
            room.devices = [None] * len(names)
            room.computers = computers
            room.computer_level = level or COMPUTER_LEVEL
            room.engine = _new_engine(room, self.starting_throw)
            self._rooms[code] = room
            self._count("created")
            pending = self._snapshot(room)
        self._write(pending)
        return code, token

    def resume_local(self, code: str, key: Optional[str]) -> str:
        """Continue a same-device game from its link or full code (on any browser). Returns its token."""
        with self._lock:
            room = self._get(code, key)
            if not room.local:
                raise RoomError("This is an online game: join it or rejoin as one of its players.")
            return room.tokens[0]

    def join(self, code: str, name: str, key: Optional[str], device: Optional[str] = None) -> str:
        """
        Take a free seat in a room, with its key (from the link or the full code). The game
        starts once every seat is taken. `device`: the secret this device keeps (see create). In a club game a name already at the table (ignoring
        capitals and spaces) is refused: the club counts it as one member, who would then play
        against themselves. A club member with a PIN joins only from a device signed in as them
        (club_check).
        """
        with self._lock:
            club = self._get(code, key).club
        if club is not None:
            self._check_club_player(club, clean_name(name, ""), device)
        with self._lock:
            room = self._get(code, key)
            if room.engine is not None or len(room.names) >= room.capacity:
                raise RoomError("This game is already full.")
            seat_no = len(room.names) + 1
            name = clean_name(name, f"Player {seat_no}")
            if room.club is not None and member_key(name) in {member_key(n) for n in room.names}:
                raise RoomError("Each player needs a different name.")
            name = _distinct(name, room.names)
            token = self._seat(room, name, device)
            if len(room.names) == room.capacity:
                room.engine = _new_engine(room, self.starting_throw)
            room.touch()
            pending = self._snapshot(room)
        self._write(pending)
        return token

    def _check_club_player(self, club: Optional[str], name: str, device: Optional[str]) -> None:
        """Called without the lock: the clubs may read storage. See club_check."""
        if club is None or self.club_check is None or not name:
            return
        try:
            self.club_check(club, name, device)
        except RoomError:
            raise
        except ValueError as e:
            raise RoomError(str(e)) from None

    def start_now(self, code: str, token: str) -> None:
        """The creator starts the game early with the players who have joined (at least two)."""
        with self._lock:
            room = self._get(code)
            if not room.tokens or token != room.tokens[0]:
                raise RoomError("Only the player who created the game can start it.")
            if room.engine is not None:
                raise RoomError("The game has already started.")
            if len(room.names) < MIN_PLAYERS:
                raise RoomError("Wait until at least one more player has joined.")
            room.capacity = len(room.names)
            room.engine = _new_engine(room, self.starting_throw)
            room.touch()
            pending = self._snapshot(room)
        self._write(pending)

    def leave(self, code: str, token: str) -> None:
        """
        Give up a seat in the waiting room, before the game starts.

        Later players move up one seat, so if the creator leaves, the next player in
        join order becomes the creator (and can start the game). A room nobody is
        left in is closed. Once the game has started, seats are kept, so a player
        who left can rejoin from the link; this does nothing then.
        """
        with self._lock:
            room = self._room(code)
            if room is None or room.engine is not None or token not in room.tokens:
                return
            seat = room.tokens.index(token)
            del room.names[seat]
            del room.tokens[seat]
            del room.devices[seat]
            if room.asks:
                room._next_id()
            room.here, room.asks, room.ask_refused = {}, {}, {}  # the seats moved up
            if not room.names:
                del self._rooms[room.code]
                self._unsave(room.code)
                return
            room.touch()
            pending = self._snapshot(room)
        self._write(pending)

    def discard(self, code: str, token: str) -> None:
        """
        Delete a same-device game for good, whatever its state (a tester, 2026-12-14: unfinished
        saved games pile up). Its one token proves the game is the caller's to delete. An online
        game is never deleted this way: it is the other players' too.
        """
        with self._lock:
            room = self._get(code)
            if not token or token not in room.tokens:
                raise NotSeated()
            if not room.local:
                raise RoomError("Only a game on one device can be deleted.")
            del self._rooms[room.code]
            self._unsave(room.code)

    def club_tables(self, club: Optional[str], limit: int = 5) -> List[dict]:
        """
        A club's online games that wait for players, the newest first: their full code, who is
        there and for how many the game is. For the club's page, so a club's player joins from
        there. Only games whose waiting room someone has open (seen in the last
        CLUB_TABLE_SECONDS), and only those in memory: nothing is read from storage.
        """
        if not club:
            return []
        now = time.time()
        with self._lock:
            waiting = [room for room in self._rooms.values()
                       if room.club == club and not room.local and room.engine is None and room.names
                       and len(room.names) < room.capacity and now - room.last_seen <= CLUB_TABLE_SECONDS]
            waiting.sort(key=lambda room: -room.updated_at)
            return [{"code": room.code, "key": room.key, "names": list(room.names), "capacity": room.capacity}
                    for room in waiting[:limit]]

    def reclaim(self, code: str, seat: int, key: Optional[str], device: Optional[str] = None) -> str:
        """
        Come back to a seat on the device that holds it (after a page refresh, a dropped
        session), with the game's key and the device's secret. The seat gets a fresh token, so
        whichever tab held it before stops controlling it. Any other device is refused
        (NotYours) and has to be let in (ask): knowing a game's link is not enough to play as
        one of its players (owner, Backlog item 37).
        """
        with self._lock:
            room = self._get(code, key)
            free = room.club if seat in room.free_seats and 0 <= seat < len(room.names) else None
            name = room.names[seat] if free else ""
        if free:  # a free seat of a club game: the name's PIN still counts
            self._check_club_player(free, name, device)
        with self._lock:
            room = self._get(code, key)
            if not 0 <= seat < len(room.names):
                raise RoomError("That seat does not exist.")
            if room.local:
                return room.tokens[0]
            mine = _device_hash(device)
            if seat in room.free_seats and mine is not None:
                room.asks.pop(seat, None)     # a seat of a game moved online: the first device takes it
                token = self._take(room, seat, mine)
                pending = self._snapshot(room)
            else:
                if not _same_device(room.devices[seat], mine):
                    raise NotYours("This seat is held on another device. Ask to be let in.")
                token = self._take(room, seat, room.devices[seat])
                pending = self._snapshot(room)
        self._write(pending)
        return token

    def move_online(self, code: str, token: str, seat: Optional[int], device: Optional[str]) -> Optional[str]:
        """
        A same-device game goes on online (Backlog item 43): each player on a device of their own.
        This device keeps `seat` (None: none of them, as a screen the players shared), and returns
        its new token; every other seat is free until the first device with the game's link takes
        it (reclaim). The game itself goes on where it was. Not for a game with the computer, which
        plays only on one device.
        """
        with self._lock:
            room = self._get(code)
            if not room.local or token not in room.tokens:
                raise NotSeated()
            if room.engine is None or room.engine.is_game_over():
                raise RoomError("Only a game being played can move.")
            if room.computers:
                raise RoomError("A game with the computer is played on one device.")
            mine = _device_hash(device)
            if seat is not None and (not 0 <= seat < len(room.names) or mine is None):
                raise RoomError("That seat does not exist.")
            room.local = False
            room.tokens = [secrets.token_urlsafe(16) for _ in room.names]
            room.devices = [mine if i == seat else None for i in range(len(room.names))]
            room.free_seats = [i for i in range(len(room.names)) if i != seat]
            room.here, room.asks, room.ask_refused = {}, {}, {}
            room.picked, room.rerolled = (), ()
            room.touch()
            pending = self._snapshot(room)
        self._write(pending)
        return room.tokens[seat] if seat is not None else None

    def move_to_device(self, code: str, token: str) -> str:
        """
        An online game goes on on this device alone, as a same-device game (Backlog item 43): any
        seated player may do it, for the whole table. The other players' tokens stop working; the
        game's link still opens it, on any device, as any same-device game's does. Returns the
        token that plays every seat.
        """
        with self._lock:
            room = self._get(code)
            if room.local or token not in room.tokens:
                raise NotSeated()
            if room.engine is None or room.engine.is_game_over():
                raise RoomError("Only a game being played can move.")
            new = secrets.token_urlsafe(16)
            room.local = True
            room.tokens = [new] * len(room.names)
            room.devices = [None] * len(room.names)
            room.free_seats = []
            room.here, room.asks, room.ask_refused = {}, {}, {}
            room.picked, room.rerolled = (), ()
            room.chat = []  # the chat is for online games
            room._next_id()  # the other pages notice at once
            room.touch()
            pending = self._snapshot(room)
        self._write(pending)
        return new

    def device_seat(self, code: str, key: Optional[str], device: Optional[str]) -> Optional[int]:
        """The seat of this game that this device holds (it may reclaim it), or None."""
        with self._lock:
            room = self._get(code, key)
            mine = _device_hash(device)
            if room.local or mine is None:
                return None
            return next((i for i, held in enumerate(room.devices) if _same_device(held, mine)), None)

    def own(self, code: str, token: str, device: Optional[str]) -> None:
        """
        The device that holds this seat's token keeps this secret from now on. For seats taken
        before devices were remembered (a game saved before), and for a browser whose secret
        changed while its page stayed open. Not a move: the room's version stays as it is (a
        change would refuse the next click of every page of the game as outdated), so it is
        saved with the game's next change. Pages call it on every run; it costs a comparison.
        """
        with self._lock:
            room = self._room(code)
            mine = _device_hash(device)
            if room is None or room.local or mine is None or token not in room.tokens:
                return
            seat = room.tokens.index(token)
            if not _same_device(room.devices[seat], mine):
                room.devices[seat] = mine

    def ask(self, code: str, seat: int, key: Optional[str], device: Optional[str]) -> str:
        """
        Ask to be let in to a seat from a device that does not hold it (a new phone, a browser
        that lost its secret), with the game's key. Returns a ticket to ask about the answer
        with (asked). The seat's own page can answer at once; the other players can once the
        seat's device is not here. One request per seat at a time, and none for
        ASK_AGAIN_SECONDS after a refusal (TooFast).
        """
        with self._lock:
            room = self._get(code, key)
            mine = _device_hash(device)
            if room.local or mine is None or not 0 <= seat < len(room.names):
                raise RoomError("That seat does not exist.")
            now = time.time()
            self._tidy_asks(room, now)
            if now - room.ask_refused.get(seat, 0.0) < ASK_AGAIN_SECONDS:
                raise TooFast("This seat was just refused. Try again in a minute.")
            current = room.asks.get(seat)
            if current is not None and current["device"] != mine:
                raise TooFast("Someone has just asked for this seat. Try again in a moment.")
            for other in [s for s, a in room.asks.items() if a["device"] == mine]:
                del room.asks[other]  # one request per device
            ticket = secrets.token_urlsafe(16)
            room.asks[seat] = {"ticket": ticket, "device": mine, "polled": now, "answer": None,
                               "open": not self._is_here(room, seat, now)}
            room._next_id()  # the players' pages notice
            return ticket

    def asked(self, code: str, seat: int, key: Optional[str], ticket: str,
              device: Optional[str]) -> "tuple[str, Optional[str]]":
        """
        What became of a request (ask): ("waiting", None), ("refused", None), ("gone", None) if
        it lapsed or the game changed, or ("in", token) once someone let this device in. The
        seat changes hands at that moment, not before: its old device plays on until the new one
        has come for it. Asking keeps the request alive (ASK_KEPT_SECONDS).
        """
        pending = None
        with self._lock:
            room = self._get(code, key)
            now = time.time()
            self._tidy_asks(room, now)
            mine = _device_hash(device)
            request = room.asks.get(seat) if not room.local else None
            if (request is None or mine is None or request["device"] != mine
                    or not hmac.compare_digest(str(ticket), request["ticket"])):
                return "gone", None
            request["polled"] = now
            if request["answer"] is None:
                return "waiting", None
            del room.asks[seat]
            if not request["answer"]:
                return "refused", None
            token = self._take(room, seat, mine)
            pending = self._snapshot(room)
        self._write(pending)
        return "in", token

    def answer(self, code: str, token: str, seat: int, let_in: bool) -> None:
        """
        A seated player answers a request to be let in to `seat`. The seat's own holder may
        always answer (it is their other device, or it is not them). Another player may only
        once the seat's device is not here: then the table decides who sits at it.
        """
        with self._lock:
            room = self._get(code)
            if token not in room.tokens:
                raise NotSeated()
            me = room.tokens.index(token)
            now = time.time()
            room.here[me] = now
            self._tidy_asks(room, now)
            request = room.asks.get(seat)
            if request is None or request["answer"] is not None:
                raise RoomError("Nobody is asking for that seat any more.")
            if me != seat and not request["open"]:
                raise RoomError("That player is here and decides.")
            request["answer"] = bool(let_in)
            if not let_in:
                room.ask_refused[seat] = now
            room._next_id()

    @staticmethod
    def _take(room: _Room, seat: int, device: Optional[str]) -> str:
        """The seat changes hands: a new token, held by this device. Call with the lock held."""
        token = secrets.token_urlsafe(16)
        room.tokens[seat] = token
        room.devices[seat] = device
        if seat in room.free_seats:  # however it was taken (reclaim, or let in after asking): no longer free
            room.free_seats.remove(seat)
        room.here.pop(seat, None)
        room.touch()
        return token

    @staticmethod
    def _is_here(room: _Room, seat: int, now: float) -> bool:
        return now - room.here.get(seat, 0.0) < SEAT_HERE_SECONDS

    def _tidy_asks(self, room: _Room, now: float) -> None:
        """
        Requests whose device stopped asking are dropped, and a request is open to the other
        players while its seat's device is not here. Call with the lock held.
        """
        changed = False
        for seat, request in list(room.asks.items()):
            if now - request["polled"] > ASK_KEPT_SECONDS or seat >= len(room.names):
                del room.asks[seat]
                changed = True
            elif request["open"] == self._is_here(room, seat, now):
                request["open"], changed = not request["open"], True  # its device went, or is back
        if changed:
            room._next_id()

    # ----- reading -----
    def exists(self, code: str) -> bool:
        """Whether there is a game with this code. Only for pages already in it: it says nothing
        to someone who has only the code (opens() needs the key)."""
        with self._lock:
            return self._room(code) is not None

    def opens(self, code: str, key: Optional[str]) -> bool:
        """Whether this key opens the game with this code (false too if there is no such game)."""
        with self._lock:
            room = self._room(code)
            return room is not None and _key_matches(room, key)

    def seat_of(self, code: str, token: Optional[str]) -> Optional[int]:
        """Seat index for this token, or None if the token no longer controls a seat."""
        with self._lock:
            room = self._room(code)
            if room is None or not token or token not in room.tokens:
                return None
            return room.tokens.index(token)

    def version(self, code: str) -> int:
        """Changes whenever the room changes; -1 if the room is gone. Cheap to poll."""
        with self._lock:
            self._count("polls")
            room = self._room(code)
            version = room.version if room else -1
        self._report_if_due()
        return version

    def view(self, code: str) -> RoomView:
        """The room as it is now. The engine is shared, not copied: do not change it."""
        with self._lock:
            self._count("views")
            room = self._get(code)
            return RoomView(room.code, list(room.names), room.engine, room.version, room.games_played,
                            room.capacity, room.local, room.club, list(room.results),
                            room.picked, room.rerolled, room.picks, tuple(room.events), tuple(room.chat),
                            room.last_event_id, room.key, tuple(room.computers),
                            room.computer_level if room.computers else None,
                            tuple({"seat": seat, "open": request["open"]}
                                  for seat, request in sorted(room.asks.items()) if request["answer"] is None),
                            tuple(held is not None for held in room.devices),
                            tuple(room.free_seats))

    def seen(self, code: str, token: Optional[str] = None):
        """
        (version, picks, latest event id): changes when the room changes, the player whose turn
        it is picks other dice, or a reaction, effect or chat message arrives. Pages poll it
        (RoomView.seen is the value they were drawn from). Cheap. With a seat's `token`, the
        poll also says that seat's device is here (SEAT_HERE_SECONDS).
        """
        with self._lock:
            self._count("polls")
            room = self._room(code)
            if room is not None and not room.local:
                now = time.time()
                if token is not None and token in room.tokens:
                    room.here[room.tokens.index(token)] = now
                if room.asks:
                    self._tidy_asks(room, now)
            seen = (room.version, room.picks, room.last_event_id) if room else (-1, 0, 0)
            due = self._computer_due(room) if room is not None and room.computers else None
        self._report_if_due()
        if due is not None and self._play_computer(code, *due):
            with self._lock:
                room = self._room(code)
                seen = (room.version, room.picks, room.last_event_id) if room else (-1, 0, 0)
        return seen

    # ----- the computer player -----
    def _computer_due(self, room: _Room):
        """
        (engine, version, plan, level) if the computer's next step in this room is due: it is a
        computer seat's turn, the latest change is COMPUTER_PACE_SECONDS old, and no other poll
        is working it out. Marks the room as busy. Call with the lock held.
        """
        engine = room.engine
        if engine is None or engine.is_game_over() or engine.current not in room.computers:
            return None
        now = time.time()
        after_a_computer = (not engine.dice and not engine.choosing_first_player
                            and engine.last_move is not None and engine.last_move[0] in room.computers)
        pace = self.computer_pace * (COMPUTER_REST_PACES if after_a_computer else 1)
        if now - max(room.updated_at, room.computer_at) < pace:
            return None
        if now - room.computer_busy < COMPUTER_BUSY_SECONDS:
            return None
        room.computer_busy = now
        plan = room.computer_plan if room.computer_plan and room.computer_plan[0] == room.version else None
        return engine, room.version, plan, room.computer_level

    def _play_computer(self, code: str, engine: GameEngine, version: int, plan, level: str) -> bool:
        """
        The computer's next step in this room, worked out without the lock (the engine is an
        installed one, never changed) and made through the store's own moves with the version
        it was worked out on: if anything changed meanwhile, it is refused and nothing happens.
        Before a reroll it first shows the dice it will roll again (a step of its own, not a
        move). True if it did something.
        """
        done, step = False, None
        try:
            if plan is not None:
                step = ("reroll", plan[1])
            else:
                try:
                    step = bot.next_step(engine, level)
                except Exception as e:  # noqa: BLE001 - a fault in the bot must never stop the game
                    log.warning("the computer could not choose a step in game %s: %s", code, e)
                    step = bot.fallback_step(engine)
                if step[0] == "reroll":
                    with self._lock:
                        room = self._room(code)
                        if room is None or room.version != version:
                            return False
                        room.picked = tuple(sorted(step[1]))
                        room.picks += 1
                        room.computer_plan = (version, room.picked)
                        room.computer_at = time.time()
                    return True
            kind = step[0]
            if kind == "throw":
                self.throw_for_start(code, _COMPUTER, expected_version=version)
            elif kind == "roll":
                self.roll(code, _COMPUTER, expected_version=version)
            elif kind == "reroll":
                self.reroll(code, _COMPUTER, list(step[1]), expected_version=version)
            elif kind == "score":
                self.score(code, _COMPUTER, step[1], step[2], expected_version=version)
            else:
                self.cross(code, _COMPUTER, step[1], step[2], expected_version=version)
            done = True
        except RoomError:
            pass  # the room changed meanwhile (another poll, a rematch): nothing was done
        except (ValueError, RuntimeError, IndexError) as e:
            log.warning("the computer's step %r was refused in game %s: %s", step, code, e)
        finally:
            with self._lock:
                room = self._rooms.get(normalize_code(code))
                if room is not None:
                    room.computer_busy = 0.0
                    if done:
                        room.computer_plan = None
        return done

    # ----- playing -----
    # Each move may name the room version the player's page was drawn from
    # (`expected_version`); if the room has changed since, the move is refused with
    # OutdatedPage, so a double tap or a stale page never makes a move nobody saw.
    def throw_for_start(self, code: str, token: str, expected_version: Optional[int] = None) -> None:
        """This player's throw in the starting throw that decides who goes first."""
        def action(engine: GameEngine) -> None:
            if not engine.choosing_first_player:
                raise RoomError("The first player has already been decided.")
            engine.throw_for_start()
        self._act(code, token, action, expected_version)

    def roll(self, code: str, token: str, expected_version: Optional[int] = None) -> None:
        """First roll of the turn."""
        def action(engine: GameEngine) -> None:
            if engine.dice:
                raise RoomError("You have already rolled this turn.")
            engine.start_turn()
        self._act(code, token, action, expected_version)

    def reroll(self, code: str, token: str, indices: List[int], expected_version: Optional[int] = None) -> None:
        chosen = tuple(sorted(set(indices)))

        def action(engine: GameEngine) -> None:
            _require_rolled(engine)
            if engine.rolls_left <= 0:
                raise RoomError("No rerolls left.")
            engine.reroll(list(chosen))

        def show(room: _Room) -> None:
            room.rerolled = chosen  # the others see exactly which dice were rolled again
        self._act(code, token, action, expected_version, after=show)

    def pick(self, code: str, token: str, indices: List[int]) -> None:
        """
        The dice the player whose turn it is has picked to roll again, so the other players
        see them. Not a move: the game and the room version stay as they are (a reroll pressed
        right after a pick is not refused as outdated), nothing is saved, and the next move
        clears the picks. Same-device games keep their picks in the page.
        """
        with self._lock:
            room = self._get(code)
            if room.local:
                return
            engine = self._check_turn(room, token)
            if not engine.dice or engine.rolls_left <= 0:
                raise RoomError("No rerolls left.")
            picked = tuple(sorted({i for i in indices if 0 <= i < len(engine.dice)}))
            if picked != room.picked:
                room.picked = picked
                room.picks += 1

    def react(self, code: str, token: str, reaction: str, to: Optional[int] = None) -> None:
        """
        A reaction (one of REACTIONS) from this player to everyone at the table, or aimed at
        the player in seat `to`. Online games only; anyone seated may react, at any time. Not
        a move: the room version stays as it is and nothing is saved. One per seat every
        REACTION_EVERY_SECONDS (TooFast otherwise).
        """
        if reaction not in REACTIONS:
            raise RoomError("Unknown reaction.")
        with self._lock:
            room = self._get(code)
            if token not in room.tokens:
                raise NotSeated()
            if room.local:
                return  # everyone shares one screen
            seat = room.tokens.index(token)
            if to is not None and not (0 <= to < len(room.names) and to != seat):
                to = None
            allowed, room.reacted_at[seat] = within_limit(room.reacted_at.get(seat, []), time.time(), 1,
                                                          REACTION_EVERY_SECONDS)
            if not allowed:
                raise TooFast("One reaction every two seconds, please.")
            room.add_event({"kind": "reaction", "seat": seat, "to": to, "reaction": reaction})

    def say(self, code: str, token: str, text: str) -> None:
        """
        A chat message from this player to the table, while an online game is being played.
        Anyone seated may write, whoever's turn it is. Cleaned like a name (no control or
        invisible characters) and cut to MAX_MESSAGE_LENGTH; an empty message is ignored.
        Not a move: the room version stays as it is. Never saved, and the move that ends the
        game deletes the chat (owner: "The chat should be deleted once the game is over").
        At most MESSAGES_PER_WINDOW per seat in MESSAGE_WINDOW_SECONDS (TooFast otherwise).
        """
        text = clean_message(text)
        if not text:
            return
        with self._lock:
            room = self._get(code)
            if token not in room.tokens:
                raise NotSeated()
            if room.local:
                return  # everyone shares one screen
            if room.engine is None:
                raise RoomError("Waiting for the second player to join.")
            if room.engine.is_game_over():
                raise RoomError("The game is over.")
            seat = room.tokens.index(token)
            allowed, room.said_at[seat] = within_limit(room.said_at.get(seat, []), time.time(),
                                                       MESSAGES_PER_WINDOW, MESSAGE_WINDOW_SECONDS)
            if not allowed:
                raise TooFast("Slow down a little: about one message a second.")
            room.add_message(seat, text)

    def score(self, code: str, token: str, category: Category, slot_index: int,
              expected_version: Optional[int] = None) -> None:
        def action(engine: GameEngine) -> None:
            _require_rolled(engine)
            engine.record_score(category, slot_index)
        self._act(code, token, action, expected_version)

    def cross(self, code: str, token: str, category: Category, slot_index: int,
              expected_version: Optional[int] = None) -> None:
        def action(engine: GameEngine) -> None:
            _require_rolled(engine)
            engine.record_cross(category, slot_index)
        self._act(code, token, action, expected_version)

    def rematch(self, code: str, token: str) -> None:
        """Start a fresh game with the same players once the current one is over."""
        with self._lock:
            room = self._get(code)
            if token not in room.tokens:
                raise NotSeated()
            if room.engine is None or not room.engine.is_game_over():
                raise NotFinished()
            room.games_played += 1
            room.engine = _new_engine(room, self.starting_throw)
            room.events, room.chat = [], []  # last_event_id stays, so ids keep growing
            room.touch()
            pending = self._snapshot(room)
        self._write(pending)

    # ----- internals -----
    @staticmethod
    def _check_turn(room: _Room, token: str, expected_version: Optional[int] = None) -> GameEngine:
        """
        The room's game, if the player holding `token` may act in it now. Call with the lock held.
        The computer's seats are played only by the store itself (token _COMPUTER).
        """
        if token is _COMPUTER:
            if room.engine is None or room.engine.current not in room.computers:
                raise RoomError("It is not your turn.")
        elif token not in room.tokens:
            raise NotSeated()
        if expected_version is not None and room.version != expected_version:
            raise OutdatedPage("This page was out of date, so the move was not made.")
        if room.engine is None:
            raise RoomError("Waiting for the second player to join.")
        if room.engine.is_game_over():
            raise RoomError("The game is over.")
        if token is not _COMPUTER and room.engine.current in room.computers:
            raise RoomError("It is the computer's turn.")
        if not room.local and token is not _COMPUTER and room.tokens.index(token) != room.engine.current:
            raise RoomError("It is not your turn.")
        return room.engine

    def _act(self, code: str, token: str, action, expected_version: Optional[int] = None,
             after=None) -> None:
        """Run one move for the player holding `token`, atomically. `after(room)` runs once it succeeded."""
        with self._lock:
            room = self._get(code)
            # Work on a copy so a rejected move can never leave the room half-updated, and so the
            # engine that views have handed out never changes (copy-on-write).
            before = self._check_turn(room, token, expected_version)
            engine = before.clone()
            action(engine)
            room.engine = engine
            room.picked, room.rerolled = (), ()
            if after is not None:
                after(room)
            effect = celebration(before, engine)
            if effect is not None:
                room.add_event(effect)
            finished = None
            if engine.is_game_over():  # this move ended the game
                room.chat = []  # the chat lasts as long as the game (owner)
                scores = [p.calculate_score() for p in engine.players]
                room.results = (room.results + [{"game": room.games_played, "scores": scores}])[-RESULTS_KEPT:]
                finished = {"room": room.code, "game": room.games_played, "club": room.club,
                            "names": list(room.names), "scores": scores, "at": time.time()}
            room.touch()
            self._count("moves")
            pending = self._snapshot(room)
        self._write(pending)
        if finished is not None and self.on_game_over is not None:
            try:
                self.on_game_over(finished)
            except Exception as e:  # noqa: BLE001 - a club table must never break the game
                log.warning("could not record game %s:%s: %s", finished["room"], finished["game"], e)

    def _count(self, what: str, n: int = 1) -> None:
        """Add to a count for the stats line. Call with self._lock held."""
        self._counts[what] = self._counts.get(what, 0) + n

    def _report_if_due(self) -> None:
        """Log the stats line if report_every has passed since the last one (call without the lock)."""
        if self.report_every is None or time.time() - self._counted_since < self.report_every:
            return
        with self._lock:
            now = time.time()
            if now - self._counted_since < self.report_every:
                return  # another thread has just written it
            counts, self._counts = self._counts, {}
            seconds, self._counted_since = now - self._counted_since, now
            rooms = list(self._rooms.values())
            playing = sum(1 for r in rooms if r.engine is not None and not r.engine.is_game_over())
            local = sum(1 for r in rooms if r.local)
        with self._stats_lock:
            (saves, save_seconds, slowest, failed), self._saves = self._saves, [0, 0.0, 0.0, 0]
        full_runs = _full_collections()
        gc_runs, self._gc_full_runs = full_runs - self._gc_full_runs, full_runs
        memory = _memory_mb()
        log.info(
            "stats for %.0f s: rooms in memory %d (%d being played, %d on one device); polls %d, "
            "page views %d, moves %d, new games %d; rooms loaded from disk %d, left memory %d; "
            "saves %d (%.1f ms on average, slowest %.1f ms, failed %d); full garbage collections %d; "
            "memory %s",
            seconds, len(rooms), playing, local, counts.get("polls", 0), counts.get("views", 0),
            counts.get("moves", 0), counts.get("created", 0), counts.get("loaded", 0),
            counts.get("left memory", 0), saves, 1000 * save_seconds / saves if saves else 0.0,
            1000 * slowest, failed, gc_runs, "%.0f MB" % memory if memory is not None else "unknown")

    def _get(self, code: str, key=_UNCHECKED) -> _Room:
        """
        The room with this code. Given a `key` (None and "" included), only if it is the room's
        key: a wrong or missing key is refused exactly as a game that does not exist, so trying
        codes and keys tells nothing about which games there are.
        """
        if self._retired:
            raise TryAgain("The app was just updated. Please try again.")
        room = self._room(code)
        if room is None or (key is not _UNCHECKED and not _key_matches(room, key)):
            raise NotFound()
        return room

    def _room(self, code: str) -> Optional[_Room]:
        """
        The room with this code: from memory, or loaded from the repository if it left memory.
        None if there is none. Marks it as just seen, so rooms people look at stay in memory.
        Call with self._lock held.
        """
        if self._retired:
            return None
        code = normalize_code(code)
        room = self._rooms.get(code)
        if room is None and self._repository is not None and is_valid_code(code):
            room = self._load_room(code)
        if room is not None:
            room.last_seen = time.time()
        return room

    @contextmanager
    def _unlocked(self):
        """
        Storage is never waited for with the store's lock held. A call to it can be a round
        trip to the database, longer when the database has to wake up, and every other game's
        moves and polls would wait for it. So a method that holds the lock gives it up around
        the call: the lock is held again afterwards, and the rooms may have changed meanwhile.
        (A move's own save needs none of this: it is made after the lock, by _write.)
        """
        self._lock.release()
        try:
            yield
        finally:
            self._lock.acquire()

    def _read_saved(self, code: str) -> Optional[dict]:
        """A saved room's data. A look at a game that is not in memory (a mistyped or guessed
        code too) is a read from storage: with the lock released (_unlocked)."""
        with self._unlocked():
            return self._repository.load(code)

    @staticmethod
    def _seat(room: _Room, name: str, device: Optional[str] = None) -> str:
        token = secrets.token_urlsafe(16)
        room.names.append(name)
        room.tokens.append(token)
        room.devices.append(_device_hash(device))
        return token

    def _new_code(self) -> str:
        """A code no room has, in memory or saved. Asks the repository with the lock released (_unlocked)."""
        while True:
            code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
            if code in self._rooms or code in self._closing:
                continue
            if self._repository is None:
                return code
            with self._unlocked():
                free = self._repository.claim(code)
            if free and code not in self._rooms:  # not taken by another new game meanwhile
                return code

    def _make_room_for_one_more(self) -> None:
        """Before a new room: let unused rooms go; without a repository, refuse past the cap."""
        self._sweep()
        if self._repository is None and len(self._rooms) >= MAX_ROOMS_IN_MEMORY:
            raise TryAgain("The server is busy right now. Please try again later.")

    def _sweep(self, force: bool = False) -> None:
        """
        At most once a minute: drop expired rooms (from the repository too); with a
        repository, let rooms nobody has looked at for a while leave memory (they stay
        saved), and keep at most MAX_ROOMS_IN_MEMORY. Once an hour, delete expired rooms
        that are not in memory from the repository. Call with the lock held: memory is
        tidied first, then storage, with the lock released while it answers (_unlocked).
        """
        now = time.time()
        if not force and now - self._last_sweep < SWEEP_EVERY_SECONDS:
            return
        self._last_sweep = now
        cutoff = now - ROOM_TTL_SECONDS
        expired = []
        for code, room in list(self._rooms.items()):
            if room.updated_at < cutoff:
                del self._rooms[code]
                expired.append(code)
                continue
            if self._repository is None:
                continue
            idle = now - room.last_seen
            finished = room.engine is not None and room.engine.is_game_over()
            if idle > IDLE_IN_MEMORY_SECONDS or (finished and idle > FINISHED_IN_MEMORY_SECONDS):
                del self._rooms[code]  # still saved; loaded again when someone opens it
                self._count("left memory")
        if self._repository is not None and len(self._rooms) > MAX_ROOMS_IN_MEMORY:
            # Not the rooms seen in the last minute: their latest write may still be under way.
            quiet = sorted((r.last_seen, c) for c, r in self._rooms.items() if now - r.last_seen > 60)
            for _, code in quiet[:len(self._rooms) - MAX_ROOMS_IN_MEMORY]:
                del self._rooms[code]
                self._count("left memory")
        for code in expired:
            self._unsave(code)
        if self._repository is not None and (force or now - self._last_disk_sweep > DISK_SWEEP_EVERY_SECONDS):
            self._last_disk_sweep = now
            # A room that comes into memory meanwhile is safe: storage deletes only what was
            # saved before the cutoff, and such a room is never loaded (_load_room).
            keep = set(self._rooms)
            with self._unlocked():
                self._repository.prune(cutoff, keep=keep)

    # ----- saving (through the repository) -----
    def _snapshot(self, room: _Room):
        """What to save for this room: taken under the lock, saved after it by _write."""
        if self._repository is None:
            return None
        return room.code, room.version, room.to_data()

    def _write(self, pending) -> None:
        """
        Save a room (call it without holding self._lock). The repository never lets an
        older version replace a newer one; a failed save is logged but never stops the game.
        """
        if pending is None:
            return
        code, version, data = pending
        started = time.perf_counter()
        try:
            saved = self._repository.save(code, version, data)
        except Exception as e:  # noqa: BLE001 - saving must never break a move
            with self._stats_lock:
                self._saves[3] += 1
            log.warning("could not save game %s: %s", code, e)
            return
        if saved:
            took = time.perf_counter() - started
            with self._stats_lock:
                self._saves[0] += 1
                self._saves[1] += took
                self._saves[2] = max(self._saves[2], took)

    def _unsave(self, code: str) -> None:
        """
        Delete a room for good: a late save of it is refused. Call with the lock held and the
        room out of memory already. Storage deletes it with the lock released (_unlocked);
        until it has, the code is in _closing, so nobody reads the room back (_load_room).
        """
        self._closed += 1  # data of it read a moment ago must not bring it back (_load_room)
        if self._repository is None:
            return
        self._closing.add(code)
        try:
            with self._unlocked():
                self._repository.delete(code)
        finally:
            self._closing.discard(code)

    def _clean_up_at_start(self) -> None:
        """Leftovers of writes a crash interrupted, and rooms that expired."""
        remove_leftovers = getattr(self._repository, "remove_leftovers", None)
        if remove_leftovers is not None:
            remove_leftovers()
        self._repository.prune(time.time() - ROOM_TTL_SECONDS)

    def _load_room(self, code: str) -> Optional[_Room]:
        """
        Load a saved room into memory. Data the store cannot use is quarantined. The data is
        read without the lock (_read_saved), so afterwards the room may be in memory already
        (another page loaded it: that one is the game), and if a room was closed meanwhile the
        data may be of that room, so it is read again. A room being deleted is not read at all.
        """
        while True:
            if code in self._closing:
                return None
            closed = self._closed
            data = self._read_saved(code)
            if self._retired:
                return None
            if code in self._rooms:
                return self._rooms[code]
            if closed == self._closed:
                break
        if data is None:
            return None
        try:
            room = _Room.from_data(data)
        except (ValueError, KeyError, TypeError, IndexError, AttributeError) as e:
            with self._unlocked():
                self._repository.quarantine(code, e)
            return None
        if room.code != code:
            return None
        if room.updated_at < time.time() - ROOM_TTL_SECONDS:
            self._unsave(code)
            return None
        self._rooms[code] = room
        self._count("loaded")
        if data.get("key") != room.key:
            # Saved before games had keys: keep the key it got now, or the next load would make
            # another and its players' links would stop working. A newer version, or the save is
            # refused. Once per such game. The room is in memory by now, so no other page loads
            # it meanwhile; a move made meanwhile is a newer version still, and carries the key.
            room.version += 1
            pending = self._snapshot(room)
            with self._unlocked():
                self._write(pending)
            return room if self._rooms.get(code) is room else None  # None if its last player left it meanwhile
        return room


def _full_collections() -> int:
    """How many full (generation 2) garbage collections Python has run in this process."""
    return gc.get_stats()[-1]["collections"]


def _memory_mb() -> Optional[float]:
    """This process's resident memory in MB (Linux), or its peak where only that is known."""
    try:
        with open("/proc/self/statm") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 2 ** 20
    except (OSError, ValueError, IndexError, AttributeError):
        pass
    try:
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    except (ImportError, OSError, ValueError):
        return None
    return peak / 2 ** 20 if sys.platform == "darwin" else peak / 1024  # bytes on macOS, KB on Linux


def _device_hash(device: Optional[str]) -> Optional[str]:
    """What a room keeps of a device's secret: its hash, so saved games hold nothing to play with."""
    if not isinstance(device, str) or not _DEVICE_PATTERN.match(device):
        return None
    return hashlib.sha256(device.encode("ascii")).hexdigest()


def _same_device(held: Optional[str], mine: Optional[str]) -> bool:
    return held is not None and mine is not None and hmac.compare_digest(held, mine)


def new_device() -> str:
    """A secret for a device to keep (a browser's cookie, an app's storage): it holds its seats."""
    return secrets.token_urlsafe(18)


def is_device(value: Any) -> bool:
    return isinstance(value, str) and bool(_DEVICE_PATTERN.match(value))


def _new_key() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(KEY_LENGTH))


def _key_matches(room: _Room, key: Optional[str]) -> bool:
    typed = "".join(ch for ch in (key or "").upper() if ch.isalnum())
    return hmac.compare_digest(typed.encode(), room.key.encode())


def _distinct(name: str, taken: List[str]) -> str:
    """`name`, or `name (2)`, `name (3)`... so every player at the table has a different name."""
    if name not in taken:
        return name
    n = 2
    while True:
        suffix = f" ({n})"
        candidate = name[:MAX_NAME_LENGTH - len(suffix)] + suffix
        if candidate not in taken:
            return candidate
        n += 1


def _new_engine(room: _Room, starting_throw: bool) -> GameEngine:
    engine = GameEngine(list(room.names), starting_throw=starting_throw)
    if not starting_throw:
        # Without the starting throw, alternate who goes first from one game to the next.
        engine.current = room.games_played % len(room.names)
    return engine


def _require_rolled(engine: GameEngine) -> None:
    if not engine.dice:
        raise RoomError("Roll the dice first.")


class RoomEngine:
    """
    Looks like a GameEngine to the UI components, but is backed by a shared room.

    Reads come from a snapshot taken for this page render. The five turn actions
    are forwarded to the RoomStore, which checks whose turn it is and applies
    them to the one shared game.

    `store` is the RoomStore, or a function returning the current one: the app
    passes a function, because a button's move runs when the next click arrives,
    and a code update in between replaces the store. `version` is the room
    version the snapshot was taken at; when given, a move is refused
    (OutdatedPage) if the room has changed since.
    """

    def __init__(self, store, code: str, token: str, engine: GameEngine, version: Optional[int] = None,
                 picked: tuple = (), rerolled: tuple = (), computers: tuple = (),
                 computer_level: Optional[str] = None) -> None:
        self._store = store
        self._code = code
        self._token = token
        self._engine = engine
        self._version = version
        self.picked = picked        # the dice the player whose turn it is has picked (online)
        self.rerolled = rerolled    # the dice the latest move rolled again
        self.computers = computers  # the seats the computer plays: nobody else moves for them
        self.computer_level = computer_level  # how well it plays (COMPUTER_LEVELS)

    def __getattr__(self, name: str):
        return getattr(self._engine, name)

    def _room_store(self) -> RoomStore:
        return self._store() if callable(self._store) else self._store

    def throw_for_start(self) -> None:
        self._room_store().throw_for_start(self._code, self._token, expected_version=self._version)

    def start_turn(self) -> None:
        self._room_store().roll(self._code, self._token, expected_version=self._version)

    def reroll(self, indices: List[int]) -> None:
        self._room_store().reroll(self._code, self._token, indices, expected_version=self._version)

    def pick(self, indices: List[int]) -> None:
        """Show the other players which dice this player has picked (not a move)."""
        self._room_store().pick(self._code, self._token, indices)

    def record_score(self, category: Category, slot_index: int) -> None:
        self._room_store().score(self._code, self._token, category, slot_index, expected_version=self._version)

    def record_cross(self, category: Category, slot_index: int) -> None:
        self._room_store().cross(self._code, self._token, category, slot_index, expected_version=self._version)
