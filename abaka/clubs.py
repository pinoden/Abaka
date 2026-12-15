"""
Clubs: a leaderboard for a group of friends. No Streamlit imports.

A club has a code (6 characters, shared like a game code) and a table of its
players. A game started from a club's page carries the club's code; when it ends,
RoomStore reports the result (RoomStore(on_game_over=...)) and ClubStore.record
adds it to the club:

- the players are matched by name, ignoring capital letters and spaces, so "Ann"
  and " ann " are one player;
- each player's rating moves by the Elo rule, extended to 3-5 players by treating
  the game as head-to-head results between every pair of players (the higher
  score beats the lower one; equal scores draw). A player's change is the sum
  over their pairs, scaled by 1/(players - 1), so a game is worth the same
  however many play it. Everyone starts at START_RATING;
- the club keeps each player's games, wins, total and best score, and the most
  recent games.

Members (Backlog item 46): a club also keeps a list of its members, so everyone can see
who is in it. Anyone with the club's code adds a name; a member signs in on a device
with their name and a PIN (4 to 8 digits, set by the first sign-in), and from then on
the club knows that device as that member. A name with a PIN plays in the club's online
games only from a device signed in as it (check_player). No accounts, no e-mail: a
PIN for one club. The PIN and the devices are kept as salted hashes.

A club is saved through a repository (abaka/repository.py: files, Postgres or
both), like rooms but in its own folder or table. A result is recorded once: its
id ("ROOM:game") is remembered.
"""

import hashlib
import hmac
import logging
import re
import secrets
import threading
import time
from typing import Dict, List, Optional

from .rooms import CODE_ALPHABET, MAX_NAME_LENGTH, _device_hash, clean_name, member_key, normalize_code

log = logging.getLogger("abaka")

CLUB_CODE_LENGTH = 6            # room codes have 5, so the two never look alike
MAX_CLUB_NAME_LENGTH = 30
START_RATING = 1000.0
K_FACTOR = 32.0                 # the most a rating can move in one two-player game
GAMES_KEPT = 200                # recent games a club shows and remembers
CLUB_TTL_SECONDS = 365 * 24 * 60 * 60   # clubs nobody played in for a year are deleted
CLUBS_IN_MEMORY = 500
MAX_MEMBERS = 60                # names in a club's list
DEVICES_KEPT = 5                # devices a member can be signed in on at once
PIN_PATTERN = re.compile(r"[0-9]{4,8}")
PIN_TRIES = 5                   # wrong PINs for one member...
PIN_TRIES_SECONDS = 15 * 60     # ...in this long, and that member's PIN is not checked until they pass
_PIN_ROUNDS = 20000             # PBKDF2 rounds: about 10 ms a check


class ClubError(ValueError):
    """A request about clubs that cannot be met; the text is shown to the player."""


class PinTries(ClubError):
    """Too many wrong PINs for one member just now (the API's too_fast)."""


def rating_changes(ratings: List[float], scores: List[int], k: float = K_FACTOR) -> List[float]:
    """
    How each player's rating moves after one game (Elo, every pair of players a
    head-to-head match). The changes add up to zero.
    """
    n = len(ratings)
    changes = [0.0] * n
    if n < 2:
        return changes
    weight = k / (n - 1)
    for i in range(n):
        for j in range(i + 1, n):
            actual = 1.0 if scores[i] > scores[j] else 0.5 if scores[i] == scores[j] else 0.0
            expected = 1.0 / (1.0 + 10 ** ((ratings[j] - ratings[i]) / 400.0))
            changes[i] += weight * (actual - expected)
            changes[j] -= weight * (actual - expected)
    return changes


def is_club_code(code: str) -> bool:
    return len(code) == CLUB_CODE_LENGTH and all(c in CODE_ALPHABET for c in code)


