"""The owner's rules of 2026-12-22: below zero in School no bonus counts; the bonus for bonus."""
import importlib.util
import unittest

from abaka.constants import COMBO_CATS
from abaka.effects import _bonus_effect, effect_words
from abaka.engine import GameEngine
from abaka.i18n import set_language
from abaka.models import Category, Die
from abaka.moves import score_options
from abaka.standings import row_differences as differences


def game_with_bonuses():
    game = GameEngine(["Ann", "Bob"])
    p = game.players[0]
    p.table[Category.PAIR] = [10, 12, 8, 12]
    p.column_bonus = [30, None, None]
    return game, p


class TestNegativeSchool(unittest.TestCase):
    def test_bonuses_do_not_count_below_zero_and_return_at_zero(self):
        _, p = game_with_bonuses()
        self.assertEqual(p.calculate_score(), 10 + 12 + 8 + 12 + 30)
        p.school_balance = -2
        self.assertEqual(p.calculate_score(), 10 + 12 + 8 - 200)
        p.school_balance = 0
        self.assertEqual(p.calculate_score(), 72)

    def test_row_differences_leave_them_out(self):
        game, p = game_with_bonuses()
        p.school_balance = -1
        diffs = differences(game, 0)
        self.assertEqual((diffs["rows"]["PAIR"], diffs["columns"], diffs["total"]), (30, 0, -70))

    def test_the_move_that_takes_the_balance_below_zero_says_so(self):
        set_language("en")
        game, p = game_with_bonuses()
        for category in Category:
            if not category.name.startswith("SCHOOL"):
                p.table[category][:3] = [1, 1, 1]
        game.dice = [Die(1), Die(2), Die(3), Die(4), Die(5, is_joker=True)]
        game.rolls_left = 0
        move = next(m for m in score_options(game) if m.category == Category.SCHOOL_6)
        self.assertIn("lose all bonuses", move.action_text)
        self.assertEqual(move.points, -18 - 1800 - (p.table[Category.PAIR][3] + 30
                         + sum(p.table[c][3] or 0 for c in Category if c != Category.PAIR)))

    def test_bonus_for_bonus_from_the_three_columns(self):
        _, p = game_with_bonuses()
        p.column_bonus = [30, 25, None]
        self.assertIsNone(p.super_bonus)
        before = p.calculate_score()
        p.column_bonus[2] = 40
        self.assertEqual((p.super_bonus, p.calculate_score()), (40, before + 80))
        p.school_balance = -1
        self.assertEqual(p.calculate_score(), 30 - 100)

    def test_bonus_for_bonus_from_the_nine_rows_without_school(self):
        _, p = game_with_bonuses()
        p.column_bonus = ["X", None, None]
        for n, category in enumerate(COMBO_CATS):
            self.assertIsNone(p.super_bonus)
            p.table[category][3] = 10 + n
        self.assertEqual(p.super_bonus, 18)
        p.table[COMBO_CATS[0]][3] = "X"
        self.assertEqual(p.super_bonus, "X")

    def test_the_move_that_earns_it_counts_it_celebrates_it_and_shows_it(self):
        set_language("en")
        game, p = game_with_bonuses()
        p.column_bonus = [30, 25, None]
        for category in Category:
            p.table[category][:3] = [1, 1, 1]
        p.table[Category.SUM][2] = None
        game.players[1].table[Category.SUM][:3] = [None, None, None]
        game.dice = [Die(6), Die(6), Die(6), Die(6), Die(5, is_joker=True)]
        game.rolls_left = 0
        move = next(m for m in score_options(game) if m.category == Category.SUM)
        # The sum, the Sum row's bonus and column III's (both that sum), and the largest column bonus again.
        value = move.value
        largest = max(30, value)
        self.assertEqual((move.points, move.bonus), (3 * value + largest, 2 * value + largest))
        after = game.clone()
        after.record_score(Category.SUM, 2)
        event = _bonus_effect(game, after, 0)
        self.assertEqual(event["super"], largest)
        self.assertIn(f"bonus for bonus +{largest}", effect_words(event, ["Ann", "Bob"], None)[1])
        if importlib.util.find_spec("streamlit"):  # the board is drawn by the web page's code
            from ui_components.scoreboard import build_scoreboard_html
            self.assertIn(f">{largest}</td>", build_scoreboard_html(after))


if __name__ == "__main__":
    unittest.main()
