"""
This browser's secret, which holds its seats in online games (Backlog item 37; rooms.py keeps
its hash per seat). The browser keeps it, and tells the server at the start of every session.

Streamlit gives a page's script no cookie to set, and on Streamlit Cloud the app never receives
a cookie the page sets itself (Cloud passes only its own; found on the live app, PR #80). So on
Streamlit 1.67 a small component keeps the secret in the browser's local storage and sends it
over the page's own connection, as a widget's value: the server knows it a moment after the
session's first run. Streamlit 1.48 (local runs) has no such components;
there the secret is a cookie, which a local server does receive.

The same component brings the games this browser played (Backlog item 42): their full codes,
kept in local storage next to the secret, so "Continue a game" on the home page still lists
them after the tab was closed. A second small component writes the list when it changes.
On Streamlit 1.48 the list lasts the session only, as before.

And the clubs this browser opened (a tester, 2026-12-14: "reloaded the page, our club is gone"):
their codes, kept and written the same way.
"""

import hashlib
from typing import List, Optional

import streamlit as st

from abaka.rooms import is_device, new_device

STORAGE_NAME = "abaka_device"     # the name in the browser's local storage, and of the cookie on 1.48
GAMES_NAME = "abaka_games"        # the browser's games: their full codes, newest first (Backlog item 42)
CLUBS_NAME = "abaka_clubs"        # the clubs this browser opened: their codes, newest first
CLUBS_KEPT = 6
GAMES_KEPT = 10                   # at most this many come back from the browser
COOKIE_RUNS = 3                   # 1.48: a session writes the cookie on this many of its first runs
GIVE_UP_AFTER = 3                 # checks of a page waiting for the browser's answer (device_wait)

# Runs in the page. The secret it finds is checked here and again on the server (is_device);
# what it stores is the server's own offer, made of letters, digits, - and _ only.
_JS = """
export default function(component) {
  const { setStateValue, data } = component;
  let secret = null;
  try { secret = window.localStorage.getItem(data.name); } catch (e) {}
  if (!/^[A-Za-z0-9_-]{16,128}$/.test(secret || '')) {
    secret = data.offer;
    try { window.localStorage.setItem(data.name, secret); } catch (e) {}
  }
  let games = [];
  try {
    const kept = JSON.parse(window.localStorage.getItem(data.games) || '[]');
    if (Array.isArray(kept)) games = kept.filter(g => typeof g === 'string' && /^[A-Z0-9-]{1,20}$/.test(g)).slice(0, 10);
  } catch (e) {}
  let clubs = [];
  try {
    const kept = JSON.parse(window.localStorage.getItem(data.clubs) || '[]');
    if (Array.isArray(kept)) clubs = kept.filter(c => typeof c === 'string' && /^[A-Z0-9]{6}$/.test(c)).slice(0, 6);
  } catch (e) {}
  setStateValue('clubs', clubs);
  setStateValue('games', games);  // sent with the secret, in the same run
  setStateValue('device', secret);
}
"""

# Writes the list it is given. Mounted under a key made from the list, so a new list is a new
# mount, and a mount runs this once.
_WRITE_JS = """
export default function(component) {
  try { window.localStorage.setItem(component.data.name, JSON.stringify(component.data.games)); } catch (e) {}
}
"""

try:
    _keeper = st.components.v2.component("abaka_device", js=_JS)
    _games_writer = st.components.v2.component("abaka_games", js=_WRITE_JS)
except AttributeError:  # Streamlit 1.48
    _keeper = _games_writer = None


def _nothing() -> None:
    """The component's value needs a callback to be sent; the run it causes is all that is wanted."""


def keep_device() -> None:
    """
    Call at the start of every run. Until the browser's secret is known it asks the browser for
    it, offering a new one to keep if it has none. Takes no room on the page (style.py).
    """
    ss = st.session_state
    if _keeper is None:
        _keep_in_a_cookie()
        return
    if ss.get("device"):
        return
    ss.setdefault("device_offer", new_device())
    _ask_the_browser()