class ClubStore:
    """Every club, kept in memory once opened and saved after every change. Thread-safe."""

    def __init__(self, repository=None) -> None:
        self._lock = threading.Lock()
        self._clubs: Dict[str, dict] = {}
        self._repository = repository
        self._tries: Dict[tuple, List[float]] = {}  # (club, member) -> times of wrong PINs, in memory only
        if repository is not None:
            repository.prune(time.time() - CLUB_TTL_SECONDS)

    # ----- the club page -----
    def create(self, name: str) -> str:
        name = clean_name(name, "", MAX_CLUB_NAME_LENGTH)  # cleaned like a player's name, but longer
        if not name:
            raise ClubError("Give the club a name.")
        now = time.time()
        with self._lock:
            code = self._new_code()
            club = {"code": code, "name": name, "version": 1, "created_at": now, "updated_at": now,
                    "members": {}, "games": []}
            self._keep(code, club)
            self._save(club)
        return code

    def get(self, code: str) -> Optional[dict]:
        """The club as it is now (a copy: changing it changes nothing), or None."""
        code = normalize_code(code)
        with self._lock:
            club = self._club(code)
            return _copy(club) if club is not None else None

    def exists(self, code: str) -> bool:
        return self.name(code) is not None

    def name(self, code: str) -> Optional[str]:
        """The club's name, or None if there is no such club (without copying the club)."""
        with self._lock:
            club = self._club(normalize_code(code))
            return club["name"] if club is not None else None

    def member_names(self, code: str) -> List[str]:
        """The names of the club's players (as last typed), the most recently played first."""
        with self._lock:
            club = self._club(normalize_code(code))
            if club is None:
                return []
            members = sorted(club["members"].values(), key=lambda m: (-m["last_played"], m["name"].casefold()))
            return [m["name"] for m in members]

    # ----- members -----
    def roster(self, code: str) -> List[dict]:
        """The club's members, by name: whether each has a PIN (signed in somewhere) and their games."""
        with self._lock:
            club = self._club(normalize_code(code))
            if club is None:
                return []
            members = sorted(club["members"].values(), key=lambda m: m["name"].casefold())
            return [{"name": m["name"], "pin": bool(m.get("pin")), "games": m["games"]} for m in members]

    def add_member(self, code: str, name: str) -> str:
        """Put a name in the club's list (anyone with the club's code may). Returns the name as kept."""
        name = clean_name(name, "")
        if not name:
            raise ClubError("Type the member's name.")
        with self._lock:
            club = self._open(code)
            if member_key(name) in club["members"]:
                raise ClubError("This name is already in the club.")
            if len(club["members"]) >= MAX_MEMBERS:
                raise ClubError("The club's list is full.")
            club["members"][member_key(name)] = _new_member(name)
            self._changed(club)
        return name

    def sign_in(self, code: str, name: str, pin: str, device: Optional[str]) -> str:
        """
        This device is `name` in the club from now on. A member without a PIN gets this one
        (a name not in the list joins it); a member with one must give it. Returns the name.
        """
        name = clean_name(name, "")
        device_hash = _device_hash(device)
        if not name:
            raise ClubError("Type the member's name.")
        if device_hash is None:
            raise ClubError("This browser did not say which it is yet. Try again in a moment.")
        if not isinstance(pin, str) or not PIN_PATTERN.fullmatch(pin):
            raise ClubError("A PIN is 4 to 8 digits.")
        key = member_key(name)
        now = time.time()
        with self._lock:
            club = self._open(code)
            member = club["members"].get(key)
            if member is None:
                if len(club["members"]) >= MAX_MEMBERS:
                    raise ClubError("The club's list is full.")
                member = club["members"][key] = _new_member(name)
            if member.get("pin"):
                if not self._pin_right(club, key, member, pin, now):
                    raise ClubError("Wrong PIN.")
            else:
                member["pin"] = _hash_pin(pin)
            self._sign_device(club, member, device_hash)
            return member["name"]

    def find(self, name: str, member: str, pin: str, device: Optional[str]) -> str:
        """
        A club this device has lost (another browser, a new phone): found by the club's name and
        a member's name and PIN, and this device signed in as that member. Returns its code.

        Only a member with a PIN finds a club, so the clubs are not a list for anyone to read.
        Every miss has the same answer, whether the club, the member or the PIN was wrong.
        Wrong PINs count as on the club's page (5 in 15 minutes per member).
        """
        name, member = clean_name(name, "", MAX_CLUB_NAME_LENGTH), clean_name(member, "")
        device_hash = _device_hash(device)
        if not name or not member:
            raise ClubError("Type the club's name and your name in it.")
        if device_hash is None:
            raise ClubError("This browser did not say which it is yet. Try again in a moment.")
        if not isinstance(pin, str) or not PIN_PATTERN.fullmatch(pin):
            raise ClubError("A PIN is 4 to 8 digits.")
        with self._lock:
            codes = [code for code, club in self._clubs.items() if member_key(club["name"]) == member_key(name)]
        if self._repository is not None and hasattr(self._repository, "named"):
            codes += [code for code in self._repository.named(name) if code not in codes]  # without the lock
        key, now, locked = member_key(member), time.time(), False
        with self._lock:
            for code in codes:
                club = self._club(code)
                if club is None or member_key(club["name"]) != member_key(name):
                    continue
                found = club["members"].get(key)
                if found is None or not found.get("pin"):
                    continue
                try:
                    if self._pin_right(club, key, found, pin, now):
                        self._sign_device(club, found, device_hash)
                        return club["code"]
                except PinTries:
                    locked = True
        if locked:
            raise PinTries("Too many wrong PINs. Try again in 15 minutes.")
        raise ClubError("No club found with that name, member and PIN.")

    def me(self, code: str, device: Optional[str]) -> Optional[str]:
        """The member this device is signed in as in the club, or None."""
        device_hash = _device_hash(device)
        if device_hash is None:
            return None
        with self._lock:
            club = self._club(normalize_code(code))
            member = _member_on(club, device_hash) if club is not None else None
            return member["name"] if member is not None else None

    def sign_out(self, code: str, device: Optional[str]) -> None:
        """This device is nobody in the club any more (the PIN stays)."""
        device_hash = _device_hash(device)
        with self._lock:
            club = self._club(normalize_code(code))
            member = _member_on(club, device_hash) if club is not None and device_hash else None
            if member is not None:
                member["devices"] = [d for d in member["devices"] if d != device_hash]
                self._changed(club)

    def reset_pin(self, code: str, name: str, device: Optional[str]) -> None:
        """
        A member who forgot their PIN: any member signed in on this device clears it, and
        signs that member out everywhere. The member then signs in with a new PIN.
        """
        with self._lock:
            club, target = self._by_member(code, name, device)
            target["pin"], target["devices"] = None, []
            self._tries.pop((club["code"], member_key(target["name"])), None)
            self._changed(club)

    def remove_member(self, code: str, name: str, device: Optional[str]) -> None:
        """Take a name off the list (a typo): only one without games, by a member signed in on this device."""
        with self._lock:
            club, target = self._by_member(code, name, device)
            if target["games"]:
                raise ClubError("A member who has played stays in the club's table.")
            del club["members"][member_key(target["name"])]
            self._changed(club)

    def check_player(self, code: Optional[str], name: str, device: Optional[str]) -> None:
        """
        May `name` play in the club's online game from this device? A member with a PIN plays
        only from a device signed in as them. Raises ClubError otherwise.
        """
        if not code:
            return
        device_hash = _device_hash(device)
        with self._lock:
            club = self._club(normalize_code(code))
            member = club["members"].get(member_key(clean_name(name, ""))) if club is not None else None
            if member is None or not member.get("pin"):
                return
            if device_hash is None or device_hash not in member.get("devices", []):
                raise ClubError("This name belongs to a club member with a PIN. Sign in on the club's page "
                                "first, or play under another name.")

    # ----- results -----
    def record(self, result: dict) -> bool:
        """
        Add a finished game (RoomStore's on_game_over result) to its club's table. False if
        the game is not a club game, the club is gone, or the result was recorded before.
        """
        code = result.get("club")
        if not code:
            return False
        game_id = f"{result['room']}:{result['game']}"
        names, scores = list(result["names"]), [int(s) for s in result["scores"]]
        with self._lock:
            club = self._club(code)
            if club is None or any(g["id"] == game_id for g in club["games"]):
                return False
            members = club["members"]
            keys = [member_key(n) for n in names]
            for key, name in zip(keys, names):
                members.setdefault(key, _new_member(name))
            changes = rating_changes([members[k]["rating"] for k in keys], scores)
            best = max(scores)
            winners = [i for i, s in enumerate(scores) if s == best]
            at = float(result.get("at") or time.time())
            for i, key in enumerate(keys):
                m = members[key]
                m["name"] = names[i]  # the latest spelling
                m["rating"] += changes[i]
                m["change"] = changes[i]
                m["games"] += 1
                m["wins"] += 1 if winners == [i] else 0
                m["points"] += scores[i]
                m["best"] = scores[i] if m["games"] == 1 else max(m["best"], scores[i])  # scores can be negative
                m["last_played"] = at
            club["games"] = ([{"id": game_id, "at": at,
                               "players": [{"name": names[i], "score": scores[i], "change": changes[i]}
                                           for i in range(len(names))]}]
                             + club["games"])[:GAMES_KEPT]
            club["version"] += 1
            club["updated_at"] = at
            self._save(club)
        return True

    def game(self, code: str, room: str, game: int) -> Optional[dict]:
        """
        One recorded game of a club, for the results screen: its players with their score,
        rating change and rating now, and the club's name. None if it is not recorded (yet).
        Copies only that game (copying a whole club with its 200 games took 0.3 ms).
        """
        game_id = f"{room}:{game}"
        with self._lock:
            club = self._club(normalize_code(code or ""))
            found = next((g for g in club["games"] if g["id"] == game_id), None) if club is not None else None
            if found is None:
                return None
            members = club["members"]
            players = [dict(p, rating=members[member_key(p["name"])]["rating"]) for p in found["players"]]
            return {**found, "players": players, "club": club["name"]}

    # ----- internals (call with self._lock held) -----
    def _pin_right(self, club: dict, key: str, member: dict, pin: str, now: float) -> bool:
        """Whether `pin` is the member's, counting a wrong one. PinTries after too many."""
        tries = [at for at in self._tries.get((club["code"], key), []) if at > now - PIN_TRIES_SECONDS]
        if len(tries) >= PIN_TRIES:
            raise PinTries("Too many wrong PINs. Try again in 15 minutes.")
        if not _pin_matches(member["pin"], pin):
            self._tries[(club["code"], key)] = tries + [now]
            return False
        self._tries.pop((club["code"], key), None)
        return True

    def _sign_device(self, club: dict, member: dict, device_hash: str) -> None:
        """This device is `member` in the club from now on: one member per device in a club."""
        for other in club["members"].values():
            if device_hash in other.get("devices", []):
                other["devices"] = [d for d in other["devices"] if d != device_hash]
        member["devices"] = ([device_hash] + member.get("devices", []))[:DEVICES_KEPT]
        self._changed(club)

    def _open(self, code: str) -> dict:
        club = self._club(normalize_code(code))
        if club is None:
            raise ClubError("No club with that code. Check it and try again.")
        return club

    def _by_member(self, code: str, name: str, device: Optional[str]):
        """(club, the member named) for a change only a signed-in member may make."""
        club = self._open(code)
        device_hash = _device_hash(device)
        if device_hash is None or _member_on(club, device_hash) is None:
            raise ClubError("Sign in as a member of the club first.")
        target = club["members"].get(member_key(clean_name(name, "")))
        if target is None:
            raise ClubError("There is no such member in the club.")
        return club, target

    def _changed(self, club: dict) -> None:
        club["version"] += 1
        club["updated_at"] = time.time()
        self._save(club)

    def _club(self, code: str) -> Optional[dict]:
        if not is_club_code(code):
            return None
        club = self._clubs.get(code)
        if club is None and self._repository is not None:
            data = self._repository.load(code)
            if data is not None:
                if not _valid(data, code):
                    self._repository.quarantine(code, "not a club")
                    return None
                club = self._keep(code, data)
        return club

    def _keep(self, code: str, club: dict) -> dict:
        """Hold a club in memory. With a repository, at most CLUBS_IN_MEMORY: the others are read again when opened."""
        if self._repository is not None and len(self._clubs) >= CLUBS_IN_MEMORY:
            self._clubs.pop(next(iter(self._clubs)))  # the one opened longest ago
        self._clubs[code] = club
        return club

    def _new_code(self) -> str:
        while True:
            code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CLUB_CODE_LENGTH))
            if code not in self._clubs and (self._repository is None or self._repository.claim(code)):
                return code

    def _save(self, club: dict) -> None:
        if self._repository is None:
            return
        try:
            # A copy: the repository may write it later (in the background), while the club changes.
            self._repository.save(club["code"], club["version"], _copy(club))
        except Exception as e:  # noqa: BLE001 - the club stays in memory; the next save retries
            log.warning("could not save club %s: %s", club["code"], e)


