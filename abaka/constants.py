from __future__ import annotations
from typing import List
from .models import Category

SCHOOL_CATS: List[Category] = [
    Category.SCHOOL_1, Category.SCHOOL_2, Category.SCHOOL_3,
    Category.SCHOOL_4, Category.SCHOOL_5, Category.SCHOOL_6,
]
COMBO_CATS: List[Category] = [
    Category.PAIR, Category.TWO_PAIRS, Category.TRIPS,
    Category.SMALL_STRAIGHT, Category.LARGE_STRAIGHT,
    Category.FULL, Category.KARE, Category.ABAKA, Category.SUM,
]