@st.fragment
def _ask_the_browser() -> None:
    """
    In a fragment, so the browser's answer runs only this again. As a plain element its answer
    would start a new run of the whole page, and Streamlit cuts short the run in progress for
    that: if that run was handling a click (someone quick on "Start game" just after the page
    appeared), the click was lost. A fragment's run waits for the page's run to end. Seen on
    the live app, in the website check, after PR #82.
    """
    ss = st.session_state
    with st.container(key="device-keeper"):
        result = _keeper(key="device-secret",
                         data={"offer": ss.device_offer, "name": STORAGE_NAME, "games": GAMES_NAME,
                               "clubs": CLUBS_NAME},
                         on_device_change=_nothing, on_games_change=_nothing, on_clubs_change=_nothing)
    kept = getattr(result, "device", None)
    if is_device(kept):
        games = getattr(result, "games", None)
        ss.browser_games = [g for g in games if isinstance(g, str)][:GAMES_KEPT] if isinstance(games, list) else []
        clubs = getattr(result, "clubs", None)
        ss.browser_clubs = [c for c in clubs if isinstance(c, str)][:CLUBS_KEPT] if isinstance(clubs, list) else []
        ss.device = kept
        if ss.pop("device_awaited", False):
            st.rerun()  # a page is waiting to know which browser this is (device_wait)
        if (ss.browser_games or ss.browser_clubs) and ss.get("on_home"):
            st.rerun()  # the home page drew its games and clubs before the browser said which it has
        if ss.get("on_club"):
            st.rerun()  # a club's page: the next run writes the club to the browser (abaka_ui.main)


def _keep_in_a_cookie() -> None:
    """Streamlit 1.48: the secret from the browser's cookie, known at once; a new one is written by the page."""
    ss = st.session_state
    if not ss.get("device"):
        try:
            kept = st.context.cookies.get(STORAGE_NAME, "")
        except Exception:  # noqa: BLE001 - no browser behind this run
            kept = ""
        ss.device = kept if is_device(kept) else new_device()
        ss.device_cookie_runs = 0 if kept == ss.device else COOKIE_RUNS
    if ss.get("device_cookie_runs", 0) > 0:  # more than once: a run can be cut short before the page drew it
        ss.device_cookie_runs -= 1
        import streamlit.components.v1 as components  # a frame of the page's own origin
        with st.container(key="device-keeper"):
            components.html("<script>document.cookie = '%s=%s; path=/; max-age=31536000; SameSite=Lax';</script>"
                            % (STORAGE_NAME, ss.device), height=0)


def browser_games() -> Optional[List[str]]:
    """
    Once per session: the full codes this browser kept (newest first), as typed by nobody but
    unchecked all the same; None while the browser has not answered, and on Streamlit 1.48.
    """
    return st.session_state.pop("browser_games", None)


def remember_games(full_codes: List[str]) -> None:
    """
    Keep these games in the browser for the next visit. Only once the browser has said which it
    had (or a session's first moment would write an empty list over them). Takes no room on the page.
    """
    ss = st.session_state
    if _games_writer is None or not ss.get("device"):
        return
    full_codes = list(full_codes)[:GAMES_KEPT]
    # Drawn on every run, under the same key while the list is the same (no new mount, nothing
    # written again), so a run cut short before the page got it cannot lose a write.
    with st.container(key="games-keeper"):
        _games_writer(key="games-" + hashlib.sha256("|".join(full_codes).encode()).hexdigest()[:16],
                      data={"name": GAMES_NAME, "games": full_codes})


def browser_clubs() -> Optional[List[str]]:
    """Once per session: the club codes this browser kept (newest first), unchecked; None as browser_games."""
    return st.session_state.pop("browser_clubs", None)


def remember_clubs(codes: List[str]) -> None:
    """Keep these clubs in the browser for the next visit, as remember_games keeps the games."""
    ss = st.session_state
    if _games_writer is None or not ss.get("device"):
        return
    codes = list(codes)[:CLUBS_KEPT]
    with st.container(key="clubs-keeper"):
        _games_writer(key="clubs-" + hashlib.sha256("|".join(codes).encode()).hexdigest()[:16],
                      data={"name": CLUBS_NAME, "games": codes})


def device() -> Optional[str]:
    """This browser's secret, or None in a session's first moment, before the browser has said."""
    return st.session_state.get("device")


def device_to_keep() -> str:
    """The secret to take a seat or ask for one with: the browser's, or the one it was offered to keep."""
    ss = st.session_state
    return ss.get("device") or ss.setdefault("device_offer", new_device())


@st.fragment(run_every=1.0)
def device_wait() -> None:
    """
    On a page that waits for the browser's secret: the browser's answer redraws the page by
    itself; if none comes (GIVE_UP_AFTER checks), go on with the offered secret, as a new browser.
    """
    ss = st.session_state
    if ss.get("device"):
        st.rerun()
    ss.device_awaited = True
    ss.device_waits = ss.get("device_waits", 0) + 1
    if ss.device_waits >= GIVE_UP_AFTER:
        ss.device = ss.setdefault("device_offer", new_device())
        st.rerun()
