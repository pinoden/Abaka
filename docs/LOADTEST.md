# Load-test baseline

One row per release, from `tools/loadtest.py --baseline --record docs/LOADTEST.md`:
100 simulated pages polling their game every second (the most a page polls: while
watching another player's turn online), 200 saved games, measured for 20 s after 5 s
of warm-up. The server runs the app as it is in the repository, saving to a
temporary folder only.

- **Pages:** simulated browser tabs and how often each polls.
- **CPU %:** the server process's CPU over the window (100% = one core).
- **Polls/s offered / answered:** answered below offered means the server fell behind.
- **Poll p50 / p95 ms:** time from a poll's request to its finished run.
- **CPU ms per poll:** server CPU spent per answered poll.
- **Page run ms:** a full page run when a tab opens its game (median).
- **RSS MB:** the server's memory at the end.

Compare rows only from the same machine and versions: the tool does that when it
records a row, and says if the new one is more than 25% worse.

| Date | Commit | Machine | Python / Streamlit | Pages | Rooms | CPU % | Polls/s offered / answered | Poll p50 / p95 ms | CPU ms per poll | Page run ms | RSS MB | Options |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-11-19 | 996d5f5 | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 31 | 100 / 97 | 8.2 / 21.3 | 3.2 | 76.9 | 50 | - |
| 2026-11-19 | 555b807+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 30 | 100 / 97 | 7.1 / 15.4 | 3.1 | 77.2 | 51 | - |
| 2026-11-19 | 000c752+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 30 | 100 / 98 | 7.0 / 16.3 | 3.0 | 76.0 | 51 | - |
| 2026-11-19 | 095042a+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 30 | 100 / 98 | 7.5 / 17.4 | 3.1 | 77.8 | 51 | - |
| 2026-11-19 | 460b14c+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 29 | 100 / 98 | 7.2 / 17.2 | 3.0 | 76.5 | 51 | - |
| 2026-11-19 | c106f92+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 25 | 100 / 99 | 6.1 / 15.5 | 2.5 | 77.5 | 52 | - |
| 2026-11-19 | 304ecd4+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 28 | 100 / 99 | 7.7 / 20.7 | 2.9 | 77.3 | 59 | - |
| 2026-11-19 | 29d653e+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 25 | 100 / 100 | 6.8 / 29.7 | 2.5 | 80.5 | 49 | - |
| 2026-11-19 | 69d2f9e+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 33 | 100 / 98 | 8.6 / 19.8 | 3.4 | 76.1 | 62 | - |
| 2026-11-19 | d817d25+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 34 | 100 / 97 | 8.9 / 18.6 | 3.5 | 79.4 | 52 | - |
| 2026-11-20 | a892cec+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 25 | 100 / 93 | 6.9 / 24.9 | 2.7 | 94.3 | 29 | - |
| 2026-11-20 | fc63c90+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 26 | 100 / 97 | 7.1 / 19.4 | 2.6 | 78.1 | 27 | - |
| 2026-11-20 | 42fe29b+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 29 | 100 / 97 | 7.6 / 20.8 | 3.0 | 86.2 | 51 | - |
| 2026-11-21 | 8a58a5c+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 28 | 100 / 97 | 7.6 / 20.7 | 2.9 | 80.6 | 45 | - |
| 2026-11-21 | accb957 | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 24 | 100 / 96 | 6.3 / 15.8 | 2.5 | 78.6 | 43 | - |
| 2026-11-21 | c7af67c | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 33 | 100 / 97 | 8.5 / 18.8 | 3.4 | 77.2 | 52 | - |
| 2026-11-21 | f87843a+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 34 | 100 / 98 | 8.8 / 18.0 | 3.5 | 75.7 | 67 | - |
| 2026-11-24 | 23744b0+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 29 | 100 / 96 | 7.4 / 17.0 | 3.0 | 88.6 | 70 | - |
| 2026-11-26 | 70bbef4+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 29 | 100 / 95 | 7.2 / 18.5 | 3.0 | 90.8 | 70 | - |
| 2026-11-26 | 68a1285+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 26 | 100 / 93 | 6.8 / 17.8 | 2.8 | 97.2 | 55 | - |
| 2026-11-26 | 3c17a56 | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 31 | 100 / 96 | 7.8 / 19.1 | 3.2 | 83.6 | 56 | - |
| 2026-11-27 | 91405d4+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 31 | 100 / 93 | 8.6 / 61.5 | 3.3 | 98.2 | 47 | - |
| 2026-11-27 | 21be259+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 24 | 100 / 87 | 6.9 / 37.7 | 2.8 | 106.7 | 48 | - |
| 2026-11-27 | 09cfa87+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 29 | 100 / 95 | 7.3 / 18.0 | 3.0 | 92.3 | 71 | - |
| 2026-11-27 | 1347081+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 29 | 100 / 94 | 7.3 / 18.5 | 3.0 | 94.9 | 73 | - |
| 2026-11-27 | 694bc51+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 28 | 100 / 94 | 7.1 / 17.6 | 3.0 | 93.4 | 57 | - |
| 2026-11-29 | d96fe9d+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 28 | 100 / 84 | 8.4 / 868.0 | 3.3 | 104.7 | 13 | - |
| 2026-12-05 | 6de91fb+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 25 | 100 / 95 | 5.6 / 13.4 | 2.7 | 92.9 | 68 | - |
| 2026-12-07 | 59242bc+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 28 | 100 / 96 | 6.1 / 13.8 | 2.9 | 89.0 | 57 | - |
| 2026-12-07 | a7224ae+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 29 | 100 / 97 | 6.3 / 13.9 | 3.0 | 87.3 | 58 | - |
| 2026-12-07 | affa019+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 29 | 100 / 96 | 6.2 / 13.6 | 3.0 | 89.8 | 66 | - |
| 2026-12-14 | 261a281+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 33 | 100 / 97 | 7.0 / 14.5 | 3.4 | 87.7 | 70 | - |
| 2026-12-14 | 7bf5ebf+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 33 | 100 / 96 | 7.1 / 15.3 | 3.4 | 87.5 | 78 | - |
| 2026-12-14 | 3ad1495+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 36 | 100 / 97 | 7.9 / 17.2 | 3.6 | 82.6 | 78 | - |
| 2026-12-15 | 9af1d6a+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 35 | 100 / 97 | 8.0 / 17.2 | 3.7 | 84.4 | 79 | - |
| 2026-12-15 | fcb29b4+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 36 | 100 / 97 | 7.7 / 16.9 | 3.7 | 82.5 | 78 | - |
| 2026-12-15 | 36e08da+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 35 | 100 / 97 | 7.8 / 16.8 | 3.6 | 83.8 | 75 | - |
| 2026-12-18 | 73e05fc+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 15 | 100 / 95 | 3.4 / 12.3 | 1.6 | 90.7 | 64 | - |
| 2026-12-18 | 7fdba86+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 15 | 100 / 96 | 3.4 / 12.1 | 1.6 | 89.6 | 58 | - |
| 2026-12-20 | 1645313+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 35 | 100 / 97 | 7.8 / 16.2 | 3.6 | 82.8 | 78 | - |
| 2026-12-22 | 04cf504+changes | Apple M1, 8 cores, Darwin | 3.9.20 / 1.48.1 | 100 every 1 s | 200 | 30 | 100 / 98 | 6.7 / 14.4 | 3.1 | 87.4 | 58 | - |
