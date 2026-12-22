from .constants import COMBO_CATS
from .models import Category, is_school

class PlayerState:
    def __init__(self, name):
        self.name = name
        # 3 score slots + 1 bonus slot per row
        self.table = {cat: [None, None, None, None] for cat in Category}
        # column bonuses for slots 0..2
        self.column_bonus = [None, None, None]
        # school balance (value lives in the last written school cell)
        self.school_balance = 0
        self.school_balance_loc = None  # (Category, slot_index)

    def clone(self):
        """An independent copy of this player's table (see GameEngine.clone)."""
        p = PlayerState.__new__(PlayerState)
        p.__dict__.update(self.__dict__)
        p.table = {cat: list(cells) for cat, cells in self.table.items()}
        p.column_bonus = list(self.column_bonus)
        return p

    def record(self, category, slot_index, score):
        if slot_index not in (0, 1, 2):
            raise ValueError("Slot index must be 0,1,2")
        if any(v is None for v in self.table[category][:slot_index]):
            raise ValueError("Must fill the leftmost free slot in this row")
        if self.table[category][slot_index] is not None:
            raise ValueError("Slot already filled")
        self.table[category][slot_index] = score

    def cross(self, category, slot_index):
        if slot_index not in (0, 1, 2):
            raise ValueError("Slot index must be 0,1,2")
        if any(v is None for v in self.table[category][:slot_index]):
            raise ValueError("Must fill the leftmost free slot in this row")
        if self.table[category][slot_index] is not None:
            raise ValueError("Slot already filled")
        self.table[category][slot_index] = 'X'

    def is_complete(self):
        return all(all(v is not None for v in slots[:3]) for slots in self.table.values())

    def non_school_complete(self):
        for cat, slots in self.table.items():
            if not is_school(cat) and not all(v is not None for v in slots[:3]):
                return False
        return True

    @property
    def bonuses_void(self) -> bool:
        """A negative School balance takes every bonus away (owner, 2026-12-22): the row and
        column bonuses stay written and count again if the balance comes back to zero."""
        return self.school_balance < 0

    @property
    def super_bonus(self):
        """The bonus for bonus (the owner's rule, 2026-12-22), the 4th cell of the column bonus
        line: all three column bonuses, or all nine combination rows' bonuses (School does not
        count), earn the largest of them (of the larger set, with both). None while it can still
        be earned, "X" once it cannot. Worked out from the board, so nothing more is saved."""
        sets = [self.column_bonus, [self.table[c][3] for c in COMBO_CATS]]
        earned = [max(values) for values in sets if all(isinstance(v, int) for v in values)]
        if earned:
            return max(earned)
        return "X" if all("X" in values for values in sets) else None

    def calculate_score(self):
        total = 0
        # sum all numeric cells including row-bonus cells
        for _, slots in self.table.items():
            for v in slots[:3] if self.bonuses_void else slots:
                if isinstance(v, int):
                    total += v
        # add column bonuses
        for v in () if self.bonuses_void else self.column_bonus + [self.super_bonus]:
            if isinstance(v, int):
                total += v

        # endgame penalty: -100 per negative point of school balance
        if isinstance(self.school_balance, int) and self.school_balance < 0:
            total += self.school_balance * 100  # e.g., -8 -> -800

        return total