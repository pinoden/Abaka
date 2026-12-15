"""
Abaka — Streamlit app.

Screens:
  * Home: start a game on this device, create an online game, or join by code.
  * Invite (?room=CODE-KEY, the game's full code): join or rejoin an online game. The code
    alone opens nothing (Backlog item 31).
  * Waiting room: share the invite link until the second player joins.
  * Game: shared by both modes (ui_components/main_ui.py).

Online games live in a shared room inside this server process (abaka/rooms.py);
browsers send moves to it and poll it, so both players see every roll and score
as it happens.
"""

import hmac
import importlib
import socket
import sys
import threading
import time
from html import escape
from typing import List, Optional
from urllib.parse import urlsplit

import streamlit as st

import code_version

if "server" not in code_version.PACKAGES:  # a code_version loaded before server/ existed (an update
    code_version = importlib.reload(code_version)  # pulled while no page was open): it would not reload server/

# Before importing the game's modules: make sure they match the files on disk (a
# commit pulled while nobody had the app open would otherwise leave old ones loaded).
code_version.load_current()

from abaka.rooms import (  # noqa: E402
    COMPUTER_LEVELS, MAX_PLAYERS, MIN_PLAYERS, RoomEngine, RoomError, RoomStore, clean_name, full_code,
    is_valid_code, normalize_code, split_code, within_limit)
from abaka.seats import requests_for  # noqa: E402
from abaka.bot import SUGGESTED_LEVEL, computer_names, level_name  # noqa: E402
from abaka.clubs import MAX_CLUB_NAME_LENGTH, ClubError, ClubStore, is_club_code, member_key  # noqa: E402
from ui_components.actions import forget_action_error  # noqa: E402
from ui_components.chat import render_chat  # noqa: E402
from ui_components.device import (browser_clubs, browser_games, device_to_keep, device_wait, keep_device,  # noqa: E402
                                  remember_clubs, remember_games, device as _device)
from ui_components.effects import render_events, render_reaction_bar  # noqa: E402
from abaka.i18n import LANGUAGES, error, md, players_count, set_language, t  # noqa: E402
from ui_components.main_ui import (  # noqa: E402
    initialize_session_state, render_game, render_language_switch, render_top_bar, reset_turn_selection)
from ui_components.rules import rules_md  # noqa: E402
from ui_components.style import brand_html, chip, inject_global_css  # noqa: E402
from server import stores  # noqa: E402

# How often a page checks its room for changes (other players' moves):
POLL_FAST = 1.0    # someone else is acting, or players are joining
POLL_CALM = 3.0    # your own turn (nobody else can move), or the game is over
POLL_IDLE = 10.0   # a same-device game (only a second device could change it)
POLL_COMPUTER = 0.5  # the computer's turn: each check may make its next step (rooms.py)
GAMES_PER_SESSION = 10              # a browser may start this many games...
GAMES_PER_SESSION_WINDOW = 10 * 60  # ...in this many seconds (a guard against scripts)
MY_GAMES_KEPT = 10   # games a browser remembers for "Continue a game"...
MY_GAMES_SHOWN = 6   # ...and how many unfinished ones it shows
POLL_CLUB = 5.0      # a club's page looks for the club's games that wait for players this often
MY_CLUBS_KEPT = 6    # clubs a browser remembers for the home page
CLUB_GAMES_SHOWN = 10  # recent games on a club's page
POLL_ASK = 2.0       # a device waiting to be let in to a seat asks about the answer this often

stores.log_to_stderr()  # the game's log to stderr (Streamlit Cloud: Manage app); where games are saved: server/stores.py


@st.cache_resource
def _store_registry() -> dict:
    # Do not edit this function: its source is its cache key. An edit would start a
    # second registry after the next code update and leave the previous store running.
    return {"lock": threading.Lock(), "store": None}


def _running_current_code() -> bool:
    """False in pages still running code from before an update (their once-a-second poll)."""
    rooms_module = sys.modules.get("abaka.rooms")
    return rooms_module is not None and getattr(rooms_module, "RoomStore", None) is RoomStore


def get_store() -> RoomStore:
    """
    The one RoomStore shared by every browser session of this server.

    Streamlit Community Cloud applies a commit by reloading the app's modules, but
    cached objects survive, and a store made by the old code breaks the new code
    (after PR #13, "Create game" failed with a TypeError on the live app). So when
    the new code first asks for the store, the old one is retired (its rooms are
    freed; writes under way finish) and a new one loads the saved games from disk.
    Pages still running the old code get the new store too, so nobody keeps polling
    a store that no longer changes, and old stores never pile up in memory.

    A server started from abaka_server.py also serves the API for apps; its pages
    then share the API's stores (server/stores.py, the same rules).
    """
    if stores.serving_api():
        return stores.get_store()
    registry = _store_registry()
    with registry["lock"]:
        store = registry["store"]
        if store is None or (type(store) is not RoomStore and _running_current_code()):
            if store is not None:
                store.retire()
            store, registry["clubs"] = stores.make_stores()  # the clubs come with the store
            registry["store"] = store
        return store


def get_clubs() -> ClubStore:
    """The ClubStore made together with the current RoomStore (see get_store)."""
    if stores.serving_api():
        return stores.get_clubs()
    get_store()
    registry = _store_registry()
    with registry["lock"]:
        if registry.get("clubs") is None:  # a store made by code from before clubs
            registry["clubs"] = ClubStore(repository=stores.repository("abaka_clubs", "clubs"))
        return registry["clubs"]


def main():
    st.set_page_config(page_title="Abaka", page_icon="\U0001F3B2", layout="wide",
                       initial_sidebar_state="collapsed")
    inject_global_css()
    initialize_session_state()
    ss = st.session_state
    ss.setdefault("room_code", None)   # room (online or same-device game) this browser is in
    ss.setdefault("seat_token", None)  # proves which seat this browser controls
    ss.setdefault("lobby_notice", None)
    ss.setdefault("lobby_info", None)
    ss.setdefault("my_games", [])      # codes of games this browser played, newest first
    ss.setdefault("my_clubs", [])      # codes of clubs this browser opened, newest first
    set_language(_pick_language())
    ss.setdefault("game_keys", {})     # code -> key of each game in my_games, to keep them in the browser
    keep_device()  # which browser this is: it holds its seats (Backlog item 37, ui_components/device.py)
    _bring_back_my_games()
    _bring_back_my_clubs()
    ss.on_home = ss.on_club = False

    store = get_store()
    # ?room= holds a game's full code (code and key): its code alone opens nothing (Backlog item 31).
    invited_code, invited_key = split_code(st.query_params.get("room", ""))
    club_code = normalize_code(st.query_params.get("club", ""))
    if is_club_code(club_code) and get_clubs().exists(club_code):
        # Before the list is written to the browser: a club's page may never run again (no click).
        ss.my_clubs = ([club_code] + [c for c in ss.my_clubs if c != club_code])[:MY_CLUBS_KEPT]
    remember_games([full_code(c, ss.game_keys[c]) for c in ss.my_games if c in ss.game_keys])
    remember_clubs(ss.my_clubs)

    if ss.room_code:
        try:
            _render_online(store)
        except RoomError as e:
            # The room vanished mid-render (expired, or the server restarted).
            _leave_room(notice=error(str(e)))
            st.rerun()
        return
    try:
        if invited_code:
            _render_invite(store, invited_code, invited_key)
        elif club_code:
            ss.on_club = True  # the browser's answer redraws it, so the club is written to the browser
            _render_club(store, get_clubs(), club_code)
        else:
            ss.on_home = True  # the browser's games, when they come, redraw it (ui_components/device.py)
            _render_home(store)
    except RoomError as e:
        # A game went between two looks at it (its last player left it, or an update replaced
        # the store while this page was drawn): say so, not an error box with a traceback.
        st.warning(error(str(e)))


