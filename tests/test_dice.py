"""The dice: the operating system's random source, and fair (owner, Backlog item 40)."""

import os
import random
import unittest
from collections import Counter
from unittest import mock

from abaka import models
from abaka.engine import GameEngine
from abaka.models import roll_dice, seed_dice

# Chi-square with 5 degrees of freedom: a fair die exceeds 25.7 about once in 10,000 checks.
FAIR_LIMIT = 25.7


def chi_square(counts, total):
    expected = total / 6
    return sum((counts.get(face, 0) - expected) ** 2 / expected for face in range(1, 7))


class TestDice(unittest.TestCase):
    def setUp(self):
        seed_dice()
        self.addCleanup(seed_dice)

    def test_the_dice_come_from_the_operating_system(self):
        self.assertIsInstance(models._dice, random.SystemRandom)
        with mock.patch("random._urandom", wraps=os.urandom) as urandom:
            roll_dice()
            g = GameEngine(["A", "B"])
            g.start_turn()
            urandom.reset_mock()
            g.reroll([0, 1, 2, 3, 4])
        self.assertTrue(urandom.called)  # a reroll too

    def test_a_seed_is_for_tests_and_tools_only(self):
        seed_dice(7)
        first = [d.value for d in roll_dice()]
        seed_dice(7)
        self.assertEqual([d.value for d in roll_dice()], first)
        seed_dice()
        self.assertIsInstance(models._dice, random.SystemRandom)

    def test_every_face_and_every_die_is_fair(self):
        throws = 12000
        joker, white, by_place = Counter(), Counter(), [Counter() for _ in range(5)]
        for _ in range(throws):
            for place, die in enumerate(roll_dice()):
                (joker if die.is_joker else white)[die.value] += 1
                by_place[place][die.value] += 1
        self.assertLess(chi_square(joker, throws), FAIR_LIMIT, joker)
        self.assertLess(chi_square(white, 4 * throws), FAIR_LIMIT, white)
        for counts in by_place:
            self.assertLess(chi_square(counts, throws), FAIR_LIMIT, counts)
        # the joker lands in any of the five places
        places = Counter(next(i for i, d in enumerate(roll_dice()) if d.is_joker) for _ in range(5000))
        self.assertEqual(set(places), set(range(5)))

    def test_a_reroll_is_fair(self):
        g = GameEngine(["A", "B"])
        counts, rolls = Counter(), 0
        while rolls < 30000:
            g.start_turn()
            g.reroll([0, 1, 2, 3, 4])
            counts.update(d.value for d in g.dice)
            rolls += 5
            g.dice, g.rolls_left = [], 0
        self.assertLess(chi_square(counts, rolls), FAIR_LIMIT, counts)


if __name__ == "__main__":
    unittest.main()
