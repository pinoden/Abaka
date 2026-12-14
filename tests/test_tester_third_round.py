"""
A tester's third round (2026-12-14, Backlog item 45), the clubs and the saved games: "reloaded
the page, our club is gone" (he made one club three or four times), "who are the club's
members", starting a club game "is no longer split into online and one device", "made a game and
left it, it seems it was not saved", "how to invite a club's member into a game", "unfinished
saved games need deleting", "saved games sorted by club and plain".
"""

import os
import time
import unittest
from pathlib import Path
from unittest import mock

import abaka.rooms as rooms
import code_version
from abaka import api
from abaka.api import ApiError
from abaka.clubs import ClubStore
from abaka.repository import FileRepository
from abaka.rooms import CLUB_TABLE_SECONDS, NotFound, NotSeated, RoomError, RoomStore, full_code

try:
    from streamlit.testing.v1 import AppTest
except ImportError:  # the base Python 3.8
    AppTest = None

APP = str(Path(__file__).resolve().parent.parent / "abaka_ui.py")
DEVICE = "a-testers-phone-0001"


class TestDeleting(unittest.TestCase):
    def test_a_game_on_one_device_is_deleted_for_good(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            store = RoomStore(starting_throw=False, repository=FileRepository(folder))
            code, token = store.create_local(["Ann", "Bob"])
            other, _ = store.create_local(["Cy", "Dee"])
            store.roll(code, token)
            self.assertTrue((Path(folder) / f"{code}.json").exists())
            store.discard(code, token)
            self.assertFalse(store.exists(code))
            self.assertFalse((Path(folder) / f"{code}.json").exists())
            self.assertRaises(NotFound, store.view, code)
            self.assertTrue(store.exists(other))
            # A new store, as after a restart: it does not come back.
            self.assertFalse(RoomStore(starting_throw=False, repository=FileRepository(folder)).exists(code))

    def test_only_with_its_token_and_never_an_online_game(self):
        store = RoomStore(starting_throw=False)
        code, token = store.create_local(["Ann", "Bob"])
        self.assertRaises(NotSeated, store.discard, code, "not-the-token")
        self.assertRaises(NotSeated, store.discard, code, "")
        self.assertTrue(store.exists(code))
        online, ann = store.create("Ann", players=2)
        store.join(online, "Bob", store.view(online).key)
        with self.assertRaises(RoomError) as refused:
            store.discard(online, ann)
        self.assertEqual(str(refused.exception), "Only a game on one device can be deleted.")
        self.assertTrue(store.exists(online))
        self.assertRaises(NotFound, store.discard, "ZZZZZ", token)

    def test_through_the_api(self):
        store = RoomStore(starting_throw=False)
        made = api.handle({"op": "create_local", "names": ["Ann", "Bob"]}, store)
        self.assertEqual(api.handle({"op": "discard", "code": made["code"], "token": made["token"]}, store),
                         {"gone": True})
        with self.assertRaises(ApiError) as gone:
            api.handle({"op": "state", "code": made["code"], "token": made["token"]}, store)
        self.assertEqual(gone.exception.code, "not_found")
        online = api.handle({"op": "create", "name": "Ann"}, store)
        with self.assertRaises(ApiError) as refused:
            api.handle({"op": "discard", "code": online["code"], "token": online["token"], "lang": "ru"}, store)
        self.assertEqual((refused.exception.code, refused.exception.message),
                         ("refused", "Удалить можно только игру на одном устройстве."))


class TestClubTables(unittest.TestCase):
    """A club's online games that wait for players, for its page: where a club's player joins."""

    def test_the_waiting_games_of_the_club_and_no_others(self):
        store = RoomStore(starting_throw=False)
        waiting, _ = store.create("Ann", players=3, club="CLUB22")
        store.join(waiting, "Bob", store.view(waiting).key)
        store.create("Cy", players=2, club="CLUB33")       # another club's
        store.create("Dee", players=2)                     # no club's
        store.create_local(["Eve", "Flo"], club="CLUB22")  # on one device: nobody joins it
        full, _ = store.create("Gus", players=2, club="CLUB22")
        store.join(full, "Hal", store.view(full).key)      # everyone is here: it has started
        self.assertEqual(store.club_tables("CLUB22"), [
            {"code": waiting, "key": store.view(waiting).key, "names": ["Ann", "Bob"], "capacity": 3}])
        self.assertEqual(store.club_tables(None), [])
        self.assertEqual(store.club_tables("NOCLUB"), [])

    def test_only_while_its_waiting_room_is_open(self):
        store = RoomStore(starting_throw=False)
        code, _ = store.create("Ann", players=2, club="CLUB22")
        self.assertEqual(len(store.club_tables("CLUB22")), 1)
        with mock.patch("abaka.rooms.time.time", return_value=time.time() + CLUB_TABLE_SECONDS + 1):
            self.assertEqual(store.club_tables("CLUB22"), [])   # looking for tables is no look at the game
        store.seen(code)                                        # the host's page checks it
        self.assertEqual(len(store.club_tables("CLUB22")), 1)

    def test_the_api_lists_them_with_their_full_code(self):
        store, clubs = RoomStore(starting_throw=False), ClubStore()
        club = api.handle({"op": "create_club", "name": "Monday dice"}, store, clubs)["club"]
        self.assertEqual(club["tables"], [])
        made = api.handle({"op": "create", "name": "Ann", "players": 3, "club": club["code"]}, store, clubs)
        tables = api.handle({"op": "club", "club": club["code"]}, store, clubs)["club"]["tables"]
        self.assertEqual(tables, [{"code": full_code(made["code"], made["state"]["key"]), "names": ["Ann"],
                                   "capacity": 3}])
        joined = api.handle({"op": "join", "code": tables[0]["code"], "name": "Bob"}, store, clubs)
        self.assertEqual(joined["state"]["names"], ["Ann", "Bob"])


@unittest.skipIf(AppTest is None, "Streamlit is not installed")
class TestPages(unittest.TestCase):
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

    def page(self, room=None, club=None, **state):
        at = AppTest.from_file(APP, default_timeout=30)
        if room is not None:
            at.query_params["room"] = room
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

    @staticmethod
    def keys(at):
        return {b.key for b in at.button if b.key}

    def kept(self, *codes):
        return [full_code(code, self.store.view(code).key) for code in codes]

    # ----- the browser keeps its clubs -----

    def test_a_club_is_still_on_the_home_page_after_a_reload(self):
        club = self.clubs.create("Нюкины по понедельникам")
        home = self.page(device=DEVICE, browser_clubs=[club, "NOSUCH", "../etc", 42])  # what the browser kept
        self.assertIn(f"club-{club}", self.keys(home))
        self.assertEqual(home.session_state["my_clubs"], [club])   # a club that is gone is forgotten
        self.go(home.button(key=f"club-{club}").click())
        self.assertIn("Нюкины по понедельникам", self.html(home))

    def test_an_opened_club_is_written_to_the_browser_in_the_same_run(self):
        """A club's page may never run again (nothing on it is clicked), so the run that opens
        the club must be the one that writes it."""
        club, older = self.clubs.create("Monday dice"), self.clubs.create("Friday dice")
        written = []
        with mock.patch("ui_components.device.remember_clubs", written.append):
            self.page(club=club, device=DEVICE, browser_clubs=[older])
        self.assertEqual(written, [[club, older]])
        with mock.patch("ui_components.device.remember_clubs", written.append):
            self.page(club="NOSUCH", device=DEVICE)
        self.assertEqual(written[-1], [])

    def test_the_same_name_again_opens_the_club_this_browser_has(self):
        """The tester made "Нюкины по понедельникам" three or four times."""
        home = self.page(device=DEVICE)
        home.text_input(key="club_name").input("Monday dice")
        self.go(next(b for b in home.button if b.label == "Create club").click())
        first = home.query_params["club"]
        first = first[0] if isinstance(first, list) else first
        home = self.page(device=DEVICE, my_clubs=[first])  # back on the home page
        home.text_input(key="club_name").input("  monday DICE ")
        self.go(next(b for b in home.button if b.label == "Create club").click())
        again = home.query_params["club"]
        self.assertEqual(again[0] if isinstance(again, list) else again, first)
        self.assertIn("You already have a club with this name. Here it is.", [i.value for i in home.info])
        self.assertEqual(len(self.clubs._clubs), 1)

    # ----- the club's page -----

    def test_one_device_or_online_is_a_choice_in_plain_sight(self):
        club = self.clubs.create("Monday dice")
        page = self.page(club=club, device=DEVICE)
        where = next(g for g in page.button_group if g.key == "club_where")
        self.assertEqual([o if isinstance(o, str) else o.content for o in where.options], ["Same device", "Online"])
        self.assertTrue(any(w.key == "club_p1" for w in page.text_input))
        self.assertFalse(any(w.key == "club_host" for w in page.text_input))
        self.assertEqual(len(page.tabs), 0)
        self.go(where.set_value(["online"] if isinstance(where.value, list) else "online"))
        self.assertTrue(any(w.key == "club_host" for w in page.text_input))
        self.assertFalse(any(w.key == "club_p1" for w in page.text_input))
        self.assertTrue(any("link to send to the other players" in c.value for c in page.caption))
        self.assertTrue(any("There is no sign-up" in c.value for c in page.caption))
        page.text_input(key="club_host").input("Ann")
        self.go(next(b for b in page.button if b.label == "Create game").click())
        view = self.store.view(page.session_state["room_code"])
        self.assertEqual((view.names, view.club, view.local), (["Ann"], club, False))

    def test_a_club_game_waiting_for_players_is_joined_from_the_clubs_page(self):
        """How to invite a club's member into a game: they open the club, and the game is there."""
        club = self.clubs.create("Monday dice")
        code, _ = self.store.create("Ann <b>", players=3, club=club)
        other = self.clubs.create("Friday dice")
        elsewhere, _ = self.store.create("Cy", players=2, club=other)
        page = self.page(club=club, device=DEVICE)
        self.assertIn(f"join-{code}", self.keys(page))
        self.assertNotIn(f"join-{elsewhere}", self.keys(page))
        label = page.button(key=f"join-{code}").label
        self.assertIn("1 of 3", label)
        self.assertNotIn("<b>", label.replace("\\<b\\>", ""))       # a name stays text
        self.go(page.button(key=f"join-{code}").click())
        room = page.query_params["room"]
        self.assertEqual(room[0] if isinstance(room, list) else room, self.kept(code)[0])
        self.assertTrue(any(b.label == "Join game" for b in page.button), [b.label for b in page.button])

    def test_a_club_game_left_half_way_is_on_the_clubs_page(self):
        """"Made a game and left it, it seems it was not saved": it was, but nothing there said so."""
        club = self.clubs.create("Monday dice")
        code, _ = self.store.create_local(["Ann", "Bob"], club=club)
        plain, _ = self.store.create_local(["Cy", "Dee"])
        page = self.page(club=club, device=DEVICE, browser_games=self.kept(plain, code))
        self.assertIn("Unfinished club games", self.html(page))
        self.assertIn(f"continue-{code}", self.keys(page))
        self.assertNotIn(f"continue-{plain}", self.keys(page))      # not this club's
        self.go(page.button(key=f"continue-{code}").click())
        self.assertEqual(page.session_state["room_code"], code)

    # ----- the saved games -----

    def test_saved_games_are_listed_by_club_the_others_first(self):
        monday, friday = self.clubs.create("Monday <i>dice</i>"), self.clubs.create("Friday dice")
        a, _ = self.store.create_local(["Ann", "Bob"], club=monday)
        b, _ = self.store.create_local(["Cy", "Dee"])
        c, _ = self.store.create_local(["Eve", "Flo"], club=friday)
        d, _ = self.store.create_local(["Gus", "Hal"], club=monday)
        home = self.page(device=DEVICE, browser_games=self.kept(a, b, c, d))
        html = self.html(home)
        groups = [g for g in ("Without a club", "Club: Monday &lt;i&gt;dice&lt;/i&gt;", "Club: Friday dice")
                  if g in html]
        self.assertEqual(len(groups), 3, html)
        self.assertLess(html.index("Without a club"), html.index("Club: Monday"))
        self.assertLess(html.index("Club: Monday"), html.index("Club: Friday"))
        self.assertNotIn("<i>dice</i>", html)
        shown = [k.key for k in home.button if k.key and k.key.startswith("continue-")]
        self.assertEqual(shown, [f"continue-{x}" for x in (b, a, d, c)])
        self.assertIn("games played in this browser", html)
        # Only games without a club: no headings.
        self.assertNotIn("Without a club", self.html(self.page(device=DEVICE, browser_games=self.kept(b))))

    def test_deleting_an_unfinished_game_asks_first(self):
        code, token = self.store.create_local(["Ann", "Bob *x*"])
        other, _ = self.store.create_local(["Cy", "Dee"])
        home = self.page(device=DEVICE, browser_games=self.kept(code, other))
        self.go(home.button(key=f"forget-{code}").click())
        self.assertTrue(self.store.exists(code))                     # nothing yet
        self.assertEqual([w.value for w in home.warning],
                         [f"Delete game {code} (Ann, Bob \\*x\\*)? It cannot be brought back."])
        self.assertNotIn(f"continue-{other}", self.keys(home))       # only the question
        self.go(home.button(key="delete-no").click())
        self.assertTrue(self.store.exists(code))
        self.assertIn(f"continue-{code}", self.keys(home))
        self.go(home.button(key=f"forget-{code}").click())
        self.go(home.button(key="delete-yes").click())
        self.assertFalse(self.store.exists(code))
        self.assertTrue(self.store.exists(other))
        self.assertEqual(home.session_state["my_games"], [other])    # what is written back to the browser
        self.assertEqual(self.keys(home) & {f"continue-{code}", f"continue-{other}"}, {f"continue-{other}"})

    def test_an_online_game_only_leaves_this_browsers_list(self):
        code, ann = self.store.create("Ann", players=2, device=DEVICE)
        key = self.store.view(code).key
        self.store.join(code, "Bob", key, "bobs-phone-000000001")
        home = self.page(device=DEVICE, browser_games=self.kept(code))
        self.go(home.button(key=f"forget-{code}").click())
        self.assertEqual([w.value for w in home.warning],
                         [f"Remove game {code} (Ann, Bob) from this list? The game stays for its players, and its "
                          "link opens it again."])
        self.assertEqual(home.button(key="delete-yes").label, "Remove")
        self.go(home.button(key="delete-yes").click())
        self.assertNotIn(f"continue-{code}", self.keys(home))
        self.assertEqual(home.session_state["my_games"], [])
        self.assertEqual(self.store.seat_of(code, ann), 0)           # the game and its seats are untouched
        back = self.page(room=full_code(code, key), device=DEVICE)
        self.assertEqual(back.session_state["room_code"], code)      # its link opens it again


if __name__ == "__main__":
    unittest.main()
