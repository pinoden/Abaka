"""
A club's members (Backlog item 46): a tester found clubs hard to use without knowing who is
in them ("without a personal account it is hard"). A club keeps a list of names; a member
signs in on a device with their name and a PIN, and then nobody else plays under that name
in the club's online games.
"""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import abaka.rooms as rooms
import code_version
from abaka import api
from abaka.api import ApiError
from abaka.clubs import PIN_TRIES, PIN_TRIES_SECONDS, ClubError, ClubStore, PinTries
from abaka.repository import FileRepository
from abaka.rooms import RoomError, RoomStore

try:
    from streamlit.testing.v1 import AppTest
except ImportError:  # the base Python 3.8
    AppTest = None

APP = str(Path(__file__).resolve().parent.parent / "abaka_ui.py")
PHONE, LAPTOP, STRANGER = "anns-phone-000000001", "anns-laptop-00000001", "a-strangers-phone-01"


class TestMembers(unittest.TestCase):
    def setUp(self):
        self.clubs = ClubStore()
        self.club = self.clubs.create("Monday dice")

    def test_the_first_sign_in_sets_the_pin_and_another_device_needs_it(self):
        self.assertEqual(self.clubs.sign_in(self.club, " ann ", "1234", PHONE), "ann")
        self.assertEqual(self.clubs.me(self.club, PHONE), "ann")
        self.assertIsNone(self.clubs.me(self.club, LAPTOP))
        self.assertRaises(ClubError, self.clubs.sign_in, self.club, "Ann", "4321", LAPTOP)
        self.assertIsNone(self.clubs.me(self.club, LAPTOP))
        self.assertEqual(self.clubs.sign_in(self.club, "ANN", "1234", LAPTOP), "ann")  # capitals aside
        self.assertEqual((self.clubs.me(self.club, PHONE), self.clubs.me(self.club, LAPTOP)), ("ann", "ann"))
        self.assertEqual(self.clubs.roster(self.club), [{"name": "ann", "pin": True, "games": 0}])

    def test_a_pin_is_four_to_eight_digits(self):
        for pin in ("123", "123456789", "12a4", "", " 1234", 1234):
            self.assertRaises(ClubError, self.clubs.sign_in, self.club, "Ann", pin, PHONE)
        self.assertRaises(ClubError, self.clubs.sign_in, self.club, "Ann", "1234", None)  # no device
        self.assertRaises(ClubError, self.clubs.sign_in, self.club, "  ", "1234", PHONE)
        self.assertEqual(self.clubs.roster(self.club), [])

    def test_wrong_pins_stop_being_checked_for_a_while(self):
        self.clubs.sign_in(self.club, "Ann", "1234", PHONE)
        for _ in range(PIN_TRIES):
            self.assertRaises(ClubError, self.clubs.sign_in, self.club, "Ann", "0000", STRANGER)
        with self.assertRaises(PinTries):  # even the right one, until the time is up
            self.clubs.sign_in(self.club, "Ann", "1234", LAPTOP)
        later = time.time() + PIN_TRIES_SECONDS + 1
        with mock.patch("abaka.clubs.time.time", return_value=later):
            self.assertEqual(self.clubs.sign_in(self.club, "Ann", "1234", LAPTOP), "Ann")

    def test_a_device_is_one_member_and_can_sign_out(self):
        self.clubs.sign_in(self.club, "Ann", "1234", PHONE)
        self.clubs.sign_in(self.club, "Bob", "5678", PHONE)    # the phone changes hands
        self.assertEqual(self.clubs.me(self.club, PHONE), "Bob")
        self.clubs.sign_out(self.club, PHONE)
        self.assertIsNone(self.clubs.me(self.club, PHONE))
        self.assertEqual([m["pin"] for m in self.clubs.roster(self.club)], [True, True])  # the PINs stay
        other = self.clubs.create("Friday dice")
        self.assertIsNone(self.clubs.me(other, PHONE))          # a club at a time

    def test_names_are_added_and_a_typo_removed_by_a_member(self):
        self.assertEqual(self.clubs.add_member(self.club, "Zed"), "Zed")
        self.assertRaises(ClubError, self.clubs.add_member, self.club, "zed")
        self.assertRaises(ClubError, self.clubs.add_member, self.club, "")
        self.assertRaises(ClubError, self.clubs.remove_member, self.club, "Zed", STRANGER)  # not a member
        self.clubs.sign_in(self.club, "Ann", "1234", PHONE)
        self.clubs.remove_member(self.club, "zed", PHONE)
        self.assertEqual([m["name"] for m in self.clubs.roster(self.club)], ["Ann"])
        self.assertRaises(ClubError, self.clubs.remove_member, self.club, "Nobody", PHONE)
        self.clubs.record({"club": self.club, "room": "ABCDE", "game": 1, "names": ["Ann", "Bob"],
                           "scores": [300, 200], "at": time.time()})
        self.assertRaises(ClubError, self.clubs.remove_member, self.club, "Bob", PHONE)  # has played

    def test_a_forgotten_pin_is_cleared_by_another_member(self):
        self.clubs.sign_in(self.club, "Ann", "1234", PHONE)
        self.clubs.sign_in(self.club, "Bob", "5678", LAPTOP)
        self.assertRaises(ClubError, self.clubs.reset_pin, self.club, "Ann", STRANGER)
        self.clubs.reset_pin(self.club, "Ann", LAPTOP)
        self.assertIsNone(self.clubs.me(self.club, PHONE))          # signed out everywhere
        self.assertEqual(self.clubs.sign_in(self.club, "Ann", "9999", STRANGER), "Ann")  # a new PIN

    def test_the_pin_and_devices_are_saved_as_hashes(self):
        with tempfile.TemporaryDirectory() as folder:
            clubs = ClubStore(repository=FileRepository(folder))
            club = clubs.create("Monday dice")
            clubs.sign_in(club, "Ann", "1234", PHONE)
            clubs._repository.wait()
            saved = next(Path(folder).glob("*.json")).read_text()
            self.assertNotIn("1234", saved.replace(club, ""))
            self.assertNotIn(PHONE, saved)
            again = ClubStore(repository=FileRepository(folder))    # after a restart
            self.assertEqual(again.me(club, PHONE), "Ann")
            self.assertRaises(ClubError, again.sign_in, club, "Ann", "4321", LAPTOP)

    def test_a_club_saved_before_members(self):
        with tempfile.TemporaryDirectory() as folder:
            clubs = ClubStore(repository=FileRepository(folder))
            club = clubs.create("Monday dice")
            clubs.record({"club": club, "room": "ABCDE", "game": 1, "names": ["Ann", "Bob"],
                          "scores": [300, 200], "at": time.time()})
            clubs._repository.wait()
            path = next(Path(folder).glob("*.json"))
            data = json.loads(path.read_text())
            for member in data["members"].values():
                del member["pin"], member["devices"]
            data["version"] += 1
            path.write_text(json.dumps(data))
            old = ClubStore(repository=FileRepository(folder))
            self.assertEqual(old.roster(club), [{"name": "Ann", "pin": False, "games": 1},
                                                {"name": "Bob", "pin": False, "games": 1}])
            old.check_player(club, "Ann", STRANGER)                 # nobody has a PIN yet
            self.assertEqual(old.sign_in(club, "Ann", "1234", PHONE), "Ann")
            self.assertEqual(old.get(club)["members"]["ann"]["games"], 1)  # the table stays