def _pick_language() -> str:
    """The page's language: the EN/RU switch (kept in the session and in ?lang=), else the browser's."""
    ss = st.session_state
    asked = st.query_params.get("lang")
    if asked in LANGUAGES:
        ss.lang = asked
    if ss.get("lang") not in LANGUAGES:
        try:
            browser = (st.context.locale or "").lower()
        except Exception:  # older Streamlit, or no browser (tests)
            browser = ""
        ss.lang = "ru" if browser.startswith("ru") else "en"
    return ss.lang


def _language_row(key: str) -> None:
    with st.container(horizontal=True, horizontal_alignment="right", key=f"{key}-row"):
        render_language_switch(key)


# ------------------------------------------------------------------ home ----

def _render_home(store: RoomStore) -> None:
    _language_row("lang-home")
    st.html(f'<div class="ab-hero">{brand_html(56)}'
            f"<p>{t('The dice game of combinations. Play with friends on one screen or online.')}</p></div>")
    _show_lobby_notice()
    _render_my_games(store)

    _, local_col, online_col, _ = st.columns([0.4, 5, 5, 0.4], gap="large")
    with local_col:
        with st.container(border=True, key="card-local"):
            _card_header("\U0001F465", t("Same device"),
                         t("Take turns on this screen, or play against the computer."))
            count = _player_count("local_count")
            # The computer plays the last seats (abaka/bot.py, Backlog item 33).
            computers = _computer_count(count)
            level = _computer_level() if computers else None
            people = count - computers
            with st.form("local_game", border=False):
                typed = [st.text_input(t("Player {i}", i=i), placeholder=t("Name"), max_chars=20, key=f"local_p{i}")
                         for i in range(1, people + 1)]
                seats = list(range(people, count))
                names = computer_names([""] * count, seats)
                if computers:
                    st.html('<div class="ab-computers">' + "".join(
                        f'<span>&#129302; {escape(names[i])}</span>' for i in seats) + "</div>")
                if st.form_submit_button(t("Start game"), type="primary", icon=":material/play_arrow:",
                                         use_container_width=True):
                    # Saved like an online game: it gets a code and can be continued from its link.
                    names = [name.strip() or t("Player {i}", i=i) for i, name in enumerate(typed, 1)] + names[people:]
                    _start_game(lambda: store.create_local(names, computers=seats, level=level))

    with online_col:
        with st.container(border=True, key="card-online"):
            _card_header("\U0001F310", t("Online"), t("Each player on their own device. Invite friends with a link."))
            players = _player_count("online_count")
            with st.form("create_game", border=False):
                name = st.text_input(t("Your name"), placeholder=t("Name"), max_chars=20, key="create_name")
                if st.form_submit_button(t("Create game"), type="primary", icon=":material/add_link:",
                                         use_container_width=True):
                    _start_game(lambda: store.create(name.strip() or t("Player {i}", i=1), players, device=device_to_keep()))
            st.html(f'<div class="ab-or">{t("or open a game by its code")}</div>')
            with st.form("find_game", border=False):
                typed = st.text_input(t("Game code"), placeholder=t("e.g. Q47CH-8XJ4PN2R"), max_chars=300,
                                      key="find_code", help=t("The full code, or the game's link. Join a friend's "
                                                              "game, or continue a saved game."))
                if st.form_submit_button(t("Open game"), icon=":material/login:", use_container_width=True):
                    code, key = split_code(typed)
                    if key and store.opens(code, key):
                        st.query_params["room"] = full_code(code, key)
                        st.rerun()
                    elif not key:
                        st.error(t("That is only the first part of a game's code. The full code looks like "
                                   "Q47CH-8XJ4PN2R: ask a player of the game for it."))
                    else:
                        st.error(t("No game with that code. Check it and try again."))

    _render_clubs_card(get_clubs())

    _, mid, _ = st.columns([0.4, 10, 0.4])
    with mid:
        with st.expander(t("How to play"), icon=":material/help:"):
            st.markdown(rules_md())
        st.caption(_storage_note(store))


def _storage_note(store: RoomStore) -> str:
    """One line at the foot of the home page: where games are saved (no address or password)."""
    storage = store.storage()
    if storage == "database":
        return t("Games are saved in the database.")
    if storage in ("files", "memory"):
        return t("Games are saved on this server only.")
    why = {
        "database:password": t("the database refused the password"),
        "database:unreachable": t("the database cannot be reached"),
        "database:not connected yet": t("the database is not connected yet"),
    }.get(storage, t("the database reported an error"))
    return t("Games are saved on this server only: {why}.", why=why)


def _render_clubs_card(clubs: ClubStore) -> None:
    """Home page: create a club, open one by its code, or go back to a club this browser knows."""
    ss = st.session_state
    _, mid, _ = st.columns([0.4, 10, 0.4])
    with mid:
        with st.container(border=True, key="card-clubs"):
            _card_header("\U0001F3C6", t("Clubs"),
                         t("A leaderboard for your group of friends. Games started from a club count for its table."))
            known = [(code, clubs.name(code)) for code in ss.get("my_clubs", [])]
            known = [(code, name) for code, name in known if name is not None]
            ss.my_clubs = [code for code, _ in known]
            if known:
                with st.container(horizontal=True, key="my-clubs-row"):
                    for code, name in known:
                        if st.button(md(name), key=f"club-{code}", icon=":material/leaderboard:"):
                            _open_club(code)
            create_col, open_col = st.columns(2, gap="medium")
            with create_col:
                with st.form("create_club", border=False):
                    name = st.text_input(t("Club name"), placeholder=t("e.g. Friday dice"), max_chars=30,
                                         key="club_name")
                    if st.form_submit_button(t("Create club"), icon=":material/add:", use_container_width=True):
                        # Clubs count with new games in the per-browser limit, as the API counts them
                        # per client (server/http.py): a club is kept for a year.
                        if not clean_name(name, "", MAX_CLUB_NAME_LENGTH):
                            st.error(error("Give the club a name."))
                        elif not _may_start_a_game():
                            st.error(t("You started a lot of games just now. Please wait a few minutes."))
                        elif _my_club_named(clubs, name):
                            # A tester made one club three or four times over (2026-12-14).
                            ss.lobby_info = t("You already have a club with this name. Here it is.")
                            _open_club(_my_club_named(clubs, name))
                        else:
                            try:
                                _open_club(clubs.create(name))
                            except ClubError as e:
                                st.error(error(str(e)))
            with open_col:
                with st.form("find_club", border=False):
                    typed = st.text_input(t("Club code"), placeholder=t("e.g. K7PX2M"), max_chars=8,
                                          key="find_club_code")
                    if st.form_submit_button(t("Open club"), icon=":material/login:", use_container_width=True):
                        code = normalize_code(typed)
                        if is_club_code(code) and clubs.exists(code):
                            _open_club(code)
                        else:
                            st.error(t("No club with that code. Check it and try again."))
            # Another browser or a new phone does not know the club, and its code is on the club's
            # own page (a tester, 2026-12-15). A member with a PIN finds it by name; nobody else.
            with st.expander(t("Lost your club? Find it by its name")):
                st.caption(t("For members who signed in with a PIN on the club's page."))
                with st.form("find_club_by_name", border=False):
                    club_name = st.text_input(t("Club name"), max_chars=MAX_CLUB_NAME_LENGTH, key="find_club_name")
                    member = st.text_input(t("Your name in the club"), max_chars=40, key="find_club_member")
                    pin = st.text_input(t("PIN"), type="password", max_chars=8, key="find_club_pin")
                    if st.form_submit_button(t("Find club"), icon=":material/search:", use_container_width=True):
                        if _device() is None:
                            st.error(t("One moment…"))
                        else:
                            try:
                                found = clubs.find(club_name, member, pin.strip(), _device())
                            except ClubError as e:  # PinTries too
                                st.error(error(str(e)))
                            else:
                                _open_club(found)


def _my_club_named(clubs: ClubStore, name: str) -> Optional[str]:
    """The club this browser already has under this name (capitals and spaces aside), if any."""
    wanted = member_key(clean_name(name, "", MAX_CLUB_NAME_LENGTH))
    return next((code for code in st.session_state.get("my_clubs", [])
                 if member_key(clubs.name(code) or "") == wanted), None)