def _new_member(name: str) -> dict:
    return {"name": name, "rating": START_RATING, "games": 0, "wins": 0, "points": 0, "best": 0,
            "change": 0.0, "last_played": 0.0, "pin": None, "devices": []}


def _member_on(club: Optional[dict], device_hash: Optional[str]) -> Optional[dict]:
    if club is None or device_hash is None:
        return None
    return next((m for m in club["members"].values() if device_hash in m.get("devices", [])), None)


def _hash_pin(pin: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode("ascii"), bytes.fromhex(salt), _PIN_ROUNDS).hex()
    return f"{salt}${digest}"


def _pin_matches(stored: str, pin: str) -> bool:
    try:
        salt, digest = stored.split("$")
        mine = hashlib.pbkdf2_hmac("sha256", pin.encode("ascii"), bytes.fromhex(salt), _PIN_ROUNDS).hex()
    except (ValueError, AttributeError):
        return False
    return hmac.compare_digest(mine, digest)


def _valid(data: dict, code: str) -> bool:
    try:
        return (data["code"] == code and isinstance(data["name"], str) and isinstance(data["members"], dict)
                and isinstance(data["games"], list) and int(data["version"]) >= 1)
    except (KeyError, TypeError, ValueError):
        return False


def _copy(club: dict) -> dict:
    return {**club, "members": {k: dict(m, devices=list(m.get("devices") or [])) for k, m in club["members"].items()},
            "games": [{**g, "players": [dict(p) for p in g["players"]]} for g in club["games"]]}


__all__ = ["ClubStore", "ClubError", "PinTries", "member_key", "rating_changes", "is_club_code",
           "CLUB_CODE_LENGTH", "MAX_CLUB_NAME_LENGTH", "MAX_NAME_LENGTH", "START_RATING"]