class TestClubGames(unittest.TestCase):
    """A member with a PIN plays the club's online games only from a device signed in as them."""

    def setUp(self):
        self.clubs = ClubStore()
        self.store = RoomStore(starting_throw=False, on_game_over=self.clubs.record,
                               club_check=self.clubs.check_player)
        self.club = self.clubs.create("Monday dice")
        self.clubs.sign_in(self.club, "Ann", "1234", PHONE)

    def test_creating_a_game(self):
        with self.assertRaises(RoomError) as refused:
            self.store.create(" ANN ", players=2, club=self.club, device=STRANGER)
        self.assertIn("Sign in on the club's page", str(refused.exception))
        self.assertRaises(RoomError, self.store.create, "Ann", players=2, club=self.club)  # no device
        self.store.create("Ann", players=2, club=self.club, device=PHONE)
        self.store.create("Ann", players=2, device=STRANGER)              # not a club game
        self.store.create("Cy", players=2, club=self.club, device=STRANGER)  # nobody's PIN

    def test_joining_a_game(self):
        code, _ = self.store.create("Bob", players=3, club=self.club, device=LAPTOP)
        key = self.store.view(code).key
        self.assertRaises(RoomError, self.store.join, code, "ann", key, STRANGER)
        self.assertEqual(self.store.view(code).names, ["Bob"])
        self.store.join(code, "Ann", key, PHONE)
        self.assertEqual(self.store.view(code).names, ["Bob", "Ann"])

    def test_a_free_seat_of_a_game_moved_online(self):
        code, token = self.store.create_local(["Ann", "Bob"], club=self.club)  # one device: no check
        self.store.throw_for_start(code, token) if self.store.view(code).engine.choosing_first_player else None
        self.store.move_online(code, token, 1, LAPTOP)                     # this device is Bob
        key = self.store.view(code).key
        self.assertRaises(RoomError, self.store.reclaim, code, 0, key, STRANGER)
        self.store.reclaim(code, 0, key, PHONE)

    def test_the_check_never_runs_under_the_stores_lock(self):
        held = []

        def check(club, name, device):
            held.append(self.store._lock.locked())
            self.clubs.check_player(club, name, device)
        self.store.club_check = check
        code, _ = self.store.create("Ann", players=2, club=self.club, device=PHONE)
        self.store.join(code, "Bob", self.store.view(code).key, LAPTOP)
        self.assertEqual(held, [False, False])