def _bring_back_my_clubs() -> None:
    """The clubs this browser kept from earlier visits, after this session's own (ui_components/device.py)."""
    ss = st.session_state
    kept = browser_clubs()
    if not kept:
        return
    for code in kept:
        if isinstance(code, str) and is_club_code(code) and code not in ss.my_clubs:
            ss.my_clubs.append(code)
    ss.my_clubs = ss.my_clubs[:MY_CLUBS_KEPT]


def _open_club(code: str) -> None:
    st.query_params["club"] = code
    st.rerun()


def _render_club(store: RoomStore, clubs: ClubStore, code: str) -> None:
    """A club's page: its table, a link to share, new club games, and the latest results."""
    ss = st.session_state
    _language_row("lang-club")
    _show_lobby_notice()
    club = clubs.get(code)
    if club is None:
        with _centered():
            st.error(t("No club with that code. Check it and try again."))
            _club_home_button()
        return
    ss.my_clubs = ([code] + [c for c in ss.get("my_clubs", []) if c != code])[:MY_CLUBS_KEPT]
    mine = [view for view in _my_unfinished(store) if view.club == code]
    # The member this browser is signed in as (Backlog item 46). Only the browser's own secret:
    # one offered in a session's first moment may not be the one the browser already keeps.
    me = clubs.me(code, _device())

    _, mid, _ = st.columns([0.4, 10, 0.4])
    with mid:
        _club_home_button()
        st.html(f'<div class="ab-club-head"><div class="ab-card-icon">&#127942;</div>'
                f'<div class="ab-card-title">{escape(club["name"])}</div>'
                f'<div class="ab-card-sub">{t("Club code")} <b>{code}</b> · '
                f'{t("Games started on this page count for the table.")}</div></div>')
        board, play = st.columns([7, 5], gap="large")
        with board:
            with st.container(border=True, key="card-club-table"):
                st.html(_club_table_html(club))
            _render_members(clubs, code, me)
            if club["games"]:
                with st.container(border=True, key="card-club-games"):
                    st.html(_club_games_html(club))
        with play:
            if mine:
                # A club game left half way: it is saved, and this is where its players look for it
                # (a tester, 2026-12-14: "created a game and left it, it seems it was not saved").
                with st.container(border=True, key="card-club-continue"):
                    st.html(f'<div class="ab-card-title">{t("Unfinished club games")}</div>'
                            f'<div class="ab-card-sub">{t("Saved after every move, in this browser.")}</div>')
                    if not _confirm_delete(store, mine):
                        _game_buttons(mine)
            _club_tables(store, code)
            with st.container(border=True, key="card-club-play"):
                known = clubs.member_names(code)
                _card_header("\U0001F3B2", t("New club game"),
                             t("Pick the club's players, or type a new name.") if known else
                             t("Type the names the same way each time; capital letters do not matter."))
                # A visible choice: as tabs, "Online" was missed (a tester, 2026-12-14).
                where = _where_to_play()
                if where == "local":
                    count = _player_count("club_local_count")
                    with st.form("club_local_game", border=False):
                        typed = [_name_field(t("Player {i}", i=i), f"club_p{i}", known, me if i == 1 else None)
                                 for i in range(1, count + 1)]
                        if st.form_submit_button(t("Start game"), type="primary", icon=":material/play_arrow:",
                                                 use_container_width=True):
                            names = [name.strip() or t("Player {i}", i=i) for i, name in enumerate(typed, 1)]
                            if len({member_key(n) for n in names}) < len(names):
                                st.error(t("Each player needs a different name."))
                            else:
                                _start_game(lambda: store.create_local(names, club=code))
                else:
                    players = _player_count("club_online_count")
                    with st.form("club_online_game", border=False):
                        if me:  # a member plays under their own name: nobody else can, online
                            st.html(f'<div class="ab-card-sub">{t("You play as {name}.", name=escape(me))}</div>')
                            name = me
                        else:
                            name = _name_field(t("Your name"), "club_host", known)
                        st.caption(t("You get a link to send to the other players. They can also join from "
                                     "this page while you wait."))
                        if st.form_submit_button(t("Create game"), type="primary", icon=":material/add_link:",
                                                 use_container_width=True):
                            _start_game(lambda: store.create(name.strip() or t("Player {i}", i=1), players,
                                                             club=code, device=device_to_keep()))
            with st.container(border=True, key="card-club-share"):
                st.html(f'<div class="ab-card-sub">{t("Invite friends to the club with this link:")}</div>')
                link, _ = _invite_link(code, "club")
                if link:
                    st.code(link, language=None, wrap_lines=True)
                st.caption(t("Whoever opens this link sees the club and can start its games. Members sign in "
                             "with their name and a PIN, so nobody else can play under their name online."))


def _where_to_play() -> str:
    """A club game on this device ("local") or online. Clicking the chosen option again keeps it."""
    ss = st.session_state
    key, last_key = "club_where", "club_where_last"

    def keep() -> None:
        if ss.get(key) is None:
            ss[key] = ss.get(last_key, "local")
        ss[last_key] = ss[key]

    names = {"local": t("Same device"), "online": t("Online")}
    value = st.segmented_control(t("Where do you play?"), list(names), default="local", key=key,
                                 format_func=names.get, on_change=keep)
    return value or ss.get(last_key, "local")


def _club_tables(store: RoomStore, club: str) -> None:
    """The club's online games that wait for players, looked for every few seconds (one fragment per page)."""
    _watch_club_tables(club)


@st.fragment(run_every=POLL_CLUB)
def _watch_club_tables(club: str) -> None:
    tables = get_store().club_tables(club)
    if not tables:
        return
    with st.container(border=True, key="card-club-tables"):
        st.html(f'<div class="ab-card-title">{t("Waiting for players")}</div>'
                f'<div class="ab-card-sub">{t("Online club games you can join now.")}</div>')
        for table in tables:
            label = t("Join {names} · {seated} of {capacity}", names=", ".join(md(n) for n in table["names"]),
                      seated=len(table["names"]), capacity=table["capacity"])
            if st.button(label, key=f"join-{table['code']}", icon=":material/login:"):
                st.query_params["room"] = full_code(table["code"], table["key"])
                st.rerun()


def _name_field(label: str, key: str, known: List[str], default: Optional[str] = None) -> str:
    """
    A player's name. In a club that has players, a list of them that also takes a new name
    typed in (so the same player gets the same name every time); otherwise a text box.
    `default`: the name picked at first (a signed-in member's own).
    """
    if not known:
        return st.text_input(label, placeholder=t("Name"), max_chars=20, key=key)
    # A different key from the text box: Streamlit keeps a widget's value by key and type.
    index = known.index(default) if default in known else None
    # A field drawn before its default was known keeps its value: a new key picks the default.
    picked = st.selectbox(label, known, index=index, key=f"{key}-pick" + (f"-{default}" if index is not None else ""),
                          accept_new_options=True,
                          placeholder=t("Pick a player or type a new name"))
    return picked or ""


