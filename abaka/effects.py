"""
Reactions and effects, for every client: the web page (ui_components/effects.py draws
them) and the API for apps (abaka/api.py sends these words with each event, so an app
shows them as they are, in its player's language).

- Which throw or move brings which effect (`celebration`): the owner's rules of Backlog
  items 23 and 32. The rooms ask after every move (abaka/rooms.py, _act) and keep the event.
- What a reaction or an effect says: a reaction's emoji and label, who sent it to whom,
  and an effect's banner. All of it is plain text; whoever shows it escapes it for its
  own page.

No Streamlit here, and Python 3.8 like the rest of the package.
"""

from typing import Dict, List, Optional, Tuple

from .engine import GameEngine
from .i18n import t
from .models import Category
from .moves import row_name
from .scoring import is_royal_full, score_category

# Effects, shown on every screen as the dice land (owner, 2026-11-19; see celebration).
GRAND_FIREWORKS = "grand_fireworks"   # Abaka or the royal full house on the first roll
FIREWORKS = "fireworks"               # Abaka or the royal full house after a reroll
SPARKLES = "sparkles"                 # a straight, full house or four of a kind on the first roll; a bonus earned
TEARS = "tears"                       # Abaka or the royal full house with its row already full (a tester, 2026-11-26)
# Thrown on the first roll, these bring sparkles. When the dice make more than one (a wild joker),
# the banner names the first in this list.
_SPARKLE_HITS = (Category.KARE, Category.FULL, Category.LARGE_STRAIGHT, Category.SMALL_STRAIGHT)

# Reaction (one of abaka.rooms.REACTIONS) -> its emoji and its label in English. A label
# goes through t() when it is shown.
REACTION_LOOKS: Dict[str, Tuple[str, str]] = {
    "lucky": ("\U0001F340", "Lucky!"),
    "mrlucky": ("\U0001F60E", "Mr. Lucky"),
    "nice": ("\U0001F44F", "Nice!"),
    "wow": ("\U0001F62E", "Wow!"),
    "ouch": ("\U0001F62C", "Ouch"),
    "hurry": ("⏳", "Hurry up"),
    "gg": ("\U0001F91D", "GG"),
    "haha": ("\U0001F602", "Haha"),
    "fire": ("\U0001F525", "On fire!"),
    # The teasing ones (a tester's friend: "all the reactions are positive, rude ones are missing").
    "argh": ("\U0001F92C", "Damn!"),
    "seriously": ("\U0001F644", "Seriously?"),
    "unfair": ("\U0001F624", "Unfair!"),
    "clown": ("\U0001F921", "Clown"),
}
COLUMNS = ("I", "II", "III")


def celebration(before: GameEngine, after: GameEngine) -> Optional[dict]:
    """
    The effect every player sees after this move, if it earned one (owner, 2026-11-19):

    - a throw shows what the dice make, as they land, whatever the player then writes:
      Abaka or the royal full house (1-1-1-2-2) bring fireworks, bigger on the first roll;
      a straight, a full house or four of a kind on the first roll bring sparkles;
    - but only a combination the thrower can still write counts: Abaka needs a free cell in
      the Abaka row, the royal full house one in Full house, and so on. Abaka or the royal
      full house with its row already full brings tears instead (a tester, 2026-11-26:
      "fireworks are out of place, or they need crying added");
    - a move that earns its player a row or column bonus brings sparkles.

    `before` is the game as it was before the move (installed engines never change). The
    starting throw brings nothing: it is not a turn and never scores.
    """
    if after.dice:  # only a roll or a reroll leaves dice on the table; a written move clears them
        return _throw_effect(after)
    if after.last_move is not None and after.last_move != before.last_move:
        return _bonus_effect(before, after, after.last_move[0])
    return None


