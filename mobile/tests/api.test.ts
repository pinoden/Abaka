/// <reference types="node" />
/**
 * The app's API client (src/lib/api.ts) against a real server: complete games played only
 * with the moves the server offers, as the app's screens play them.
 *
 *   ABAKA_SERVER=http://localhost:8501 node --test tests/
 *
 * The server is `streamlit run abaka_server.py` (CI starts one). Without ABAKA_SERVER the
 * tests are skipped. Run in Node, which runs the TypeScript file as it is.
 */

import assert from 'node:assert/strict';
import { after, describe, test } from 'node:test';

import {
  ApiError, type Club, Connection, gamesToContinue, type GameEvent, type Info, type Move, type Rules, type Seat, type State, type Asked,
} from '../src/lib/api.ts';
import { offered, tableRows } from '../src/lib/clubs.ts';

const SERVER = process.env.ABAKA_SERVER;
const skip = SERVER ? false : 'set ABAKA_SERVER to a running server (streamlit run abaka_server.py)';
const connections: Connection[] = [];

function connect(lang: 'en' | 'ru' = 'en'): Connection {
  const connection = new Connection(SERVER ?? 'http://localhost:1');
  connection.setLanguage(lang);
  connections.push(connection);
  return connection;
}

after(() => connections.forEach((c) => c.close()));

/** A small seeded random generator, so a failing game can be played again. */
function random(seed: number): () => number {
  let x = seed >>> 0;
  return () => {
    x = (x * 1664525 + 1013904223) >>> 0;
    return x / 2 ** 32;
  };
}