def _render_members(clubs: ClubStore, code: str, me: Optional[str]) -> None:
    """
    The club's members (Backlog item 46): who is in it, signing in on this browser with a name
    and a PIN, and adding a name. A member with a PIN plays the club's online games only from a
    browser signed in as them.
    """
    roster = clubs.roster(code)
    with st.container(border=True, key="card-club-members"):
        names = "".join(
            f'<li><span class="ab-name">{escape(m["name"])}</span>'
            f'<span class="ab-member-state">{"&#128274;" if m["pin"] else ""}'
            f'{"" if m["pin"] else t("not signed in yet")}</span></li>' for m in roster)
        st.html(f'<div class="ab-card-title">{t("Members")}</div>'
                f'<div class="ab-card-sub">&#128274; {t("signed in with a PIN: only they can play under that name online.")}</div>'
                + (f'<ul class="ab-club-members">{names}</ul>' if roster else
                   f'<div class="ab-card-sub">{t("Nobody yet. Add yourself below.")}</div>'))
        notice = st.session_state.pop("club_notice", None)  # a refusal from the callbacks below
        if notice:
            st.error(error(notice))  # translated here: a callback runs before the page's language is set
        if me:
            with st.container(horizontal=True, key="club-me-row", vertical_alignment="center"):
                st.markdown(t("You are **{name}** in this club, on this browser.", name=md(me)))
                st.button(t("Sign out"), key="club-sign-out", type="tertiary", icon=":material/logout:",
                          on_click=_club_change, args=(lambda: clubs.sign_out(code, _device()),))
        elif _device() is None:  # the browser has not said which it is yet: a moment
            st.caption(t("One moment…"))
        else:
            with st.form("club_sign_in", border=False):
                how = t("Pick your name or type a new one, and a PIN of 4 to 8 digits. The first time, "
                        "the PIN you type becomes yours; on another device, type the same PIN.")
                st.html(f'<div class="ab-card-sub"><b>{t("This is me")}</b> · {how}</div>')
                names = [m["name"] for m in roster]
                _name_field(t("Your name"), "club_me", names)
                st.text_input(t("PIN"), type="password", max_chars=8, key="club_pin")
                st.form_submit_button(t("Sign in"), icon=":material/login:", use_container_width=True,
                                      on_click=_club_change, args=(lambda: clubs.sign_in(
                                          code, _typed_name("club_me", names), (ss_get("club_pin") or "").strip(),
                                          _device()),))
        with st.expander(t("Change the list")):
            with st.form("club_add_member", border=False, clear_on_submit=True):
                st.text_input(t("Add a member"), placeholder=t("Name"), max_chars=20, key="club_add")
                st.form_submit_button(t("Add"), icon=":material/person_add:", use_container_width=True,
                                      on_click=_club_change,
                                      args=(lambda: clubs.add_member(code, ss_get("club_add") or ""),))
            if me and roster:
                st.caption(t("A member forgot their PIN, or a name was added by mistake:"))
                who = st.selectbox(t("Member"), [m["name"] for m in roster], index=None, key="club_manage",
                                   placeholder=t("Pick a member"))
                with st.container(horizontal=True):
                    st.button(t("Clear the PIN"), key="club-reset", disabled=not who, icon=":material/lock_reset:",
                              on_click=_club_change, args=(lambda: clubs.reset_pin(code, who, _device()),))
                    st.button(t("Remove"), key="club-remove", disabled=not who, icon=":material/delete:",
                              on_click=_club_change,
                              args=(lambda: clubs.remove_member(code, who, _device()),))


def ss_get(key: str):
    return st.session_state.get(key)


def _typed_name(key: str, known: List[str]) -> str:
    """What _name_field(..., key, known) holds, read in a callback."""
    return (ss_get(f"{key}-pick") if known else ss_get(key)) or ""


def _club_change(change) -> None:
    """A button's change to a club's members, made before the page is drawn; a refusal is shown once."""
    try:
        change()
    except ClubError as e:
        st.session_state.club_notice = str(e)


def _club_home_button() -> None:
    if st.button(t("Home"), key="club-home", type="tertiary", icon=":material/arrow_back:"):
        if "club" in st.query_params:
            del st.query_params["club"]
        st.rerun()


def _club_table_html(club: dict) -> str:
    members = sorted((m for m in club["members"].values() if m["games"]), key=lambda m: (-m["rating"], -m["wins"], m["name"].casefold()))
    if not members:
        return (f'<div class="ab-card-title">{t("Table")}</div>'
                f'<div class="ab-card-sub">{t("No games yet. Start one, and the table fills in when it ends.")}</div>')
    head = "".join(f"<th>{h}</th>" for h in ("#", t("Player"), t("Rating"), t("Games"), t("Wins"),
                                              t("Average"), t("Best")))
    rows = []
    for rank, m in enumerate(members, 1):
        medal = {1: "&#129351;", 2: "&#129352;", 3: "&#129353;"}.get(rank, str(rank))
        average = round(m["points"] / m["games"]) if m["games"] else 0
        rows.append(f'<tr><td class="ab-rank">{medal}</td><td class="ab-name">{escape(m["name"])}</td>'
                    f'<td class="ab-rating"><b>{round(m["rating"])}</b> {_change_html(m["change"])}</td>'
                    f'<td>{m["games"]}</td><td>{m["wins"]}</td><td class="ab-wide">{average}</td>'
                    f'<td class="ab-wide">{m["best"]}</td></tr>')
    return (f'<div class="ab-card-title">{t("Table")}</div>'
            f'<div class="ab-card-sub">{t("Everyone starts at 1000. Beating a stronger player earns more.")}</div>'
            f'<table class="ab-club-table"><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table>')


def _club_games_html(club: dict) -> str:
    items = []
    for game in club["games"][:CLUB_GAMES_SHOWN]:
        best = max(p["score"] for p in game["players"])
        players = " · ".join(
            f'<span class="{"win" if p["score"] == best else ""}">{escape(p["name"])} {p["score"]}</span>'
            for p in sorted(game["players"], key=lambda p: -p["score"]))
        when = time.strftime("%d.%m", time.localtime(game["at"]))
        items.append(f'<li><span class="ab-when">{when}</span>{players}</li>')
    return (f'<div class="ab-card-title">{t("Latest games")}</div>'
            f'<ul class="ab-club-games">{"".join(items)}</ul>')


def _start_game(create) -> None:
    """Create a game (online or same-device) and go to it, within the per-browser limit."""
    if not _may_start_a_game():
        st.error(t("You started a lot of games just now. Please wait a few minutes."))
        return
    try:
        code, token = create()
    except RoomError as e:
        st.error(error(str(e)))
        return
    _enter_room(code, token)
    st.rerun()


def _may_start_a_game() -> bool:
    ss = st.session_state
    allowed, ss.games_started = within_limit(ss.get("games_started", []), time.time(),
                                             GAMES_PER_SESSION, GAMES_PER_SESSION_WINDOW)
    return allowed


def _player_count(key: str) -> int:
    """Pick 2-5 players. Clicking the chosen option again would clear it, so keep the last choice."""
    ss = st.session_state
    last_key = key + "_last"

    def keep() -> None:
        if ss.get(key) is None:
            ss[key] = ss.get(last_key, MIN_PLAYERS)
        ss[last_key] = ss[key]

    value = st.segmented_control(t("Players"), list(range(MIN_PLAYERS, MAX_PLAYERS + 1)), default=MIN_PLAYERS,
                                 key=key, on_change=keep)
    return value or ss.get(last_key, MIN_PLAYERS)


def _computer_count(players: int) -> int:
    """How many of a same-device game's seats the computer plays: none to all but one."""
    key = f"local_computers_{players}"  # its options change with the number of players
    value = st.segmented_control(t("Computer players"), list(range(players)), default=0, key=key,
                                 help=t("The computer plays the last seats and makes its moves by itself."))
    return value or 0


def _computer_level() -> str:
    """How well the computer plays in the game being set up (Backlog item 34): Medium unless chosen."""
    value = st.segmented_control(t("Level"), list(COMPUTER_LEVELS), default=SUGGESTED_LEVEL, key="local_level",
                                 format_func=level_name,
                                 help=t("How well the computer plays. Easy makes mistakes, Hard works out every roll."))
    return value or SUGGESTED_LEVEL


def _show_lobby_notice() -> None:
    """Say once why this browser left its game (on the home or the invite page, wherever it lands)."""
    ss = st.session_state
    if ss.lobby_notice:
        st.warning(ss.lobby_notice)
        ss.lobby_notice = None
    if ss.get("lobby_info"):
        st.info(ss.lobby_info, icon=":material/save:")
        ss.lobby_info = None


def _bring_back_my_games() -> None:
    """
    The games this browser kept from earlier visits (Backlog item 42), after this session's own.
    Each comes with its key, checked before the game is shown (_render_my_games): the browser's
    list is only a reminder, and a code alone opens nothing.
    """
    ss = st.session_state
    kept = browser_games()
    if not kept:
        return
    for text in kept:
        if not isinstance(text, str):
            continue
        code, key = split_code(text)
        if is_valid_code(code) and key and code not in ss.my_games:
            ss.my_games.append(code)
            ss.game_keys[code] = key
    ss.my_games = ss.my_games[:MY_GAMES_KEPT]


