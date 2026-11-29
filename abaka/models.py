import random
from enum import Enum, auto

class Category(Enum):
    PAIR = auto()
    TWO_PAIRS = auto()
    TRIPS = auto()
    SMALL_STRAIGHT = auto()
    LARGE_STRAIGHT = auto()
    FULL = auto()
    KARE = auto()
    ABAKA = auto()
    SUM = auto()
    SCHOOL_1 = auto()
    SCHOOL_2 = auto()
    SCHOOL_3 = auto()
    SCHOOL_4 = auto()
    SCHOOL_5 = auto()
    SCHOOL_6 = auto()

# The School rows and the number each one counts (one lookup instead of parsing the name).
SCHOOL_NUMBERS = {Category.SCHOOL_1: 1, Category.SCHOOL_2: 2, Category.SCHOOL_3: 3,
                  Category.SCHOOL_4: 4, Category.SCHOOL_5: 5, Category.SCHOOL_6: 6}


def is_school(category: Category) -> bool:
    return category in SCHOOL_NUMBERS


class Die:
    def __init__(self, value, is_joker=False):
        self.value = value
        self.is_joker = is_joker
    def __repr__(self):
        return f"J({self.value})" if self.is_joker else f"{self.value}"

# The dice come from the operating system's random source (os.urandom), as a casino's would:
# each face exactly 1 in 6, each die on its own, and no throw can be foreseen from earlier
# ones. Python's default generator (the Mersenne Twister) is as fair, but its next numbers
# can be worked out from enough of its past ones.
_SYSTEM_DICE = random.SystemRandom()
_dice = _SYSTEM_DICE


def seed_dice(seed=None):
    """Tests and tools only: repeatable dice from `seed`; no seed puts the system's dice back."""
    global _dice
    _dice = _SYSTEM_DICE if seed is None else random.Random(seed)


def roll_die():
    """One die, 1 to 6."""
    return _dice.randint(1, 6)


def roll_dice():
    """Roll 4 normal dice and 1 joker die (random 1-6). Joker is wild only when it shows 1."""
    dice = [Die(roll_die()) for _ in range(4)]
    dice.append(Die(roll_die(), is_joker=True))
    _dice.shuffle(dice)
    return dice