def _throw_effect(engine: GameEngine) -> Optional[dict]:
    dice, first, seat = engine.dice, engine.first_roll, engine.current
    table = engine.players[seat].table

    def room_for(category: Category) -> bool:
        return any(value is None for value in table[category][:3])

    big = [what for what, category, made in (("ABAKA", Category.ABAKA, score_category(dice, Category.ABAKA)),
                                             ("ROYAL", Category.FULL, is_royal_full(dice)))
           if made and room_for(category)]
    if big:
        return {"kind": "effect", "effect": GRAND_FIREWORKS if first else FIREWORKS, "seat": seat,
                "what": big[0], "first": first}
    if score_category(dice, Category.ABAKA) or is_royal_full(dice):
        # Thrown, with nowhere to write it.
        return {"kind": "effect", "effect": TEARS, "seat": seat,
                "what": "ABAKA" if score_category(dice, Category.ABAKA) else "ROYAL", "first": first}
    hit = next((c for c in _SPARKLE_HITS if room_for(c) and score_category(dice, c)), None) if first else None
    if hit is None:
        return None
    return {"kind": "effect", "effect": SPARKLES, "seat": seat, "what": hit.name, "first": True}


def _bonus_effect(before: GameEngine, after: GameEngine, seat: int) -> Optional[dict]:
    """Sparkles for the row and column bonuses this move earned the player (a crossed-out bonus earns none)."""
    old, new = before.players[seat], after.players[seat]
    if new.bonuses_void:
        return None  # below zero in School no bonus counts
    rows = [(category.name, new.table[category][3]) for category in Category
            if old.table[category][3] is None and _points(new.table[category][3])]
    columns = [(col, value) for col, value in enumerate(new.column_bonus)
               if old.column_bonus[col] is None and _points(value)]
    if not rows and not columns:
        return None
    extra = new.super_bonus if _points(new.super_bonus) and not _points(old.super_bonus) else None
    return {"kind": "effect", "effect": SPARKLES, "seat": seat, "what": "BONUS",
            "rows": rows, "columns": columns, "super": extra}


def _points(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def player_name(names: List[str], seat: int) -> str:
    return names[seat] if 0 <= seat < len(names) else "?"


def reaction_words(event: dict, names: List[str], me: Optional[int]) -> dict:
    """
    A reaction as the player in seat `me` reads it (None: no seat of their own, as on one
    device): its `emoji` and `label`, `who` sent it ("Ann", "You", "Ann → Bob", "Ann → you"),
    and `to_you`, whether it was aimed at this player.
    """
    emoji, label = REACTION_LOOKS.get(event["reaction"], ("", event["reaction"]))
    seat, to = event["seat"], event.get("to")
    who = t("You") if seat == me else player_name(names, seat)
    if to is not None:
        who = t("{name} → you", name=who) if to == me else f"{who} → {player_name(names, to)}"
    return {"emoji": emoji, "label": t(label), "who": who, "to_you": to is not None and to == me}


def effect_words(event: dict, names: List[str], me: Optional[int]) -> Tuple[str, str]:
    """An effect's banner as the player in seat `me` reads it: its title, and the line under it."""
    who = t("You") if me is not None and event.get("seat") == me else player_name(names, event["seat"])
    what = event.get("what") or event.get("category") or ""
    if what == "BONUS":
        parts = [t("{row} row +{points}", row=_row(name), points=int(points))
                 for name, points in event.get("rows", ())]
        parts += [t("column {n} +{points}", n=COLUMNS[col] if 0 <= col < 3 else "?", points=int(points))
                  for col, points in event.get("columns", ())]
        if event.get("super"):
            parts.append(t("bonus for bonus +{points}", points=int(event["super"])))
        return (t("Bonus!") if len(parts) == 1 else t("Bonuses!")), " · ".join([who] + parts)
    if event.get("effect") == TEARS:
        title = (t("Abaka, and nowhere to write it 😭") if what == "ABAKA"
                 else t("Royal full house, and nowhere to write it 😭"))
    elif what == "ABAKA":
        title = t("Abaka!")
    elif what == "ROYAL":
        title = t("Royal full house!")
    else:
        title = _row(what) + "!"
    return title, who + (f" · {t('first roll')}" if event.get("first") else "")


def _row(name: str) -> str:
    try:
        return row_name(Category[name])
    except KeyError:
        return name


__all__ = ["COLUMNS", "FIREWORKS", "GRAND_FIREWORKS", "REACTION_LOOKS", "SPARKLES", "TEARS", "celebration",
           "effect_words", "player_name", "reaction_words"]