def _my_unfinished(store: RoomStore) -> list:
    """
    The unfinished games this browser played, newest first (at most MY_GAMES_SHOWN: each look can
    load a game from disk). Forgets games that are gone, or whose key is not the browser's.
    """
    ss = st.session_state
    games, kept = [], []
    for code in ss.my_games:
        if len(games) == MY_GAMES_SHOWN:
            kept.append(code)  # not opened now: each look can load a game from disk
            continue
        try:
            view = store.view(code)
        except RoomError:
            continue  # the game is gone: forget it
        key = ss.game_keys.get(code)
        if key is not None and not hmac.compare_digest(key, view.key):
            continue  # not this game's key (a list someone edited, or a code reused): forget it
        ss.game_keys[code] = view.key
        kept.append(code)  # a finished game is kept: someone may start the next one
        if not (view.started and view.engine.is_game_over()):
            games.append(view)
    ss.my_games = kept
    return games


def _render_my_games(store: RoomStore) -> None:
    """
    Unfinished games this browser played: one tap to continue (they are saved after every move),
    and a way to delete one. The games of a club are listed under the club's name, the others
    first (a tester, 2026-12-14: "sorting of the saved games, by club and plain").
    """
    games = _my_unfinished(store)
    if not games:
        return
    clubs = get_clubs()
    groups = {}  # a club's name (None: no club) -> its games; the games without a club first
    for view in sorted(games, key=lambda v: bool(v.club)):
        groups.setdefault(clubs.name(view.club) if view.club else None, []).append(view)
    _, mid, _ = st.columns([0.4, 10, 0.4])
    with mid:
        with st.container(border=True, key="card-my-games"):
            st.html(f'<div class="ab-card-title">{t("Continue a game")}</div>'
                    f'<div class="ab-card-sub">{t("Your games are saved after every move.")} '
                    f'{t("These are the games played in this browser. On another device, open a game by its full code, from the game’s menu.")}</div>')
            if _confirm_delete(store, games):
                return
            for name, views in groups.items():
                if len(groups) > 1 or name is not None:
                    title = t("Club: {name}", name=name) if name is not None else t("Without a club")
                    st.html(f'<div class="ab-games-group">{escape(title)}</div>')
                _game_buttons(views)


def _game_buttons(views: list) -> None:
    """For each game, a button that continues it and a small one that deletes it."""
    ss = st.session_state
    for view in views:
        with st.container(horizontal=True, key=f"my-game-{view.code}"):
            # The kind as the home page's own icons (one device, online): on a phone the words
            # left no room for the names.
            kind = "\U0001F465" if view.local else "\U0001F310"
            label = t("{code} · {kind} · {names}", code=view.code, kind=kind,
                      names=", ".join(md(n) for n in view.names))
            if st.button(label, key=f"continue-{view.code}", icon=":material/play_arrow:"):
                # Asked for by name: straight back to this browser's seat, also in a
                # session that left the game (_invite_to_the_table).
                ss.left_rooms = [c for c in ss.get("left_rooms", []) if c != view.code]
                st.query_params["room"] = full_code(view.code, view.key)
                st.rerun()
            if st.button(t("Delete"), key=f"forget-{view.code}", type="tertiary", icon=":material/delete:"):
                ss.deleting = view.code
                st.rerun()


def _confirm_delete(store: RoomStore, views: list) -> bool:
    """
    The question before a game is deleted, in place of the list (True while it is asked). A game
    on one device is deleted for good. An online game is the other players' too: it only leaves
    this browser's list, and its link still opens it.
    """
    ss = st.session_state
    view = next((v for v in views if v.code == ss.get("deleting")), None)
    if view is None:
        return False
    names = ", ".join(md(n) for n in view.names)
    with st.container(key="delete-game"):
        if view.local:
            st.warning(t("Delete game {code} ({names})? It cannot be brought back.", code=view.code, names=names))
        else:
            st.warning(t("Remove game {code} ({names}) from this list? The game stays for its players, and its "
                         "link opens it again.", code=view.code, names=names))
        with st.container(horizontal=True, key="delete-game-buttons"):
            yes = st.button(t("Delete") if view.local else t("Remove"), key="delete-yes", type="primary",
                            icon=":material/delete:")
            no = st.button(t("Keep the game"), key="delete-no")
    if yes:
        if view.local:
            try:
                store.discard(view.code, store.resume_local(view.code, view.key))
            except RoomError:
                pass  # gone already
        ss.my_games = [c for c in ss.my_games if c != view.code]
        ss.game_keys.pop(view.code, None)
    if yes or no:
        ss.deleting = None
        st.rerun()
    return True


def _card_header(icon: str, title: str, subtitle: str) -> None:
    st.html(f'<div class="ab-card-icon">{icon}</div><div class="ab-card-title">{escape(title)}</div>'
            f'<div class="ab-card-sub">{escape(subtitle)}</div>')


def _centered():
    return st.columns([1, 1.5, 1])[1]


# ------------------------------------------------------------------ online ----

def _render_online(store: RoomStore) -> None:
    ss = st.session_state
    code, token = ss.room_code, ss.seat_token
    if _device():
        store.own(code, token, _device())  # a seat taken before devices were remembered keeps this browser's secret
    seat = store.seat_of(code, token)
    if seat is None:
        moved = store.exists(code) and store.view(code).local != ss.get("room_local", store.view(code).local)
        if moved and not store.view(code).local:
            # A same-device game moved online (Backlog item 43): the invite offers its free seats.
            notice = t("This game moved online. Take your seat below, and send the link to the others.")
        elif moved:
            notice = t("This game moved to one device. Everyone plays on that screen now.")
        elif store.exists(code):
            notice = t("This game was opened in another tab or device, so this tab no longer controls it.")
        else:
            notice = t("That game is no longer available.")
        _leave_room(notice=notice, keep_link=store.exists(code) and not (moved and store.view(code).local))
        st.rerun()

    view = store.view(code)
    ss.room_local = view.local  # what this page was, to tell a game that moved (above)
    if st.query_params.get("room") != full_code(code, view.key):
        st.query_params["room"] = full_code(code, view.key)  # a page drawn before games had keys
    if _moving(store, view, token):
        _watch_room(code, view.seen, POLL_CALM, None if view.local else token)
        return
    if view.local:
        _render_local_game(store, view, token)
        # In step if the game is open on two devices; often while the computer plays its turn (its
        # steps are made by this page's checks, rooms.py: one every COMPUTER_PACE_SECONDS).
        computer_plays = (view.engine is not None and not view.engine.is_game_over()
                          and view.engine.current in view.computers)
        _watch_room(code, view.seen, POLL_COMPUTER if computer_plays else POLL_IDLE)
        return
    status = chip(t("Online · {code}", code=code), "accent")
    _render_requests(view, seat, token)

    if not view.started:
        def leave_waiting_room() -> None:
            store.leave(code, token)  # frees the seat; the next player takes over if this was the creator
            _leave_room()

        _announce_departures(view, seat)
        render_top_bar(status, leave_waiting_room, t("Leave game"), full_code(code, view.key))
        _render_waiting_room(store, view, seat, token, leave_waiting_room)
        ss.was_waiting = True
    else:
        engine = RoomEngine(get_store, code, token, view.engine, view.version, view.picked, view.rerolled)
        my_turn = not view.engine.is_game_over() and view.engine.current == seat
        # Before the first round it is a turn to throw for who goes first.
        your_turn = t("Your throw!") if view.engine.choosing_first_player else t("Your turn!")
        if ss.get("was_waiting"):
            # The game just started; this browser was on the waiting screen.
            others = [n for i, n in enumerate(view.names) if i != seat]
            joined = t("{name} joined.", name=md(others[0])) if len(others) == 1 else t("Everyone's here.")
            st.toast(f"{joined} {your_turn}" if my_turn else joined, icon="\U0001F3B2")
        elif my_turn and ss.get("was_my_turn") is False:
            st.toast(your_turn, icon="\U0001F3B2")
        ss.was_waiting = False
        ss.was_my_turn = my_turn

        def rematch() -> None:
            try:
                store.rematch(code, token)
            except RoomError:
                pass  # the other player already started the next game

        def react(reaction: str, to: Optional[int]) -> None:
            get_store().react(code, token, reaction, to)

        playing = not view.engine.is_game_over()
        render_game(engine, me=seat, status_html=status, on_play_again=rematch,
                    under_top_bar=lambda: _render_free_seats(view),
                    on_move=(lambda: ss.__setitem__("moving", code)) if playing else None,
                    move_label=t("Continue on this device"),
                    on_leave=_leave_room, leave_label=t("Leave game"), board_note_html=_series_html(view),
                    results_note_html=_club_result_html(view), after_results=lambda: _club_button(view),
                    below_play=lambda: render_reaction_bar(view.names, seat, react),
                    after_play_card=None if view.engine.is_game_over() else
                    lambda: render_chat(code, view.chat, view.names, seat,
                                        lambda text: get_store().say(code, token, text)),
                    full_code=full_code(code, view.key))
        render_events(code, view.events, view.names, seat)

    # Check often only while someone else can change the room: players joining, or another
    # player's turn. On your own turn, or once the game is over, nobody else moves.
    others_can_act = not view.started or not (my_turn or view.engine.is_game_over())
    _watch_room(code, view.seen, POLL_FAST if others_can_act else POLL_CALM, token)


