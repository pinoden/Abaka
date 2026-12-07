# Playing Abaka online (2 to 5 players)

Each player uses their own browser. Every throw, roll, reroll and move shows up
on the other players' screens within about a second. No accounts are needed.

## How to play

1. The **creator** opens the app, picks the number of **Players** (2-5) in the
   **Online** card, enters a name and clicks **Create game**.
2. The app shows an invite link and the game's full code, such as
   `K7M2Q-8XJ4PN2R`. Send the link to your friends.
3. Each friend opens the link, enters a name and clicks **Join game**.
   The game starts by itself once everyone has joined. In a game for 3-5
   players, the creator can also press **Start now** once at least one friend
   has joined.
4. Before the first round, each player throws all five dice on their own
   screen. The lowest total goes first; players who tie throw again. Play then
   goes round in the order the players joined.

Without the link, a friend can open the app, type the full code under
**Open game** on the home page and join from there. The short code alone (the
five characters before the dash, shown at the top of the game) opens nothing:
it only names the game.

During the game, players can send each other reactions and write in the game's
chat, which is deleted when the game ends.

When a game ends, anyone can click **Play again**. The next game opens with a
new starting throw.

## If you refresh the page or switch devices

A seat belongs to the phone or browser that took it.

- **The same device** (after a refresh, a locked phone, a closed tab): open
  the invite link again, or pick the game under **Continue a game** on the home
  page. You are back in your seat without being asked anything.
- **Another device:** open the invite link there and tap your name. This asks
  to be let in. The request appears on your first device if the game is still
  open there. If that device has been away for 20 seconds (a dead battery, a
  lost phone), the other players are asked instead.
- A private window, or a browser that keeps no site data, counts as another
  device after every refresh.

## Where the app has to run

All players must use the **same running copy of the app**, because the game
lives on that server.

| Setup | How | Who can join |
|---|---|---|
| Hosted | Deploy to Streamlit Community Cloud (see `DEPLOYMENT_GUIDE.md`) | Anyone with the link |
| Home network | `streamlit run abaka_ui.py` on one computer | Anyone on the same Wi-Fi, using the invite link the app shows |

Every game is saved after every move: in the database, if the app has one (the
live app does; see `DEPLOYMENT_GUIDE.md`), and on the server's disk. It
survives a page refresh, an update of the app and a restart. Games nobody has
played for 30 days are deleted. Without a database, on Streamlit Community
Cloud a reboot from the dashboard or the app going to sleep may start from an
empty disk, and saved games would be lost then.