class TestApi(unittest.TestCase):
    def setUp(self):
        self.clubs = ClubStore()
        self.store = RoomStore(starting_throw=False, on_game_over=self.clubs.record,
                               club_check=self.clubs.check_player)
        self.club = self.clubs.create("Monday dice")

    def ask(self, **request):
        return api.handle(request, self.store, self.clubs)

    def test_members_through_the_api(self):
        club = self.ask(op="club_add_member", club=self.club, name="Zed")["club"]
        self.assertEqual((club["roster"], club["me"], club["members"]),
                         ([{"name": "Zed", "pin": False, "games": 0}], None, []))  # the table: who played
        club = self.ask(op="club_sign_in", club=self.club, name="Ann", pin="1234", device=PHONE)["club"]
        self.assertEqual(club["me"], "Ann")
        self.assertEqual(self.ask(op="club", club=self.club, device=PHONE)["club"]["me"], "Ann")
        self.assertIsNone(self.ask(op="club", club=self.club)["club"]["me"])
        with self.assertRaises(ApiError) as wrong:
            self.ask(op="club_sign_in", club=self.club, name="Ann", pin="0000", device=LAPTOP, lang="ru")
        self.assertEqual((wrong.exception.code, wrong.exception.message), ("refused", "Неверный PIN-код."))
        for _ in range(PIN_TRIES - 1):
            self.assertRaises(ApiError, self.ask, op="club_sign_in", club=self.club, name="Ann", pin="0000",
                              device=LAPTOP)
        with self.assertRaises(ApiError) as tries:
            self.ask(op="club_sign_in", club=self.club, name="Ann", pin="1234", device=LAPTOP)
        self.assertEqual(tries.exception.code, "too_fast")
        self.ask(op="club_remove_member", club=self.club, name="Zed", device=PHONE)
        self.ask(op="club_reset_pin", club=self.club, name="Ann", device=PHONE)
        club = self.ask(op="club_sign_out", club=self.club, device=PHONE)["club"]
        self.assertEqual((club["roster"], club["me"]), ([{"name": "Ann", "pin": False, "games": 0}], None))
        with self.assertRaises(ApiError) as missing:
            self.ask(op="club_sign_in", club="NOCLUB", name="Ann", pin="1234", device=PHONE)
        self.assertEqual(missing.exception.code, "not_found")
        with self.assertRaises(ApiError) as no_device:
            self.ask(op="club_sign_out", club=self.club)
        self.assertEqual(no_device.exception.code, "bad_request")

    def test_a_members_name_in_an_online_club_game(self):
        self.ask(op="club_sign_in", club=self.club, name="Ann", pin="1234", device=PHONE)
        with self.assertRaises(ApiError) as refused:
            self.ask(op="create", name="Ann", club=self.club, device=STRANGER, lang="ru")
        self.assertEqual(refused.exception.code, "refused")
        self.assertIn("PIN", refused.exception.message)
        made = self.ask(op="create", name="Ann", club=self.club, device=PHONE)
        self.assertEqual(made["state"]["club"], self.club)