def _moving(store: RoomStore, view, token: str) -> bool:
    """
    The card that moves a game between one device and online play (Backlog item 43), drawn in
    place of the game once the menu asked for it. True while it is drawn.
    """
    ss = st.session_state
    if ss.get("moving") != view.code:
        return False
    if not view.started or view.engine.is_game_over():
        ss.moving = None
        return False

    def cancel() -> None:
        ss.moving = None

    def go(seat: Optional[int]) -> None:
        ss.moving = None
        try:
            if view.local:
                new = store.move_online(view.code, token, seat, device_to_keep())
            else:
                new = store.move_to_device(view.code, token)
        except RoomError as e:
            ss.lobby_notice = error(str(e))
            return
        if new is not None:
            _enter_room(view.code, new)
            ss.room_local = not view.local
        else:  # nobody on this device: the invite shows the seats to take, and the link
            _leave_room(keep_link=True, info=t("The game is online now. Each player opens its link and taps "
                                               "their name. The link is in the address bar, and its full code is {full}.",
                                               full=full_code(view.code, view.key)))

    _, mid, _ = st.columns([0.4, 10, 0.4])
    with mid:
        with st.container(border=True, key="card-move"):
            if view.local:
                _card_header("\U0001F310", t("Continue online"),
                             t("Each player continues on their own device, from where the game is now. "
                               "Who plays on this device?"))
                with st.container(horizontal=True, key="move-seats"):
                    for i, name in enumerate(view.names):
                        st.button(md(name), key=f"move-seat-{i}", icon=":material/person:", type="primary",
                                  on_click=go, args=(i,))
                st.button(t("Nobody: everyone uses their own device"), key="move-seat-none", type="secondary",
                          icon=":material/devices:", on_click=go, args=(None,))
            else:
                _card_header("\U0001F465", t("Continue on this device"),
                             t("The game continues on this screen, with everyone taking turns here. The other "
                               "players' pages leave the game."))
                st.button(t("Move the game here"), key="move-here", type="primary", icon=":material/check:",
                          on_click=go, args=(None,), use_container_width=True)
            st.button(t("Cancel"), key="move-cancel", type="tertiary", icon=":material/close:", on_click=cancel)
    return True


def _render_free_seats(view) -> None:
    """While seats of a game moved online wait for their players (Backlog item 43): who, and the link."""
    if not view.free:
        return
    names = ", ".join(view.names[i] for i in view.free)  # escaped below, as HTML
    with st.container(border=True, key="card-free-seats"):
        st.html(f'<div class="ab-card-title">{escape(t("Waiting for players to take their seats"))}</div>'
                f'<div class="ab-card-sub">{escape(t("{names}: open this link and tap your name.", names=names))}</div>')
        link, _ = _invite_link(full_code(view.code, view.key))
        st.code(link or full_code(view.code, view.key), language=None, wrap_lines=True)


def _render_requests(view, seat: int, token: str) -> None:
    """
    Devices asking to be let in to a seat (Backlog item 37), at the top of the page: one for this
    player's own seat always, one for another player's once that player's device is not here.
    """
    ss = st.session_state
    code = view.code
    requests = requests_for(view.asks, view.names, seat)
    told = ss.get("requests_told") or []
    for request in requests:
        if request["seat"] not in told:
            st.toast(md(request["title"]), icon=":material/person_alert:")
    ss.requests_told = [r["seat"] for r in requests]

    def answer(asked_seat: int, let_in: bool) -> None:
        try:
            get_store().answer(code, token, asked_seat, let_in)
        except RoomError:
            pass  # answered meanwhile, or the request lapsed: the page shows what is

    for request in requests:
        with st.container(border=True, key=f"card-ask-{request['seat']}"):
            st.html(f'<div class="ab-ask"><b>{escape(request["title"])}</b>{escape(request["text"])}</div>')
            with st.container(horizontal=True):
                st.button(t("Let in"), key=f"ask-yes-{request['seat']}", type="primary", icon=":material/check:",
                          on_click=answer, args=(request["seat"], True))
                st.button(t("Refuse"), key=f"ask-no-{request['seat']}", icon=":material/block:",
                          on_click=answer, args=(request["seat"], False))


def _render_local_game(store: RoomStore, view, token: str) -> None:
    """A same-device game. It is saved like an online game, so leaving it keeps it."""
    code = view.code

    def rematch() -> None:
        try:
            store.rematch(code, token)
        except RoomError:
            pass  # already restarted (the game is open on another device too)

    def leave() -> None:
        unfinished = not view.engine.is_game_over()
        _leave_room(info=t("Game {code} is saved. Continue it from this page in this browser, or enter its full "
                           "code {full} on another device.", code=code, full=full_code(code, view.key))
                    if unfinished else None)

    render_game(RoomEngine(get_store, code, token, view.engine, view.version, view.picked, view.rerolled,
                           view.computers, view.computer_level),
                me=None,
                status_html=chip(t("Same device · {code}", code=code)), on_play_again=rematch,
                on_move=(lambda: st.session_state.__setitem__("moving", code))
                if not view.engine.is_game_over() and not view.computers else None,
                move_label=t("Continue online"),
                # The game is kept either way; while it is unfinished the menu says so (Backlog item 42).
                on_leave=leave, leave_label=t("Leave game") if view.engine.is_game_over() else t("Save and leave"),
                board_note_html=_series_html(view), results_note_html=_club_result_html(view), after_results=lambda: _club_button(view),
                full_code=full_code(code, view.key))
    render_events(code, view.events, view.names, None)  # fireworks and sparkles; no reactions here


def _series_html(view) -> str:
    """The running score at this table, under the scoreboard, once a game here has finished."""
    if not view.results:
        return ""
    wins, draws = view.series()
    order = sorted(range(len(view.names)), key=lambda i: (-wins[i], i))
    leader = order[0] if wins[order[0]] > 0 and (len(order) == 1 or wins[order[0]] > wins[order[1]]) else None
    people = " · ".join(f'{"&#128081; " if i == leader else ""}{escape(view.names[i])} <b>{wins[i]}</b>'
                        for i in order)
    games = len(view.results)
    head = t("Games at this table: {n}", n=games)
    tail = f' · {t("draws: {n}", n=draws)}' if draws else ""
    club = f'<span class="ab-series-club">&#127942; {t("club game")}</span>' if view.club else ""
    return f'<div class="ab-series"><span class="ab-series-head">{head}</span> {people}{tail}{club}</div>'