async function until(check: () => boolean, what: string, ms = 5000): Promise<void> {
  const end = Date.now() + ms;
  while (!check()) {
    if (Date.now() > end) throw new Error(`timed out waiting for ${what}`);
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
}

type Player = { connection: Connection; token: string };

/**
 * Play the game in `code` to its end: `players` by seat, or one player for a game on one
 * device. Every move is one the state offers; after it, the written cell must hold the
 * value its preview promised.
 */
async function play(code: string, players: Player[], seed: number): Promise<State> {
  const rand = random(seed);
  let moves = 0;
  for (;;) {
    let state = (await players[0].connection.request<{ state: State }>('state', { code, token: players[0].token })).state;
    if (state.phase === 'over') {
      assert.equal(state.races, null, 'no bonus race once the game is over');
      return state;
    }
    const { connection, token } = players.length === 1 ? players[0] : players[state.game!.current];
    state = (await connection.request<{ state: State }>('state', { code, token })).state;
    const base = { code, token, version: state.version };
    if (state.can.includes('throw')) {
      await connection.act('throw', base);
    } else if (state.can.includes('roll')) {
      await connection.act('roll', base);
    } else if (state.can.includes('reroll') && rand() < 0.4) {
      const dice = [0, 1, 2, 3, 4].filter(() => rand() < 0.5);
      await connection.act('reroll', { ...base, dice: dice.length ? dice : [0] });
    } else {
      assert.ok(state.moves, 'dice on the table come with moves');
      const scoring = state.moves.score.length > 0 && state.can.includes('score');
      const options: Move[] = scoring ? state.moves.score : state.moves.cross;
      assert.ok(options.length > 0, 'a turn always has a move');
      const best = options.filter((m) => m.best);
      if (scoring) assert.ok(best.length > 0, 'the option with the most points is marked');
      const move = options[Math.floor(rand() * options.length)];
      const seat = state.game!.current;
      const after = await connection.act(scoring ? 'score' : 'cross', { ...base, row: move.row, slot: move.slot });
      const written = after.game!.players[seat].rows[move.row][move.slot];
      assert.equal(written, move.value, `${move.row} holds what its preview said`);
      assert.deepEqual(after.game!.last_move, { seat, row: move.row, slot: move.slot });
      // The bonus races count what the board shows: the cells each seat must still write to complete
      // column I or II (a row is written left to right, so column II counts column I's empty cells too).
      for (const column of after.races?.columns ?? []) {
        const empty = after.game!.players.map((p) => Object.values(p.rows)
          .reduce((n, cells) => n + cells.slice(0, column.column + 1).filter((cell) => cell === null).length, 0));
        assert.deepEqual(column.left, empty, `${column.label}: the cells left`);
      }
      if (moves === 0) assert.ok(after.races?.columns.length, 'the first move starts the race for column I');
      moves++;
    }
    assert.ok(moves < 500, 'the game ends');
  }
}

describe('the API client against a real server', { skip }, () => {
  test('a game on one device, played to the end', async () => {
    const connection = connect();
    const seat = await connection.request<Seat>('create_local', { names: ['Test Ann', 'Test Bob', 'Test Cy'] });
    assert.equal(seat.state.local, true);
    assert.equal(seat.state.phase, 'starting_throw');
    const end = await play(seat.code, [{ connection, token: seat.token }], 1);
    assert.equal(end.phase, 'over');
    assert.ok(end.game!.winners.length >= 1);
    assert.ok(end.can.includes('rematch'));
    const again = await connection.act('rematch', { code: seat.code, token: seat.token });
    assert.equal(again.phase, 'starting_throw');
    assert.equal(again.game!.number, 2);
    assert.equal(again.table.games, 1);
  });

  test('a game against the computer: the server plays its seat while the game is watched', async () => {
    const connection = connect();
    const info = await connection.request<Info>('info', {});
    assert.deepEqual(info.computer_levels?.map((level) => level.id), ['easy', 'medium', 'hard']);
    assert.equal(info.computer_level_suggested, 'medium');
    const seat = await connection.request<Seat>('create_local', { names: ['Test Ann', ''], computers: [1], level: 'easy' });
    assert.deepEqual(seat.state.names, ['Test Ann', 'Computer']);
    assert.deepEqual(seat.state.computers, [1]);
    assert.equal(seat.state.computer_level, 'easy');
    let seen: State | null = null;
    const stop = connection.startWatching(seat.code, seat.token, (s) => { seen = s; }, (e) => assert.fail(e.message));
    const end = Date.now() + 60000;
    let computerMoved = false;
    while (!computerMoved) {
      assert.ok(Date.now() < end, 'the computer made no move within a minute');
      const state = (await connection.request<{ state: State }>('state', { code: seat.code, token: seat.token })).state;
      const game = state.game!;
      computerMoved = game.last_move?.seat === 1;
      if (computerMoved) {
        // Its final dice stay on the table, with what it wrote, until the player rolls (Backlog item 35).
        assert.equal(game.dice.length, 0);
        assert.equal(state.last_throw?.seat, 1);
        assert.equal(state.last_throw?.dice.length, 5);
        assert.match(state.last_throw?.text ?? '', /^Computer’s last throw: /);
        assert.ok(state.can.includes('roll'));
        const rolled = (await connection.act('roll', { code: seat.code, token: seat.token, version: state.version }));
        assert.equal(rolled.last_throw, null);
        break;
      }
      if (state.phase === 'playing' && game.current === 1) {
        // The computer's turn: nothing to offer here.
        assert.equal(state.moves, null);
        assert.ok(!state.can.includes('roll') && !state.can.includes('score'));
        await new Promise((resolve) => setTimeout(resolve, 200));
        continue;
      }
      const base = { code: seat.code, token: seat.token, version: state.version };
      if (state.can.includes('throw')) await connection.act('throw', base);
      else if (state.can.includes('roll')) await connection.act('roll', base);
      else if (state.moves) {
        const move = state.moves.score[0] ?? state.moves.cross[0];
        await connection.act(state.moves.score.length ? 'score' : 'cross', { ...base, row: move.row, slot: move.slot });
      } else await new Promise((resolve) => setTimeout(resolve, 200)); // the computer's starting throw
    }
    await until(() => seen !== null && seen.game!.last_move?.seat === 1, "the computer's move pushed to the watcher");
    stop();
  });

  test('an online game between two devices: each sees the other’s moves pushed', async () => {
    const ann = connect();
    const bob = connect('ru');
    const created = await ann.request<Seat>('create', { name: 'Test Ann', players: 2 });
    assert.equal(created.state.phase, 'waiting');
    assert.deepEqual(created.state.can, ['leave']);

    // The code alone opens nothing: it takes the game's key, which its link and full code carry.
    const alone = await bob.request('state', { code: created.code }).catch((e) => e);
    assert.ok(alone instanceof ApiError && alone.code === 'not_found');
    // Bob opens the full code: without a seat he is offered to join.
    const invite = (await bob.request<{ state: State }>('state', { code: created.code, key: created.state.key })).state;
    assert.equal(invite.seated, false);
    assert.ok(invite.can.includes('join'));

    // A watcher gets every state in order: the connection never hands over an older one.
    // Its events come once each; its chat is the game's whole chat.
    let annSees: State | null = null;
    const annEvents: GameEvent[] = [];
    ann.startWatching(created.code, created.token, (s) => {
      annSees = s;
      annEvents.push(...s.events);
    }, (e) => assert.fail(e.message));
    await until(() => annSees !== null, 'the watch');

    const joined = await bob.request<Seat>('join', { code: created.code, key: created.state.key, name: 'Test Bob' });
    assert.equal(joined.state.you, 1);
    // Ann's screen learns that Bob joined without asking.
    await until(() => annSees!.names.length === 2 && annSees!.phase === 'starting_throw', 'the join pushed');

    let bobSees: State | null = null;
    const bobEvents: GameEvent[] = [];
    bob.startWatching(created.code, joined.token, (s) => {
      bobSees = s;
      bobEvents.push(...s.events);
    }, (e) => assert.fail(e.message));
    await until(() => bobSees !== null, "Bob's watch");
    // Bob's texts come in Russian, Ann's in English.
    const rows = (await bob.request<{ rows: { name: string }[] }>('info')).rows;
    assert.equal(rows[0].name, 'Школа 1');

    const players: Player[] = [
      { connection: ann, token: created.token },
      { connection: bob, token: joined.token },
    ];
    const playerFor = (state: State) => (state.game ? players[state.game.current] : players[0]);

    // The first moves: the other screen gets each new state pushed.
    for (let i = 0; i < 3; i++) {
      const state = (await ann.request<{ state: State }>('state', { code: created.code, token: created.token })).state;
      const mover = playerFor(state);
      const other = mover === players[0] ? () => bobSees : () => annSees;
      const now = (await mover.connection.request<{ state: State }>('state', { code: created.code, token: mover.token })).state;
      const op = now.can.includes('throw') ? 'throw' : now.can.includes('roll') ? 'roll' : null;
      if (!op) break;
      const after = await mover.connection.act(op, { code: created.code, token: mover.token, version: now.version });
      await until(() => other()!.version >= after.version, `the ${op} pushed to the other player`);
    }

    // A move out of turn is refused, and so is a move made on an old state.
    const state = (await ann.request<{ state: State }>('state', { code: created.code, token: created.token })).state;
    const waiting = players[state.game!.current === 0 ? 1 : 0];
    const refused = await waiting.connection.act(state.phase === 'starting_throw' ? 'throw' : 'roll',
      { code: created.code, token: waiting.token, version: state.version }).catch((e) => e);
    assert.ok(refused instanceof ApiError);
    assert.equal(refused.code, 'refused');
    const outdated = await players[state.game!.current].connection.act('roll',
      { code: created.code, token: players[state.game!.current].token, version: state.version - 1 }).catch((e) => e);
    assert.ok(outdated instanceof ApiError);
    assert.equal(outdated.code, 'outdated');

    // A reaction arrives with its words for each player, in that player's language.
    const lucky = { code: created.code, token: joined.token, reaction: 'lucky', to: 0 };
    await bob.request('react', lucky);
    const reactions = (events: GameEvent[]) => events.filter((e) => e.kind === 'reaction');
    await until(() => reactions(annEvents).length === 1 && reactions(bobEvents).length === 1, 'the reaction on both screens');
    const [toAnn] = reactions(annEvents);
    assert.deepEqual([toAnn.emoji, toAnn.who, toAnn.label, toAnn.to_you], ['🍀', 'Test Bob → you', 'Lucky!', true]);
    const [fromBob] = reactions(bobEvents);
    assert.deepEqual([fromBob.who, fromBob.label, fromBob.to_you], ['Вы → Test Ann', 'Повезло!', false]);
    const tooSoon = await bob.request('react', lucky).catch((e) => e);
    assert.ok(tooSoon instanceof ApiError);
    assert.equal(tooSoon.code, 'too_fast');
    assert.match(tooSoon.message, /реакци/); // the server's own words, to show as they are

    // The chat: each message is sent once, and each screen has all of them.
    await ann.request('say', { code: created.code, token: created.token, text: '  hello   Bob ' });
    await bob.request('say', { code: created.code, token: joined.token, text: '<b>hi</b>' });
    await until(() => annSees!.chat.length === 2 && bobSees!.chat.length === 2, 'the chat on both screens');
    assert.deepEqual(annSees!.chat.map((m) => [m.seat, m.text]), [[0, 'hello Bob'], [1, '<b>hi</b>']]);
    assert.deepEqual(bobSees!.chat, annSees!.chat);
    assert.equal(reactions(annEvents).length, 1); // and the reaction was not handed over again

    const end = await play(created.code, players, 2);
    assert.equal(end.phase, 'over');
    // Each screen saw the end, whoever made the last move (a state its own connection
    // asked for counts as seen, so it is not pushed again: the client hands it on).
    await until(() => annSees!.phase === 'over' && bobSees!.phase === 'over', 'the end on both screens');
    assert.deepEqual([annSees!.chat, bobSees!.chat], [[], []]); // the chat ends with the game
    ann.stopWatching();
    bob.stopWatching();
  });

  test('a seat belongs to its device: it comes back by itself, another device is let in', async () => {
    const ann = connect();
    const other = connect();
    const annsPhone = (await ann.request<{ device: string }>('device')).device;
    ann.useDevice(async () => annsPhone);
    other.useDevice(async () => 'another-phone-0000001');
    const created = await ann.request<Seat>('create', { name: 'Test Ann', players: 2 });
    const key = created.state.key;
    await other.request<Seat>('join', { code: created.code, key, name: 'Test Bob', device: 'bobs-own-phone-000001' });
    // The game's link is not enough to play as Ann (Backlog item 37).
    await assert.rejects(other.request<Seat>('rejoin', { code: created.code, key, seat: 0 }),
                         (e: ApiError) => e.code === 'not_yours');
    // Ann's own device comes back to her seat with a new token, and the old one stops working.
    const back = await ann.request<Seat>('rejoin', { code: created.code, key, seat: 0 });
    assert.equal(back.state.you, 0);
    const old = (await ann.request<{ state: State }>('state', { code: created.code, token: created.token, key })).state;
    assert.equal(old.seated, false);
    assert.ok(old.can.includes('rejoin') && old.can.includes('ask'));
    // Another device asks; Ann's device is here (it watches the game), so the request is hers to answer.
    let annSees: State | null = null;
    ann.startWatching(created.code, back.token, (state) => { annSees = state; }, () => {});
    await until(() => annSees !== null, "Ann's screen");
    const { ticket } = await other.request<{ ticket: string }>('ask', { code: created.code, key, seat: 0 });
    const asked = () => other.request<Asked>('asked', { code: created.code, key, seat: 0, ticket });
    assert.equal((await asked()).status, 'waiting');
    await until(() => (annSees!.asks ?? []).length === 1, "the request on Ann's screen");
    assert.deepEqual([annSees!.asks![0].seat, annSees!.asks![0].yours], [0, true]);
    await ann.act('answer', { code: created.code, token: back.token, seat: 0, let_in: true });
    const came = await asked();
    assert.equal(came.status, 'in');
    assert.equal(came.status === 'in' && came.state.you, 0);
    // Ann's first phone is told at once that it no longer holds the seat.
    await until(() => annSees!.seated === false, "the lost seat on Ann's first phone");
    ann.stopWatching();
  });

  test('a game moves from one device online and back (Backlog item 43)', async () => {
    const ann = connect();
    const bob = connect();
    ann.useDevice(async () => 'anns-own-phone-000001');
    bob.useDevice(async () => 'bobs-own-phone-000001');
    const local = await ann.request<Seat>('create_local', { names: ['Test Ann', 'Test Bob'] });
    assert.ok(local.state.can.includes('move_online'));
    // Ann's phone keeps Ann (its device goes with the request); Bob's seat waits for him.
    const online = await ann.request<{ code: string; token: string | null; state: State }>(
      'move_online', { code: local.code, token: local.token, seat: 0 });
    assert.equal(online.state.local, false);
    assert.equal(online.state.you, 0);
    assert.deepEqual(online.state.free, [1]);
    const invite = (await bob.request<{ state: State }>('state', { code: local.code, key: local.state.key })).state;
    assert.deepEqual(invite.free, [1]);
    const bobs = await bob.request<Seat>('rejoin', { code: local.code, key: local.state.key, seat: 1 });
    assert.equal(bobs.state.you, 1);
    assert.deepEqual(bobs.state.free, []);
    assert.ok(bobs.state.can.includes('move_to_device'));
    // And back onto Bob's phone alone: Ann's token stops working.
    const here = await bob.request<Seat>('move_to_device', { code: local.code, token: bobs.token });
    assert.equal(here.state.local, true);
    const anns = (await ann.request<{ state: State }>('state', { code: local.code, token: online.token, key: local.state.key })).state;
    assert.equal(anns.seated, false);
    assert.equal(anns.local, true);
  });

  test('the games to continue: not the finished ones, nor the ones that are gone', async () => {
    const connection = connect();
    const game = await connection.request<Seat>('create_local', { names: ['Test Ann', 'Test Bob'] });
    const closed = await connection.request<Seat>('create', { name: 'Test Ann', players: 2 });
    await connection.request('leave', { code: closed.code, token: closed.token }); // alone: the game is closed

    const games = [closed, game].map((seat) => ({ code: seat.code, key: seat.state.key }));
    const before = await gamesToContinue(connection, games, 4);
    assert.ok(before);
    assert.deepEqual(before.open.map((s) => [s.code, s.names]), [[game.code, ['Test Ann', 'Test Bob']]]);
    assert.deepEqual([before.over, before.gone], [[], [closed.code]]);
    // It looks no further than it must: each look can make the server read a game.
    const one = await gamesToContinue(connection, [...games].reverse(), 1);
    assert.deepEqual([one!.open.length, one!.gone], [1, []]);

    await play(game.code, [{ connection, token: game.token }], 3);
    const after = await gamesToContinue(connection, games, 4);
    assert.deepEqual([after!.open, after!.over, after!.gone], [[], [game.code], [closed.code]]);

    // A server that cannot be asked: nothing is known, and nothing is forgotten.
    const nowhere = new Connection('http://127.0.0.1:9');
    connections.push(nowhere);
    assert.equal(await gamesToContinue(nowhere, games, 4), null);
  });

  test('a club: a club game counts for its table, and a member plays once a game', async () => {
    const connection = connect();
    const { club } = await connection.request<{ club: Club }>('create_club', { name: '  Test   Club ' });
    assert.deepEqual([club.name, club.members, club.games, club.names], ['Test Club', [], [], []]);
    const seat = await connection.request<Seat>('create_local', { names: ['Test Ann', 'Test Bob'], club: club.code });
    assert.equal(seat.state.club, club.code);
    const end = await play(seat.code, [{ connection, token: seat.token }], 4);
    // The results come with the club's ratings: the changes add up to zero.
    const result = end.club_result;
    assert.ok(result, 'a club game ends with the ratings');
    assert.equal(result.club, 'Test Club');
    assert.deepEqual(result.players.map((p) => p.name), ['Test Ann', 'Test Bob']);
    assert.ok(Math.abs(result.players[0].change + result.players[1].change) < 1e-9);
    const table = (await connection.request<{ club: Club }>('club', { club: club.code.toLowerCase() })).club;
    assert.deepEqual([...table.names].sort(), ['Test Ann', 'Test Bob']);
    assert.deepEqual(tableRows(table.members).map((row) => [row.games, row.rank]), [[1, '🥇'], [1, '🥈']]);
    assert.equal(table.games.length, 1);

    // Online: a player already at the table cannot join again under another spelling.
    const host = await connection.request<Seat>('create', { name: 'Test Ann', players: 2, club: club.code });
    const guest = connect('ru');
    const twice = await guest.request('join', { code: host.code, key: host.state.key, name: ' test ANN' })
      .catch((e) => e);
    assert.ok(twice instanceof ApiError);
    assert.equal(twice.code, 'refused');
    assert.match(twice.message, /своё имя/);
    assert.deepEqual(offered(table.names, host.state.names), ['Test Bob']); // what the invite offers
    const joined = await guest.request<Seat>('join', { code: `${host.code}-${host.state.key}`, name: 'Test Bob' });
    assert.deepEqual([joined.state.names, joined.state.club], [['Test Ann', 'Test Bob'], club.code]);

    const ann = connect();
    const other = connect('ru');
    ann.useDevice(async () => 'club-ann-phone-00000001');
    other.useDevice(async () => 'club-other-phone-000001');
    // The members (Backlog item 46): a PIN, the name kept for its member, the club found by its name.
    const fresh = (await ann.request<{ club: Club }>('club', { club: club.code })).club;
    assert.deepEqual([fresh.roster?.length, fresh.me], [2, null]); // the two who played
    const pin = String(100000 + Math.floor(Math.random() * 900000)); // two runs at once never find each other's club
    const signed = (await ann.request<{ club: Club }>('club_sign_in', { club: club.code, name: 'Test Ann', pin })).club;
    assert.equal(signed.me, 'Test Ann');
    assert.deepEqual(signed.roster?.map((m) => [m.name, m.pin]), [['Test Ann', true], ['Test Bob', false]]);
    // Another device sees the name locked, and cannot take it in an online club game.
    const seen = (await other.request<{ club: Club }>('club', { club: club.code })).club;
    assert.equal(seen.me, null);
    // A wrong PIN finds nothing; the right one finds the club and signs this device in.
    const wrong = await other.request('club_find', { name: 'Test Club', member: 'Test Ann', pin: '0000' }).catch((e) => e);
    assert.ok(wrong instanceof ApiError && wrong.code === 'refused', String(wrong));
    const found = (await other.request<{ club: Club }>('club_find', { name: ' test  CLUB ', member: 'TEST ANN', pin })).club;
    assert.deepEqual([found.code, found.me], [club.code, 'Test Ann']);
    // Adding a name, and signing out.
    const added = (await ann.request<{ club: Club }>('club_add_member', { club: club.code, name: 'Test Cid' })).club;
    assert.deepEqual(added.roster?.map((m) => m.name), ['Test Ann', 'Test Bob', 'Test Cid']);
    const out = (await other.request<{ club: Club }>('club_sign_out', { club: club.code })).club;
    assert.equal(out.me, null);

    const missing = await connection.request('club', { club: 'ZZZZZZ' }).catch((e) => e);
    assert.ok(missing instanceof ApiError && missing.code === 'not_found');
  });

  test('the rules, in the language the request names', async () => {
    const connection = connect('en');
    const english = (await connection.request<{ rules: Rules }>('rules')).rules;
    assert.equal(english.title, 'How to play');
    // A screen may name the language itself: its request can go out before the app has
    // switched the connection to a new one.
    const russian = (await connection.request<{ rules: Rules }>('rules', { lang: 'ru' })).rules;
    assert.equal(russian.title, 'Как играть');
    assert.ok(russian.blocks.some((block) => block.heading === 'Комбинации'));
    const table = russian.blocks.find((block) => block.table)?.table;
    assert.ok(table);
    assert.deepEqual(table.rows.map((row) => row[0]).slice(0, 2), ['Пара', 'Две пары']);
    assert.equal(connection.language(), 'en'); // the connection's own language is unchanged
  });

  test('errors carry the code and the message in the request’s language', async () => {
    const connection = connect('ru');
    const missing = await connection.request('state', { code: 'ZZZZZ' }).catch((e) => e);
    assert.ok(missing instanceof ApiError);
    assert.equal(missing.code, 'not_found');
    assert.match(missing.message, /Игра не найдена/);
  });

  test('a server that cannot be reached fails a request as offline', async () => {
    const nowhere = new Connection('http://127.0.0.1:9');
    connections.push(nowhere);
    const failed = await nowhere.request('info').catch((e) => e);
    assert.ok(failed instanceof ApiError);
    assert.equal(failed.code, 'offline');
  });
});