@unittest.skipIf(AppTest is None, "Streamlit is not installed")
class TestPage(unittest.TestCase):
    def setUp(self):
        stores = self.stores = []

        class FreshRoomStore(rooms.RoomStore):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                stores.append(self)

        self.addCleanup(setattr, rooms, "RoomStore", rooms.RoomStore)
        rooms.RoomStore = FreshRoomStore
        env = mock.patch.dict(os.environ, {"ABAKA_SAVE_DIR": ""})
        env.start()
        self.addCleanup(env.stop)
        code_version.mark_current()
        # AppTest 1.48 reads every button group's value as a list (see test_shown_dice.py).
        from streamlit.testing.v1 import element_tree
        if not hasattr(element_tree.ButtonGroup, "_is_single_select"):
            group_value = element_tree.ButtonGroup.value.fget

            def one_or_more(group):
                value = group_value(group)
                return [] if value is None else value if isinstance(value, list) else [value]

            patcher = mock.patch.object(element_tree.ButtonGroup, "value", property(one_or_more))
            patcher.start()
            self.addCleanup(patcher.stop)
        self.page()
        self.store = self.stores[-1]
        self.clubs = self.store.on_game_over.__self__

    def page(self, club=None, **state):
        at = AppTest.from_file(APP, default_timeout=30)
        if club is not None:
            at.query_params["club"] = club
        for name, value in state.items():
            at.session_state[name] = value
        return self.go(at)

    def go(self, at):
        at = at.run()
        self.assertFalse(at.exception, [e.value for e in at.exception])
        return at

    @staticmethod
    def html(at):
        return "\n".join(n.proto.body for n in at.get("html"))

    def test_signing_in_on_the_clubs_page(self):
        club = self.clubs.create("Monday dice")
        self.clubs.add_member(club, "Ann <b>")
        page = self.page(club=club, device=PHONE)
        self.assertIn("Members", self.html(page))
        self.assertIn("Ann &lt;b&gt;", self.html(page))                   # a name stays text
        self.assertIn("not signed in yet", self.html(page))
        page.selectbox(key="club_me-pick").set_value("Ann <b>")
        page.text_input(key="club_pin").input("1234")
        page = self.go(next(b for b in page.button if b.label == "Sign in").click())
        self.assertEqual(self.clubs.me(club, PHONE), "Ann <b>")
        self.assertTrue(any("in this club" in m.value for m in page.markdown), [m.value for m in page.markdown])
        # A club game online: the member plays under their own name.
        where = next(g for g in page.button_group if g.key == "club_where")
        page = self.go(where.set_value(["online"] if isinstance(where.value, list) else "online"))
        self.assertIn("You play as Ann &lt;b&gt;.", self.html(page))
        page = self.go(next(b for b in page.button if b.label == "Create game").click())
        self.assertEqual(self.store.view(page.session_state["room_code"]).names, ["Ann <b>"])

    def test_a_wrong_pin_is_said_and_nobody_is_signed_in(self):
        club = self.clubs.create("Monday dice")
        self.clubs.sign_in(club, "Ann", "1234", LAPTOP)
        page = self.page(club=club, device=PHONE, lang="ru")
        page.selectbox(key="club_me-pick").set_value("Ann")
        page.text_input(key="club_pin").input("0000")
        page = self.go(next(b for b in page.button if b.label == "Войти").click())
        self.assertIn("Неверный PIN-код.", [e.value for e in page.error])
        self.assertIsNone(self.clubs.me(club, PHONE))

    def test_no_sign_in_before_the_browser_has_said_which_it_is(self):
        """A secret offered in a session's first moment may not be the browser's own: none is bound to a member."""
        club = self.clubs.create("Monday dice")
        page = self.page(club=club)
        if page.session_state["device"] if "device" in page.session_state else None:
            self.skipTest("Streamlit 1.48 knows the browser at once (a cookie)")
        self.assertTrue(any(c.value == "One moment…" for c in page.caption))
        self.assertNotIn("club_pin", {w.key for w in page.text_input})

    def test_the_table_lists_only_who_played(self):
        club = self.clubs.create("Monday dice")
        self.clubs.add_member(club, "Zed")
        self.clubs.record({"club": club, "room": "ABCDE", "game": 1, "names": ["Ann", "Bob"],
                           "scores": [300, 200], "at": time.time()})
        html = self.html(self.page(club=club, device=PHONE))
        table = html[html.index("ab-club-table"):]
        table = table[:table.index("</table>")]
        self.assertIn("Ann", table)
        self.assertNotIn("Zed", table)


if __name__ == "__main__":
    unittest.main()