def _club_result_html(view) -> str:
    """On the results screen of a club game: how the ratings moved (once the game is recorded)."""
    if not view.club or not (view.engine is not None and view.engine.is_game_over()):
        return ""
    game = get_clubs().game(view.club, view.code, view.games_played)
    if game is None:
        return ""
    rows = [f'<span>{escape(p["name"])} <b>{round(p["rating"])}</b> {_change_html(p["change"])}</span>'
            for p in sorted(game["players"], key=lambda p: -p["score"])]
    return (f'<div class="ab-club-result"><div>{t("Club rating · {name}", name=escape(game["club"]))}</div>'
            f'{"".join(rows)}</div>')


def _club_button(view) -> None:
    """On the results screen of a club game: a way to the club's table."""
    if not view.club:
        return
    if st.button(t("Club table"), key="results-club", icon=":material/leaderboard:", use_container_width=True):
        _leave_room()
        st.query_params["club"] = view.club
        st.rerun()


def _change_html(change: float) -> str:
    n = round(change)
    if n > 0:
        return f'<span class="ab-up">&#9650;{n}</span>'
    if n < 0:
        return f'<span class="ab-down">&#9660;{-n}</span>'
    return '<span class="ab-same">=</span>'


def _watch_room(code: str, seen, every: float, token: Optional[str] = None) -> None:
    """
    Re-draw the page as soon as the shared room changes, or the player whose turn it is picks
    other dice (`seen` is RoomView.seen), checking every `every` seconds. With an online
    seat's `token`, each check also tells the room that this seat's device is here.
    """
    {POLL_FAST: _watch_fast, POLL_CALM: _watch_calm, POLL_IDLE: _watch_idle,
     POLL_COMPUTER: _watch_computer}[every](code, tuple(seen), token)


def _check_room(code: str, seen, token: Optional[str] = None) -> None:
    if get_store().seen(code, token) != seen:
        st.rerun()


@st.fragment(run_every=POLL_FAST)
def _watch_fast(code: str, seen, token: Optional[str] = None) -> None:
    _check_room(code, seen, token)


@st.fragment(run_every=POLL_CALM)
def _watch_calm(code: str, seen, token: Optional[str] = None) -> None:
    _check_room(code, seen, token)


@st.fragment(run_every=POLL_IDLE)
def _watch_idle(code: str, seen, token: Optional[str] = None) -> None:
    _check_room(code, seen, token)


@st.fragment(run_every=POLL_COMPUTER)
def _watch_computer(code: str, seen, token: Optional[str] = None) -> None:
    _check_room(code, seen, token)


@st.fragment(run_every=POLL_ASK)
def _watch_request(code: str, key: str, seat: int, ticket: str) -> None:
    """A browser that asked to be let in to a seat: take the seat once someone let it in."""
    ss = st.session_state
    try:
        status, token = get_store().asked(code, seat, key, ticket, device_to_keep())
    except RoomError:
        status, token = "gone", None
    if status == "waiting":
        return
    ss.asking = None
    if status == "in":
        _enter_room(code, token)
    else:
        ss.lobby_notice = (t("The request was refused.") if status == "refused" else
                           t("The request is no longer there. Ask again."))
    st.rerun()


def _announce_departures(view, seat: int) -> None:
    """In the waiting room: say who left since this page was last drawn, and who is the creator now."""
    ss = st.session_state
    before = ss.get("waiting_names")
    ss.waiting_names = list(view.names)
    if not before:
        return
    gone = [n for n in before if n not in view.names]
    if not gone:
        return
    message = t("{names} left.", names=", ".join(md(n) for n in gone))
    if seat == 0 and before[0] != view.names[0]:
        message += t(" You're the host now.")
    st.toast(message, icon="\U0001F44B")


def _render_waiting_room(store: RoomStore, view, seat: int, token: str, leave) -> None:
    code = view.code
    joined, capacity = len(view.names), view.capacity
    missing = capacity - joined
    host = view.names[0]
    with _centered():
        with st.container(border=True, key="card-wait"):
            if seat == 0:
                title = t("Invite a friend") if capacity == 2 else t("Invite your friends")
                sub = (t("Send them this link. The game starts as soon as they join.") if capacity == 2 else
                       t("Send them this link. The game starts when all {n} players have joined.", n=capacity))
                _card_header("\u2709\ufe0f", title, sub)
            else:
                _card_header("\u2705", t("You're in!"),
                             t("The game starts when all {capacity} players have joined, or when {host} starts it. "
                               "You can invite people with this link too.", capacity=capacity, host=host))
            link, same_network_only = _invite_link(full_code(code, view.key))
            if link:
                st.code(link, language=None, wrap_lines=True)
                if same_network_only:
                    st.caption(t("This link works for devices on the same Wi-Fi. To play over the internet, deploy the app "
                                 "(see DEPLOYMENT_GUIDE.md)."))
            seats = "".join(f'<span class="in">{escape(n)}</span>' for n in view.names)
            seats += f'<span>{t("Waiting…")}</span>' * missing
            waiting = (t("Waiting for your friend to join…") if capacity == 2 else
                       t("{joined} of {capacity} players are here. Waiting for {missing} more…",
                         joined=joined, capacity=capacity, missing=missing))
            # The full code: the code alone opens nothing (Backlog item 31). Its key part is smaller.
            st.html(f'<div class="ab-or">{t("or share the game code")}</div><div class="ab-code">'
                    + "".join(f"<span>{escape(c)}</span>" for c in code) + "</div>"
                    + '<div class="ab-code ab-code-key">' + "".join(f"<span>{escape(c)}</span>" for c in view.key)
                    + "</div>"
                    + (f'<div class="ab-seats">{seats}</div>' if capacity > 2 else "")
                    + f'<div class="ab-wait"><i></i>{waiting}</div>')
            if seat == 0 and capacity > 2 and joined >= 2:
                if st.button(t("Start now with {players}", players=players_count(joined)), key="big-start-now",
                             type="primary", icon=":material/play_arrow:", use_container_width=True):
                    try:
                        store.start_now(code, token)
                    except RoomError as e:
                        st.error(error(str(e)))
                    else:
                        st.rerun()
            # Leaving gives up the seat. "Cancel" when the creator is alone: the game is closed.
            if st.button(t("Cancel") if joined == 1 else t("Leave"), key="wait-cancel", type="tertiary",
                         icon=":material/close:", use_container_width=True):
                leave()
                st.rerun()


def _render_invite(store: RoomStore, code: str, key: str) -> None:
    """Join (or rejoin) the game named in the invite link: its code and its key."""
    _language_row("lang-invite")
    st.html(f'<div class="ab-hero" style="margin-bottom:1.2rem">{brand_html(44)}</div>')
    with _centered():
        # A tab whose seat was taken over keeps the link, so it lands here: tell it why.
        _show_lobby_notice()
        with st.container(border=True, key="card-invite"):
            if not key:
                # A code alone (an old link, or a code typed into the address): it opens nothing, and
                # the page says the same whether or not there is such a game.
                _card_header("\U0001F512", t("This link is not complete"),
                             t("A game opens only with its full link or code, such as Q47CH-8XJ4PN2R. "
                               "Ask a player of the game to send it again."))
                _home_button(t("Go to start"), primary=True)
            elif not store.opens(code, key):
                _card_header("\U0001F50D", t("Game not found"),
                             t("Game {code} has ended, or it is no longer kept. You can start a new one.", code=code))
                _home_button(t("Go to start"), primary=True)
            elif store.view(code).local:
                # A saved same-device game (after a reload, or opened by its full code): carry on at once.
                _enter_room(code, store.resume_local(code, key))
                st.rerun()
            else:
                _invite_to_the_table(store, store.view(code), key)


