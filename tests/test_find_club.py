"""
A club found by its name (a tester, 2026-12-15: "I can't find my club without saved games.
Where do I get the club's code?"). A browser keeps its clubs, so another browser or a new
phone knows none. A member who signed in with a PIN finds the club by its name, their name
and their PIN; nobody else finds it, so the clubs are not a list for anyone to read.
"""

import tempfile
import unittest

from abaka import api
from abaka.api import ApiError
from abaka.clubs import PIN_TRIES, ClubError, ClubStore, PinTries
from abaka.repository import FileRepository, MirroredRepository
from abaka.rooms import RoomStore

PHONE, LAPTOP, STRANGER = "anns-phone-000000001", "anns-laptop-00000001", "a-strangers-phone-01"
MISS = "No club found with that name, member and PIN."


class TestFindClub(unittest.TestCase):
    def setUp(self):
        self.clubs = ClubStore()
        self.club = self.clubs.create("Нюкины по понедельникам")
        self.clubs.sign_in(self.club, "Ann", "2468", PHONE)

    def test_a_member_finds_the_club_and_is_signed_in(self):
        code = self.clubs.find("  нюкины  ПО понедельникам ", "ANN", "2468", LAPTOP)
        self.assertEqual(code, self.club)
        self.assertEqual(self.clubs.me(code, LAPTOP), "Ann")
        self.assertEqual(self.clubs.me(code, PHONE), "Ann", "the first device stays signed in")

    def test_every_miss_has_the_same_answer(self):
        self.clubs.add_member(self.club, "Bob")  # a member without a PIN
        for name, member, pin in [("Other club", "Ann", "2468"), ("Нюкины по понедельникам", "Zed", "2468"),
                                  ("Нюкины по понедельникам", "Bob", "2468"),
                                  ("Нюкины по понедельникам", "Ann", "1111")]:
            with self.subTest(name=name, member=member, pin=pin):
                with self.assertRaises(ClubError) as e:
                    self.clubs.find(name, member, pin, STRANGER)
                self.assertEqual(str(e.exception), MISS)
        self.assertIsNone(self.clubs.me(self.club, STRANGER))
        self.assertIsNone(self.clubs.get(self.club)["members"]["bob"]["pin"], "a miss sets no PIN")

    def test_wrong_pins_count_as_on_the_club_page(self):
        for _ in range(PIN_TRIES):
            with self.assertRaises(ClubError):
                self.clubs.find("Нюкины по понедельникам", "Ann", "0000", STRANGER)
        with self.assertRaises(PinTries):
            self.clubs.find("Нюкины по понедельникам", "Ann", "2468", STRANGER)
        with self.assertRaises(PinTries):
            self.clubs.sign_in(self.club, "Ann", "2468", STRANGER)

    def test_two_clubs_of_one_name(self):
        other = self.clubs.create("нюкины по понедельникам")
        self.clubs.sign_in(other, "Ann", "1357", STRANGER)
        self.assertEqual(self.clubs.find("Нюкины по понедельникам", "Ann", "1357", LAPTOP), other)
        self.assertEqual(self.clubs.find("Нюкины по понедельникам", "Ann", "2468", LAPTOP), self.club)

    def test_the_form_is_checked(self):
        for name, member, pin, device in [("", "Ann", "2468", LAPTOP), ("Нюкины по понедельникам", " ", "2468", LAPTOP),
                                          ("Нюкины по понедельникам", "Ann", "12", LAPTOP),
                                          ("Нюкины по понедельникам", "Ann", "2468", None)]:
            with self.subTest(name=name, member=member, pin=pin, device=device):
                with self.assertRaises(ClubError):
                    self.clubs.find(name, member, pin, device)


class TestFindSavedClub(unittest.TestCase):
    """A club no longer in memory (a restart, another server) is found in storage."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = tmp.name

    def test_from_files(self):
        first = ClubStore(FileRepository(self.folder))
        code = first.create("Friday dice")
        first.sign_in(code, "Ann", "2468", PHONE)
        first.create("Other club")
        later = ClubStore(FileRepository(self.folder))
        self.assertEqual(FileRepository(self.folder).named(" FRIDAY  dice"), [code])
        self.assertEqual(later.find("friday dice", "ann", "2468", LAPTOP), code)
        self.assertEqual(ClubStore(FileRepository(self.folder)).me(code, LAPTOP), "Ann", "saved")

    def test_mirrored_storage_names_each_club_once(self):
        class Primary(FileRepository):
            pass
        with tempfile.TemporaryDirectory() as other:
            primary, mirror = Primary(other), FileRepository(self.folder)
            clubs = ClubStore(MirroredRepository(primary, mirror))
            code = clubs.create("Friday dice")
            self.assertEqual(MirroredRepository(primary, mirror).named("friday dice"), [code])

    def test_a_repository_without_the_lookup_finds_clubs_in_memory(self):
        class Plain:
            def __init__(self):
                self.data = {}

            def claim(self, code):
                return code not in self.data

            def load(self, code):
                return self.data.get(code)

            def save(self, code, version, data):
                self.data[code] = data
                return True

            def prune(self, cutoff, keep=()):
                return 0

        clubs = ClubStore(Plain())
        code = clubs.create("Friday dice")
        clubs.sign_in(code, "Ann", "2468", PHONE)
        self.assertEqual(clubs.find("Friday dice", "Ann", "2468", LAPTOP), code)


class TestApi(unittest.TestCase):
    def setUp(self):
        self.clubs = ClubStore()
        self.store = RoomStore()
        self.code = self.clubs.create("Friday dice")
        self.clubs.sign_in(self.code, "Ann", "2468", PHONE)

    def call(self, **request):
        return api.handle(dict(request, lang=request.get("lang", "en")), self.store, self.clubs)

    def test_found(self):
        club = self.call(op="club_find", name="friday dice", member="ann", pin="2468", device=LAPTOP)["club"]
        self.assertEqual(club["code"], self.code)
        self.assertEqual(club["me"], "Ann")

    def test_missed_in_russian(self):
        with self.assertRaises(ApiError) as e:
            self.call(op="club_find", name="friday dice", member="ann", pin="1111", device=LAPTOP, lang="ru")
        self.assertEqual(e.exception.code, "refused")
        self.assertIn("не найден", e.exception.message)

    def test_too_many_wrong_pins(self):
        for _ in range(PIN_TRIES):
            with self.assertRaises(ApiError):
                self.call(op="club_find", name="friday dice", member="ann", pin="0000", device=STRANGER)
        with self.assertRaises(ApiError) as e:
            self.call(op="club_find", name="friday dice", member="ann", pin="2468", device=STRANGER)
        self.assertEqual(e.exception.code, "too_fast")


if __name__ == "__main__":
    unittest.main()
