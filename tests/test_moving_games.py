"""A game moves between one device and online play, and back (owner, Backlog item 43)."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import abaka.rooms as rooms
import code_version
from abaka import api
from abaka.api import ApiError
from abaka.models import Category
from abaka.repository import FileRepository
from abaka.moves import cross_options, score_options
from abaka.rooms import NotSeated, NotYours, RoomError, RoomStore

try:
    from streamlit.testing.v1 import AppTest
except ImportError:  # the base Python 3.8
    AppTest = None

APP = str(Path(__file__).resolve().parent.parent / "abaka_ui.py")
ANN, BOB, CY, NEW = "anns-phone-000000001", "bobs-phone-000000001", "cys-laptop-000000001", "a-new-phone-00000001"


def finish_game(store, code, token):
    """Play a same-device game to its end with the moves the page offers (as in test_clubs.py)."""
    for _ in range(2000):
        engine = store.view(code).engine
        if engine.is_game_over():
            return
        if engine.choosing_first_player:
            store.throw_for_start(code, token)
        elif not engine.dice:
            store.roll(code, token)
        else:
            move = (score_options(engine) or cross_options(engine))[0]
            (store.cross if move.cross else store.score)(code, token, move.category, move.slot)
    raise AssertionError("the game did not finish")

class TestMovingGames(unittest.TestCase):
    def setUp(self):
        self.store = RoomStore(starting_throw=False)
        self.code, self.local = self.store.create_local(["Ann", "Bob", "Cy"])
        self.key = self.store.view(self.code).key
        self.store.roll(self.code, self.local)
        self.store.score(self.code, self.local, Category.SUM, 0)   # Ann's move, on one device

    def test_a_game_on_one_device_goes_on_online_where_it_was(self):
        before = self.store.view(self.code)
        ann = self.store.move_online(self.code, self.local, 0, ANN)
        view = self.store.view(self.code)
        self.assertFalse(view.local)
        self.assertIs(view.engine, before.engine)                   # the same game, not a new one
        self.assertEqual(view.engine.current, 1)                    # Bob's turn, as it was
        self.assertEqual(view.version, before.version + 1)
        self.assertEqual(self.store.seat_of(self.code, ann), 0)
        self.assertIsNone(self.store.seat_of(self.code, self.local))   # the old token stops working
        self.assertEqual(view.free, (1, 2))
        self.assertEqual(self.store.device_seat(self.code, self.key, ANN), 0)
        with self.assertRaises(RoomError):
            self.store.roll(self.code, ann)                          # not Ann's turn any more: Bob's
        bob = self.store.reclaim(self.code, 1, self.key, BOB)        # Bob opens the link and taps his name
        self.store.roll(self.code, bob)
        self.assertEqual(self.store.view(self.code).free, (2,))

    def test_a_free_seat_goes_to_the_first_device_with_the_link(self):
        self.store.move_online(self.code, self.local, None, None)   # nobody plays on the shared screen
        self.assertEqual(self.store.view(self.code).free, (0, 1, 2))
        with self.assertRaises(RoomError):
            self.store.reclaim(self.code, 1, "WRONGKEY", BOB)
        with self.assertRaises(NotYours):
            self.store.reclaim(self.code, 1, self.key, None)        # a seat needs a device to hold it
        self.store.reclaim(self.code, 1, self.key, BOB)
        with self.assertRaises(NotYours):
            self.store.reclaim(self.code, 1, self.key, NEW)         # taken: now it is Bob's, as any seat
        self.assertEqual(self.store.device_seat(self.code, self.key, BOB), 1)

    def test_a_free_seat_let_in_after_asking_is_free_no_more(self):
        # An app from before moving asks for a seat rather than taking it: the table lets it in.
        ann = self.store.move_online(self.code, self.local, 0, ANN)
        ticket = self.store.ask(self.code, 1, self.key, BOB)
        self.store.answer(self.code, ann, 1, True)
        status, bob = self.store.asked(self.code, 1, self.key, ticket, BOB)
        self.assertEqual((status, self.store.seat_of(self.code, bob)), ("in", 1))
        self.assertEqual(self.store.view(self.code).free, (2,))
        with self.assertRaises(NotYours):
            self.store.reclaim(self.code, 1, self.key, NEW)          # Bob's now, not anyone's with the link

    def test_what_cannot_move_online(self):
        with self.assertRaises(NotSeated):
            self.store.move_online(self.code, "someone-else", 0, ANN)
        with self.assertRaises(RoomError):
            self.store.move_online(self.code, self.local, 5, ANN)
        with self.assertRaises(RoomError):
            self.store.move_online(self.code, self.local, 0, None)     # a seat to hold needs a device
        code, token = self.store.create_local(["Ann", "Computer"], computers=[1])
        with self.assertRaises(RoomError):
            self.store.move_online(code, token, 0, ANN)                # the computer plays on one device
        self.assertTrue(self.store.view(code).local)
        ann = self.store.move_online(self.code, self.local, 0, ANN)
        with self.assertRaises(NotSeated):
            self.store.move_online(self.code, ann, 0, ANN)             # online already

    def test_an_online_game_goes_on_on_one_device(self):
        ann = self.store.move_online(self.code, self.local, 0, ANN)
        bob = self.store.reclaim(self.code, 1, self.key, BOB)
        self.store.say(self.code, ann, "see you tomorrow")
        engine = self.store.view(self.code).engine
        token = self.store.move_to_device(self.code, bob)            # any seated player, for the whole table
        view = self.store.view(self.code)
        self.assertTrue(view.local)
        self.assertIs(view.engine, engine)
        self.assertEqual((view.free, view.chat), ((), ()))
        self.assertIsNone(self.store.seat_of(self.code, ann))
        self.assertIsNone(self.store.seat_of(self.code, bob))
        self.store.roll(self.code, token)                            # it plays Bob's turn, and everyone's
        self.assertEqual(self.store.resume_local(self.code, self.key), token)
        with self.assertRaises(NotSeated):
            self.store.move_to_device(self.code, token)              # on one device already

    def test_only_a_game_being_played_moves(self):
        code, ann = self.store.create("Ann", device=ANN)
        with self.assertRaises(RoomError):
            self.store.move_to_device(code, ann)                     # the waiting room
        store = RoomStore(starting_throw=False)
        code, token = store.create_local(["Ann", "Bob"])
        finish_game(store, code, token)
        with self.assertRaises(RoomError):
            store.move_online(code, token, 0, ANN)                   # over: "Play again" starts the next

    def test_free_seats_are_saved(self):
        with tempfile.TemporaryDirectory() as folder:
            store = RoomStore(starting_throw=False, repository=FileRepository(folder))
            code, token = store.create_local(["Ann", "Bob"])
            key = store.view(code).key
            store.move_online(code, token, 1, BOB)
            store.retire()
            again = RoomStore(starting_throw=False, repository=FileRepository(folder))
            self.assertEqual(again.view(code).free, (0,))
            self.assertFalse(again.view(code).local)
            self.assertEqual(again.device_seat(code, key, BOB), 1)
            again.reclaim(code, 0, key, ANN)
            self.assertEqual(again.view(code).free, ())

    def test_the_api(self):
        def call(**request):
            return api.handle(request, self.store)

        state = call(op="state", code=self.code, token=self.local)["state"]
        self.assertIn("move_online", state["can"])
        self.assertEqual(state["free"], [])
        moved = call(op="move_online", code=self.code, token=self.local, seat=2, device=CY)
        self.assertEqual(moved["state"]["you"], 2)
        self.assertEqual(moved["state"]["free"], [0, 1])
        self.assertIn("move_to_device", moved["state"]["can"])
        outsider = call(op="state", code=self.code, key=self.key)["state"]
        self.assertEqual(outsider["free"], [0, 1])
        self.assertIn("rejoin", outsider["can"])
        bob = call(op="rejoin", code=self.code, key=self.key, seat=1, device=BOB)   # an app takes a free seat
        self.assertEqual(bob["state"]["you"], 1)
        with self.assertRaises(ApiError) as refused:
            call(op="move_online", code=self.code, token=bob["token"], seat=1, device=BOB)
        self.assertEqual(refused.exception.code, "not_seated")
        here = call(op="move_to_device", code=self.code, token=bob["token"])
        self.assertTrue(here["state"]["local"])
        self.assertIn("roll", here["state"]["can"])
        nobody = api.handle({"op": "create_local", "names": ["A", "B"]}, self.store)
        none = call(op="move_online", code=nobody["code"], token=nobody["token"], seat=None)
        self.assertIsNone(none["token"])
        self.assertEqual(none["state"]["free"], [0, 1])


@unittest.skipIf(AppTest is None, "Streamlit is not installed")
class TestMovingPages(unittest.TestCase):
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
        # AppTest 1.48 reads every button group's value as a list (as in test_seats.py).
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

    def page(self, room=None, **state):
        at = AppTest.from_file(APP, default_timeout=30)
        if room is not None:
            at.query_params["room"] = room
        for name, value in state.items():
            at.session_state[name] = value
        return self.go(at)

    def go(self, at):
        at = at.run()
        self.assertFalse(at.exception, [e.value for e in at.exception])
        return at

    @staticmethod
    def keys(at):
        return {b.key for b in at.button if b.key}

    def test_a_game_on_one_device_moves_online_and_back(self):
        code, token = self.store.create_local(["Ann", "Bob"])
        key = self.store.view(code).key
        link = rooms.full_code(code, key)
        anns = self.page(room=link, room_code=code, seat_token=token, device=ANN)
        self.go(anns.button(key="menu-move").click())
        self.assertTrue({"move-seat-0", "move-seat-1", "move-seat-none"} <= self.keys(anns))
        self.go(anns.button(key="move-seat-0").click())             # Ann plays on this phone
        self.assertFalse(self.store.view(code).local)
        self.assertEqual(self.store.seat_of(code, anns.session_state["seat_token"]), 0)
        self.assertTrue(any("Waiting for players to take their seats" in h.proto.body for h in anns.get("html")))

        bobs = self.page(room=link, device=BOB)                     # Bob opens the link the next day
        self.assertIn("take-1", self.keys(bobs))
        self.assertNotIn("take-0", self.keys(bobs))
        self.go(bobs.button(key="take-1").click())
        self.assertEqual(self.store.seat_of(code, bobs.session_state["seat_token"]), 1)

        self.go(bobs.button(key="menu-move").click())              # and back to one device: Bob's
        self.go(bobs.button(key="move-here").click())
        self.assertTrue(self.store.view(code).local)
        self.assertEqual(self.store.seat_of(code, bobs.session_state["seat_token"]), 0)  # every seat
        self.go(anns)                                               # Ann's page is told, and goes home
        self.assertIsNone(anns.session_state["room_code"])
        self.assertTrue(any("moved to one device" in w.value for w in anns.warning))

    def test_nobody_on_this_device_leaves_every_seat_free(self):
        code, token = self.store.create_local(["Ann", "Bob"])
        link = rooms.full_code(code, self.store.view(code).key)
        page = self.page(room=link, room_code=code, seat_token=token, device=NEW)
        self.go(page.button(key="menu-move").click())
        self.go(page.button(key="move-seat-none").click())
        self.assertIsNone(page.session_state["room_code"])
        self.assertTrue({"take-0", "take-1"} <= self.keys(page))     # the invite: which player are you?

    def test_no_move_online_with_the_computer(self):
        code, token = self.store.create_local(["Ann", "Computer"], computers=[1])
        page = self.page(room=rooms.full_code(code, self.store.view(code).key), room_code=code,
                         seat_token=token, device=ANN)
        self.assertNotIn("menu-move", self.keys(page))


if __name__ == "__main__":
    unittest.main()