def _invite_to_the_table(store: RoomStore, view, key: str) -> None:
    """
    The invite of an online game. A seat belongs to the device that took it (Backlog item 37), so
    this browser goes back to its own seat, joins as someone new, or asks for another's seat.
    """
    ss = st.session_state
    code = view.code
    # A session that left or lost its seat here does not go straight back: a tab that was just
    # told its seat went to another tab would take it again, and the two would take it in turns.
    left = code in ss.get("left_rooms", [])
    if _device() is None and view.started and any(view.held) and not left:
        # A session's first moment: the browser has not said which it is yet. If it holds a
        # seat here, the game opens by itself, so the invite is not shown in between.
        _card_header("\U0001F3B2", t(" vs ").join(view.names), t("Opening the game…"))
        st.html(f'<div class="ab-wait"><i></i>{t("Waiting…")}</div>')
        device_wait()
        return
    device = device_to_keep()
    mine = store.device_seat(code, key, device)  # the seat this browser holds, if any

    def come_back() -> None:
        try:
            token = store.reclaim(code, mine, key, device)
        except RoomError as e:
            st.error(error(str(e)))
        else:
            _enter_room(code, token)
            st.rerun()

    if mine is not None and view.started and not left:
        come_back()  # after a reload or a dropped session: straight back to the seat
    if _waiting_to_be_let_in(view, key):
        return
    if view.started and view.free:
        # A game moved online from one device (Backlog item 43): its free seats go to whoever has the link.
        _card_header("\U0001F3B2", t(" vs ").join(view.names), t("This game moved online. Which player are you?"))
        if mine is not None:
            if st.button(t("Continue as {name}", name=md(view.names[mine])), key="come-back", type="primary",
                         icon=":material/login:", use_container_width=True):
                come_back()
        with st.container(horizontal=True, key="take-row"):
            for i in view.free:
                if st.button(md(view.names[i]), key=f"take-{i}", type="primary", icon=":material/login:"):
                    try:
                        token = store.reclaim(code, i, key, device)
                    except RoomError as e:
                        st.error(error(str(e)))
                    else:
                        _enter_room(code, token)
                        st.rerun()
        others = [i for i in range(len(view.names)) if i not in view.free and i != mine]
        if others:
            _ask_for_a_seat(store, view, key, device, others, t("Are you one of the players? Ask to come back as:"))
        _home_button(t("Start your own game instead"))
        return
    if not view.started:
        _join_form(store, view, key, device)
        rejoin_text = t("Already joined on another device? Ask to come back as:")
    else:
        _card_header("\U0001F3B2", t(" vs ").join(view.names), t("This game is full and already playing."))
        rejoin_text = t("Are you one of the players? Ask to come back as:")
    if mine is not None:
        st.caption(t("This browser holds a seat in this game:"))
        if st.button(t("Continue as {name}", name=md(view.names[mine])), key="come-back", type="primary",
                     icon=":material/login:", use_container_width=True):
            come_back()
    others = [i for i in range(len(view.names)) if i != mine]
    if others:
        _ask_for_a_seat(store, view, key, device, others, rejoin_text)
    _home_button(t("Start your own game instead"))


def _waiting_to_be_let_in(view, key: str) -> bool:
    """The wait of a browser that asked for a seat, if this one did (drawn in place of the invite)."""
    ss = st.session_state
    asking = ss.get("asking")
    if asking and (asking["code"] != view.code or asking["seat"] >= len(view.names)):
        asking = ss.asking = None
    if not asking:
        return False
    _card_header("⏳", t("Asked to come back as {name}", name=view.names[asking["seat"]]),
                 t("Waiting to be let in. If the game is open on the device that holds this seat, "
                   "confirm it there. Otherwise another player is asked in a few seconds."))
    st.html(f'<div class="ab-wait"><i></i>{t("Waiting…")}</div>')
    if st.button(t("Cancel"), key="ask-cancel", type="tertiary", icon=":material/close:",
                 use_container_width=True):
        ss.asking = None
        st.rerun()
    _watch_request(view.code, key, asking["seat"], asking["ticket"])
    return True


def _join_form(store: RoomStore, view, key: str, device: Optional[str]) -> None:
    """A name and "Join game", while the game still has a free seat."""
    code = view.code
    if view.capacity == 2:
        sub = t("Enter your name to join. The game starts right away.")
    else:
        sub = t("A game for {n} players; {k} joined so far: {names}. Enter your name to join.",
                n=view.capacity, k=len(view.names), names=", ".join(view.names))
    _card_header("\U0001F3B2", t("{host} invited you to play", host=view.names[0]), sub)
    # A club game: offer the club's players who are not seated yet.
    seated = {member_key(n) for n in view.names}
    known = [n for n in (get_clubs().member_names(view.club) if view.club else [])
             if member_key(n) not in seated]
    me = get_clubs().me(view.club, _device()) if view.club else None  # a signed-in member (Backlog item 46)
    with st.form("join_game", border=False):
        name = _name_field(t("Your name"), "join_name", known, me)
        if st.form_submit_button(t("Join game"), type="primary", icon=":material/login:",
                                 use_container_width=True):
            try:
                token = store.join(code, name.strip() or t("Player {i}", i=len(view.names) + 1), key, device)
            except RoomError as e:
                st.error(error(str(e)))
            else:
                _enter_room(code, token)
                st.rerun()


def _ask_for_a_seat(store: RoomStore, view, key: str, device: Optional[str], seats: List[int], label: str) -> None:
    """The players' names as buttons: another device asks to be let in to a seat, it never takes one."""
    st.caption(label, help=t(
        "A seat belongs to the device that took it. From another device you are let in by your own "
        "device, if the game is open there, and otherwise by another player."))
    with st.container(horizontal=True, key="rejoin-row"):
        for i in seats:
            if st.button(md(view.names[i]), key=f"rejoin-{i}", icon=":material/person:"):
                try:
                    ticket = store.ask(view.code, i, key, device)
                except RoomError as e:
                    st.error(error(str(e)))
                else:
                    st.session_state.asking = {"code": view.code, "seat": i, "ticket": ticket}
                    st.rerun()


def _home_button(label: str, primary: bool = False) -> None:
    if st.button(label, key="go-home", type="primary" if primary else "tertiary", use_container_width=primary,
                 icon=":material/home:" if primary else ":material/arrow_back:"):
        if "room" in st.query_params:
            del st.query_params["room"]
        st.rerun()


def _enter_room(code: str, token: str) -> None:
    ss = st.session_state
    ss.room_code = code
    ss.seat_token = token
    ss.was_my_turn = None
    ss.was_waiting = False
    ss.waiting_names = None
    ss.asking = None
    ss.left_rooms = [c for c in ss.get("left_rooms", []) if c != code]
    reset_turn_selection()
    forget_action_error()
    # The game's full code goes in the URL (never the seat's token): the link to share with the
    # players, which also brings the game back after a reload or a dropped session.
    st.query_params["room"] = full_code(code, get_store().view(code).key)
    ss.my_games = ([code] + [c for c in ss.get("my_games", []) if c != code])[:MY_GAMES_KEPT]
    ss.setdefault("game_keys", {})[code] = get_store().view(code).key


def _leave_room(notice: str = None, keep_link: bool = False, info: str = None) -> None:
    ss = st.session_state
    if ss.room_code:  # no going straight back to a seat this session left or lost (_render_invite)
        ss.left_rooms = ([ss.room_code] + [c for c in ss.get("left_rooms", []) if c != ss.room_code])[:20]
    ss.room_code = None
    ss.seat_token = None
    ss.lobby_notice = notice
    ss.lobby_info = info
    reset_turn_selection()
    forget_action_error()
    if not keep_link and "room" in st.query_params:
        del st.query_params["room"]


def _invite_link(code: str, param: str = "room"):
    """Returns (link or None, True if the link only works on the local network). `param`: room or club."""
    try:
        parts = urlsplit(st.context.url)
    except Exception:
        return None, False
    if not parts.scheme or not parts.netloc:
        return None, False

    netloc = parts.netloc
    same_network_only = False
    if parts.hostname in ("localhost", "127.0.0.1", "0.0.0.0"):
        ip = _local_ip()
        if ip is None:
            return None, False
        netloc = f"{ip}:{parts.port}" if parts.port else ip
        same_network_only = True
    path = parts.path if parts.path.endswith("/") else parts.path + "/"
    return f"{parts.scheme}://{netloc}{path}?{param}={code}", same_network_only


def _local_ip():
    """This machine's address on the local network, if it can be determined."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))  # no packet is sent; this only picks the route
            return s.getsockname()[0]
        finally:
            s.close()
    except Exception:
        return None


if __name__ == "__main__":
    main()
