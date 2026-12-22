"""
Every text players see, in English and Russian: the web app's and the API's.

Texts are written in English in the code and wrapped in t("..."), which returns
the Russian version when the page is in Russian. tests/test_i18n.py checks that
every t("...") text in the code has a Russian version here.

The language is set per thread: by the web app at the start of every script run
(abaka_ui.main), because Streamlit runs each browser session's script in its own
thread, and by the API for each request (api.handle). No Streamlit here, so
moves.py, the API and the tests can use it.
"""

import re
import threading

LANGUAGES = {"en": "English", "ru": "Русский"}
_local = threading.local()


def set_language(code: str) -> None:
    _local.lang = code if code in LANGUAGES else "en"


def get_language() -> str:
    return getattr(_local, "lang", "en")


def t(text: str, **values) -> str:
    """`text` (an English template) in the current language, with {values} filled in."""
    if get_language() == "ru":
        text = RU.get(text, text)
    return text.format(**values) if values else text


def _ru_plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(n)
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def rerolls_left(n: int) -> str:
    if get_language() == "ru":
        return f"{n} {_ru_plural(n, 'переброс', 'переброса', 'перебросов')}"
    return "1 reroll" if n == 1 else f"{n} rerolls"


def reroll_dice(n: int) -> str:
    """The Reroll button when `n` dice are picked."""
    if get_language() == "ru":
        return f"Перебросить {n} {_ru_plural(n, 'кубик', 'кубика', 'кубиков')}"
    return f"Reroll {n} {'die' if n == 1 else 'dice'}"


def picked_dice_note(name: str, n: int) -> str:
    """Under the dice, for the other players: how many dice the active player has picked."""
    if get_language() == "ru":
        return f"{name} — к перебросу {n} {_ru_plural(n, 'кубик', 'кубика', 'кубиков')}."
    return f"{name} picked {n} {'die' if n == 1 else 'dice'} to roll again."


def rerolled_dice_note(name: str, n: int) -> str:
    """Under the dice, for the other players, after a reroll: how many dice were rolled again."""
    if get_language() == "ru":
        return f"{name} — переброшено {n} {_ru_plural(n, 'кубик', 'кубика', 'кубиков')}."
    return f"{name} rolled {n} {'die' if n == 1 else 'dice'} again."


def players_count(n: int) -> str:
    """'3 players' (Start now with ...)."""
    if get_language() == "ru":
        return f"{n} {_ru_plural(n, 'игрок', 'игрока', 'игроков')}"
    return f"{n} players"


_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|<>~$:])")
_LINK_BREAK = re.compile(r"(\\[.:]|@)")
_ZERO_WIDTH_SPACE = "​"


def md(text: str) -> str:
    """
    Text a player typed (a name), made safe for places Streamlit renders as Markdown:
    captions, toasts and button labels. Links, images, formatting and bare URLs stay
    plain text. HTML places use html.escape instead.

    Backslash escapes stop Markdown syntax, but captions and toasts still turn bare
    addresses (http://..., www...., name@host) into links, so a zero-width space
    after every ":", "." and "@" breaks them up. It is invisible.
    """
    escaped = _MD_SPECIAL.sub(r"\\\1", text)
    return _LINK_BREAK.sub(lambda m: m.group(1) + _ZERO_WIDTH_SPACE, escaped)


def and_join(names) -> str:
    """'Ann and Bob', 'Ann, Bob and Cy'."""
    names = list(names)
    if len(names) < 2:
        return "".join(names)
    return f"{', '.join(names[:-1])} {t('and')} {names[-1]}"


# Messages from the engine and the rooms (RoomError / ValueError texts shown to players).
_ERRORS_RU = {
    "Only a game on one device can be deleted.": "Удалить можно только игру на одном устройстве.",
    "This game is already full.": "Эта игра уже заполнена.",
    "The server is busy right now. Please try again later.": "Сервер сейчас занят. Попробуйте позже.",
    "The app was just updated. Please try again.": "Приложение только что обновилось. Попробуйте ещё раз.",
    "This page was out of date, so the move was not made.": "Страница устарела, поэтому ход не сделан.",
    "Only the player who created the game can start it.": "Начать игру может только тот, кто её создал.",
    "The game has already started.": "Игра уже началась.",
    "Wait until at least one more player has joined.": "Дождитесь, пока подключится хотя бы ещё один игрок.",
    "That seat does not exist.": "Такого места нет.",
    "Game not found. Check the code, or ask for a new invite.":
        "Игра не найдена. Проверьте код или попросите новое приглашение.",
    "You are not seated in this game.": "Вы не участвуете в этой игре.",
    "Waiting for the second player to join.": "Ждём второго игрока.",
    "The game is over.": "Игра окончена.",
    "It is not your turn.": "Сейчас не ваш ход.",
    "Roll the dice first.": "Сначала бросьте кубики.",
    "No rerolls left.": "Перебросов не осталось.",
    "No rerolls left": "Перебросов не осталось.",
    "You have already rolled this turn.": "Вы уже бросали кубики в этом ходу.",
    "The first player has already been decided.": "Первый игрок уже определён.",
    "This is an online game: join it or rejoin as one of its players.":
        "Это онлайн-игра: присоединитесь к ней или вернитесь как один из игроков.",
    "A game is for 2 to 5 players.": "В игре от 2 до 5 игроков.",
    "The current game is not finished yet.": "Текущая игра ещё не закончена.",
    "Throw for the first turn first: the lowest throw starts.":
        "Сначала бросок за первый ход: начинает тот, у кого сумма меньше.",
    "Cannot write this school row: need at least one die of that denomination":
        "Эту строку школы не записать: нужен хотя бы один кубик с этим числом.",
    "Slot already filled": "Эта клетка уже заполнена.",
    "Row already complete": "Эта строка уже заполнена.",
    "Give the club a name.": "Дайте клубу название.",
    "Unknown reaction.": "Такой реакции нет.",
    "One reaction every two seconds, please.": "Не больше одной реакции в две секунды.",
    "Slow down a little: about one message a second.": "Чуть помедленнее: примерно одно сообщение в секунду.",
    "Each player needs a different name.": "У каждого игрока должно быть своё имя.",
    "Type the member's name.": "Введите имя.",
    "This name is already in the club.": "Такое имя в клубе уже есть.",
    "The club's list is full.": "Список клуба заполнен.",
    "This browser did not say which it is yet. Try again in a moment.":
        "Браузер ещё не представился. Попробуйте через секунду.",
    "A PIN is 4 to 8 digits.": "PIN-код — от 4 до 8 цифр.",
    "Too many wrong PINs. Try again in 15 minutes.": "Слишком много неверных PIN-кодов. Попробуйте через 15 минут.",
    "Wrong PIN.": "Неверный PIN-код.",
    "Type the club's name and your name in it.": "Введите название клуба и ваше имя в нём.",
    "No club found with that name, member and PIN.": "Клуб с таким названием, участником и PIN-кодом не найден.",
    "Sign in as a member of the club first.": "Сначала войдите как член клуба.",
    "There is no such member in the club.": "В клубе нет такого имени.",
    "A member who has played stays in the club's table.": "Кто уже играл, остаётся в таблице клуба.",
    "This name belongs to a club member with a PIN. Sign in on the club's page first, or play under another name.":
        "Это имя члена клуба с PIN-кодом. Сначала войдите на странице клуба или играйте под другим именем.",
    "At least one player must be a person.": "Хотя бы один игрок должен быть человеком.",
    "That level does not exist.": "Такого уровня нет.",
    "Games against the computer do not count for a club.": "Игры с компьютером не идут в зачёт клуба.",
    "Only a game being played can move.": "Перенести можно только идущую игру.",
    "A game with the computer is played on one device.": "Игра с компьютером идёт на одном устройстве.",
    "It is the computer's turn.": "Сейчас ходит компьютер.",
    "This seat is held on another device. Ask to be let in.":
        "Это место закреплено за другим устройством. Попросите, чтобы вас впустили.",
    "This seat was just refused. Try again in a minute.": "На это место только что отказали. Попробуйте через минуту.",
    "Someone has just asked for this seat. Try again in a moment.":
        "На это место только что попросился кто-то ещё. Попробуйте чуть позже.",
    "Nobody is asking for that seat any more.": "На это место уже никто не просится.",
    "That player is here and decides.": "Этот игрок на месте и решает сам.",
}
_ERROR_PATTERNS_RU = [
    (re.compile(r"Not enough school balance to write this row \(need (\d+), have (-?\d+)\)"),
     "Не хватает баланса школы для этой строки (нужно {0}, есть {1})."),
]


def error(message: str) -> str:
    """A message from the engine or the rooms, in the current language."""
    if get_language() != "ru":
        return message
    if message in _ERRORS_RU:
        return _ERRORS_RU[message]
    for pattern, template in _ERROR_PATTERNS_RU:
        match = pattern.fullmatch(message)
        if match:
            return template.format(*match.groups())
    return message


RU = {
    # ----- reactions and celebrations -----
    "Lucky!": "Повезло!",
    "Mr. Lucky": "Прушник",
    "Nice!": "Красиво!",
    "Wow!": "Ого!",
    "Ouch": "Ой",
    "Hurry up": "Побыстрее",
    "GG": "GG",
    "Haha": "Ха-ха",
    "On fire!": "В ударе!",
    "Damn!": "Блин!",
    "Seriously?": "Серьёзно?",
    "Unfair!": "Нечестно!",
    "Clown": "Клоун",
    "Send to": "Кому",
    "Everyone": "Всем",
    "{name} → you": "{name} → вам",
    "One reaction every two seconds, please.": "Не больше одной реакции в две секунды.",
    "Abaka!": "Абака!",
    "Royal full house!": "Королевский фулл-хаус!",
    "Abaka, and nowhere to write it 😭": "Абака, а записать некуда 😭",
    "Royal full house, and nowhere to write it 😭": "Королевский фулл-хаус, а записать некуда 😭",
    "first roll": "с первого броска",
    "bonus +{n}": "бонус +{n}",
    "Bonus!": "Бонус!",
    # ----- the races for shared bonuses (abaka/races.py) -----
    "Cells to the bonus": "Клеток до бонуса",
    "Column {n}": "Столбец {n}",
    "Row differences": "Разница по строкам",
    "Your points in each row minus the opponent's: what you are winning or losing in it.":
        "Ваши очки в строке минус очки соперника: сколько вы в ней выигрываете или проигрываете.",
    "Your points in each row minus {name}'s": "Ваши очки в каждой строке минус очки игрока {name}",
    "{name}'s points in each row minus {other}'s": "Очки игрока {name} в каждой строке минус очки игрока {other}",
    "Your points in each row minus the best of the others'":
        "Ваши очки в каждой строке минус лучший результат остальных",
    "{name}'s points in each row minus the best of the others'":
        "Очки игрока {name} в каждой строке минус лучший результат остальных",
    "Scores by move": "Очки по ходам",
    "move {n}": "ход {n}",
    "You caught up in {row}: one cell to the bonus for {names}.":
        "Вы догнали в «{row}»: одна клетка до бонуса — {names}.",
    "{name} caught up in {row}: one cell to the bonus for {names}.":
        "{name} догоняет в «{row}»: одна клетка до бонуса — {names}.",
    "One cell left in {row}. The bonus can still go to {names}; {others} can only close it by finishing the row first.":
        "В «{row}» осталась одна клетка. Бонус ещё могут получить: {names}. Только закрыть его, "
        "заполнив строку первыми: {others}.",
    "you": "вы",
    "✕ — the bonus is crossed out, but whoever completes the column first still closes it for the others.":
        "✕ — бонус зачёркнут, но кто первым заполнит столбец, закрывает его для остальных.",
    "Bonuses!": "Бонусы!",
    "bonus for bonus +{points}": "бонус за бонусы +{points}",
    "Bonus for bonus: all three column bonuses, or all nine combination bonuses":
        "Бонус за бонусы: все три бонуса столбцов или все девять бонусов комбинаций",
    "{row} row +{points}": "строка «{row}» +{points}",
    "column {n} +{points}": "столбец {n} +{points}",
    "Chat": "Чат",
    "Deleted when the game ends": "Удаляется, когда игра заканчивается",
    "No messages yet. Say hi!": "Сообщений пока нет. Поздоровайтесь!",
    "Message": "Сообщение",
    "Send": "Отправить",
    # ----- general -----
    "and": "и",
    "You": "Вы",
    "Name": "Имя",
    "Player {i}": "Игрок {i}",
    "Language": "Язык",
    # ----- home -----
    "The dice game of combinations. Play with friends on one screen or online.":
        "Игра в кости на комбинации. Играйте с друзьями на одном экране или онлайн.",
    "Continue a game": "Продолжить игру",
    "Your games are saved after every move.": "Игры сохраняются после каждого хода.",
    "Same device": "Одно устройство",
    # ----- the computer player (Backlog item 33) -----
    "Take turns on this screen, or play against the computer.":
        "Ходите по очереди на этом экране или сыграйте с компьютером.",
    "Computer players": "Компьютерных игроков",
    "The computer plays the last seats and makes its moves by itself.":
        "Компьютер играет за последних игроков и ходит сам.",
    "Computer": "Компьютер",
    "Computer {n}": "Компьютер {n}",
    "computer": "компьютер",
    "The computer is choosing its move.": "Компьютер выбирает ход.",
    # ----- the computer's levels (Backlog item 34) -----
    "Level": "Уровень",
    "Easy": "Лёгкий",
    "Medium": "Средний",
    "Hard": "Сложный",
    "How well the computer plays. Easy makes mistakes, Hard works out every roll.":
        "Насколько сильно играет компьютер. Лёгкий ошибается, сложный просчитывает каждый бросок.",
    "Players": "Игроки",
    "Start game": "Начать игру",
    "Online": "Онлайн",
    "Each player on their own device. Invite friends with a link.":
        "Каждый игрок на своём устройстве. Пригласите друзей по ссылке.",
    "Your name": "Ваше имя",
    "Create game": "Создать игру",
    "or open a game by its code": "или откройте игру по коду",
    "Game code": "Код игры",
    "e.g. Q47CH-8XJ4PN2R": "например, Q47CH-8XJ4PN2R",
    "The full code, or the game's link. Join a friend's game, or continue a saved game.":
        "Полный код или ссылка на игру. Присоединиться к игре друга или продолжить сохранённую.",
    "That is only the first part of a game's code. The full code looks like Q47CH-8XJ4PN2R: ask a player of "
    "the game for it.":
        "Это только первая часть кода игры. Полный код выглядит так: Q47CH-8XJ4PN2R. Попросите его у игрока "
        "этой партии.",
    "This link is not complete": "Ссылка неполная",
    "A game opens only with its full link or code, such as Q47CH-8XJ4PN2R. Ask a player of the game to send it "
    "again.":
        "Игра открывается только по полной ссылке или полному коду, например Q47CH-8XJ4PN2R. Попросите игрока "
        "этой партии прислать их ещё раз.",
    "The game's full code, to open it on another device:": "Полный код игры, чтобы открыть её на другом устройстве:",
    "Open game": "Открыть игру",
    "No game with that code. Check it and try again.": "Игры с таким кодом нет. Проверьте код и попробуйте ещё раз.",
    "You started a lot of games just now. Please wait a few minutes.":
        "Вы только что начали много игр. Подождите несколько минут.",
    "How to play": "Как играть",
    "Games are saved in the database.": "Игры сохраняются в базе данных.",
    "Games are saved on this server only.": "Игры сохраняются только на этом сервере.",
    "Games are saved on this server only: {why}.": "Игры сохраняются только на этом сервере: {why}.",
    "the database refused the password": "база данных не приняла пароль",
    "the database cannot be reached": "база данных недоступна",
    "the database is not connected yet": "база данных ещё не подключена",
    "the database reported an error": "база данных сообщила об ошибке",
    "Same device · {code}": "Одно устройство · {code}",
    "Online · {code}": "Онлайн · {code}",
    "{code} · {kind} · {names}": "{code} · {kind} · {names}",
    "Game {code} is saved. Continue it from this page in this browser, or enter its full code {full} on another device.":
        "Игра {code} сохранена. Продолжить её можно с этой страницы в этом браузере, а на другом устройстве — по полному коду {full}.",
    "This game was opened in another tab or device, so this tab no longer controls it.":
        "Эта игра открыта в другой вкладке или на другом устройстве, поэтому эта вкладка больше ею не управляет.",
    "That game is no longer available.": "Эта игра больше недоступна.",
    # ----- waiting room -----
    "Invite a friend": "Пригласите друга",
    "Invite your friends": "Пригласите друзей",
    "Send them this link. The game starts as soon as they join.":
        "Отправьте эту ссылку. Игра начнётся, как только друг подключится.",
    "Send them this link. The game starts when all {n} players have joined.":
        "Отправьте эту ссылку. Игра начнётся, когда соберутся все игроки ({n}).",
    "You're in!": "Вы в игре!",
    "The game starts when all {capacity} players have joined, or when {host} starts it. "
    "You can invite people with this link too.":
        "Игра начнётся, когда соберутся все игроки ({capacity}) или когда {host} её запустит. "
        "Приглашать можно и по этой ссылке.",
    "This link works for devices on the same Wi-Fi. To play over the internet, deploy the app "
    "(see DEPLOYMENT_GUIDE.md).":
        "Эта ссылка работает для устройств в той же сети Wi-Fi. Чтобы играть через интернет, "
        "разверните приложение (см. DEPLOYMENT_GUIDE.md).",
    "or share the game code": "или сообщите код игры",
    "Waiting…": "Ждём…",
    "Waiting for your friend to join…": "Ждём, пока друг подключится…",
    "{joined} of {capacity} players are here. Waiting for {missing} more…":
        "Собралось {joined} из {capacity}. Ждём ещё {missing}…",
    "Start now with {players}": "Начать сейчас: {players}",
    "Cancel": "Отменить",
    "Leave": "Выйти",
    "Leave game": "Выйти из игры",
    "Save and leave": "Сохранить и выйти",
    "Continue online": "Продолжить онлайн",
    "Continue on this device": "Продолжить на этом устройстве",
    "This game moved online. Take your seat below, and send the link to the others.":
        "Игра перешла в онлайн. Займите своё место ниже и отправьте ссылку остальным.",
    "This game moved to one device. Everyone plays on that screen now.":
        "Игра перешла на одно устройство. Теперь все играют на том экране.",
    "The game is online now. Each player opens its link and taps their name. The link is in the address bar, and its full code is {full}.":
        "Игра теперь онлайн. Каждый открывает её ссылку и нажимает своё имя. Ссылка — в адресной строке, полный код игры — {full}.",
    "Each player continues on their own device, from where the game is now. Who plays on this device?":
        "Каждый продолжит на своём устройстве, с того места, где игра сейчас. Кто играет на этом устройстве?",
    "Nobody: everyone uses their own device": "Никто: у каждого своё устройство",
    "The game continues on this screen, with everyone taking turns here. The other players' pages leave the game.":
        "Игра продолжится на этом экране, все ходят здесь по очереди. У остальных игроков страница выйдет из игры.",
    "Move the game here": "Перенести игру сюда",
    "Waiting for players to take their seats": "Ждём, пока игроки займут свои места",
    "{names}: open this link and tap your name.": "{names}: откройте эту ссылку и нажмите своё имя.",
    "This game moved online. Which player are you?": "Игра перешла в онлайн. Кто вы из игроков?",
    "{names} left.": "{names} больше нет в игре.",
    " You're the host now.": " Теперь ведущий — вы.",
    "{name} joined.": "{name} в игре.",
    "Everyone's here.": "Все в сборе.",
    "Your turn!": "Ваш ход!",
    "Your throw!": "Ваш бросок!",
    # ----- invite page -----
    "Game not found": "Игра не найдена",
    "Game {code} has ended, or it is no longer kept. You can start a new one.":
        "Игра {code} закончилась или больше не хранится. Можно начать новую.",
    "Go to start": "На главную",
    "{host} invited you to play": "{host} приглашает вас в игру",
    "Enter your name to join. The game starts right away.": "Введите имя, чтобы присоединиться. Игра начнётся сразу.",
    "A game for {n} players; {k} joined so far: {names}. Enter your name to join.":
        "Игра для {n} игроков; уже в игре ({k}): {names}. Введите имя, чтобы присоединиться.",
    "Join game": "Присоединиться",
    # ----- a seat belongs to its device (Backlog item 37) -----
    "Already joined on another device? Ask to come back as:": "Уже в игре на другом устройстве? Попросить место:",
    "Are you one of the players? Ask to come back as:": "Вы один из игроков? Попросить место:",
    "This browser holds a seat in this game:": "В этом браузере уже есть место в этой игре:",
    "Opening the game…": "Открываем игру…",
    "This device holds a seat in this game:": "На этом устройстве уже есть место в этой игре:",
    "Continue as {name}": "Продолжить как {name}",
    "A seat belongs to the device that took it. From another device you are let in by your own "
    "device, if the game is open there, and otherwise by another player.":
        "Место закреплено за устройством, с которого его заняли. С другого устройства вас впускает ваше "
        "прежнее устройство, если игра на нём открыта, а иначе — другой игрок.",
    "Asked to come back as {name}": "Запрос отправлен: место игрока {name}",
    "Waiting to be let in. If the game is open on the device that holds this seat, "
    "confirm it there. Otherwise another player is asked in a few seconds.":
        "Ждём, когда вас впустят. Если игра открыта на устройстве, за которым это место, подтвердите там. "
        "Иначе через несколько секунд спросят другого игрока.",
    "The request was refused.": "В запросе отказано.",
    "The request is no longer there. Ask again.": "Запрос устарел. Попросите ещё раз.",
    "Let in": "Впустить",
    "Refuse": "Отказать",
    "Is this you on another device?": "Это вы на другом устройстве?",
    "Someone opened this game on another device and asks to play as you. Let them in only "
    "if it is you: this device will then stop playing.":
        "Кто-то открыл эту игру на другом устройстве и просит играть за вас. Впускайте, только если это вы: "
        "это устройство тогда выйдет из игры.",
    "{name} asks to come back": "{name}: просьба вернуться в игру",
    "Someone on another device asks to play as {name}. Let them in only if you know it "
    "is {name}.":
        "Кто-то на другом устройстве просит играть за игрока {name}. Впускайте, только если точно знаете, "
        "что это {name}.",
    " vs ": " против ",
    "This game is full and already playing.": "Игра уже идёт, свободных мест нет.",
    "Start your own game instead": "Начать свою игру",
    # ----- game: top bar, turn -----
    "Menu": "Меню",
    "Your turn": "Ваш ход",
    "{name}’s turn": "Ходит {name}",
    "Roll {n} of 3": "Бросок {n} из 3",
    "First roll: combinations score double": "Первый бросок: комбинации считаются вдвойне",
    "Roll the dice to start the turn.": "Бросьте кубики, чтобы начать ход.",
    "Waiting for {name} to roll…": "Ждём, пока {name} бросит кубики…",
    "Roll dice": "Бросить кубики",
    "{name} is choosing a move. You will see it here as it happens.":
        "{name} выбирает ход. Вы увидите его здесь сразу же.",
    # ----- starting throw -----
    "Who goes first?": "Кто ходит первым?",
    "Everyone throws all five dice. The lowest total goes first.":
        "Все бросают пять кубиков. Первым ходит тот, у кого сумма меньше.",
    "A tie for the lowest total: {names} throw again.": "Ничья по наименьшей сумме: {names} бросают ещё раз.",
    "throws next": "бросает",
    "waiting": "ждёт",
    "Waiting for {name} to throw…": "Ждём, пока {name} бросит кубики…",
    "Throw the dice": "Бросить кубики",
    "Throw for {name}": "Бросок: {name}",
    "You threw the lowest ({total}) and go first.": "Первый ход ваш: наименьшая сумма ({total}).",
    "{name} threw the lowest ({total}) and goes first.": "Первый ход: {name} (наименьшая сумма — {total}).",
    # ----- results -----
    "It’s a draw!": "Ничья!",
    "You win!": "Вы победили!",
    "{name} wins!": "Победа: {name}!",
    "Play again": "Сыграть ещё",
    # ----- dice -----
    "joker": "джокер",
    "wild joker": "любой",
    "{value} (joker)": "{value} (джокер)",
    "Rolls used": "Использовано бросков",
    "No rerolls left. Choose where to write this roll.": "Перебросов не осталось. Выберите, куда записать бросок.",
    "Tap the dice you want to roll again ({left} left), or choose a move below.":
        "Нажмите на кубики, которые хотите перебросить (осталось {left}), или выберите ход ниже.",
    "Reroll picked": "Перебросить выбранные",
    "Reroll all": "Перебросить все",
    # ----- move picker -----
    "Write this roll": "Запишите бросок",
    "Score": "Записать",
    "Cross out": "Зачеркнуть",
    "Nothing can be scored with these dice. Reroll, or switch to **Cross out**.":
        "С этими кубиками ничего не записать. Перебросьте или выберите **Зачеркнуть**.",
    "There is nothing left to cross out.": "Зачёркивать больше нечего.",
    "Choose a row above": "Выберите строку выше",
    "Choose a row to cross out": "Выберите строку, чтобы зачеркнуть",
    # ----- rows and moves -----
    "Pair": "Пара",
    "Pick the club's players, or type a new name.": "Выберите игроков клуба или введите новое имя.",
    "Pick a player or type a new name": "Выберите игрока или введите новое имя",
    "Each player needs a different name.": "У каждого игрока должно быть своё имя.",
    "Two pairs": "Две пары",
    "Three of a kind": "Тройка",
    "Small straight": "Малый стрит",
    "Large straight": "Большой стрит",
    "Full house": "Фулл-хаус",
    "Four of a kind": "Каре",
    "Abaka": "Абака",
    "Sum": "Сумма",
    "School {n}": "Школа {n}",
    "Two dice of the same number. Scores the pair.": "Два кубика с одним числом. Очки — сумма пары.",
    "Two pairs; four of a kind counts. Scores both pairs.": "Две пары; каре тоже. Очки — сумма обеих пар.",
    "Three of the same number. Scores the three.": "Три кубика с одним числом. Очки — их сумма.",
    "Exactly 1-2-3-4-5. Scores 15.": "Ровно 1-2-3-4-5. 15 очков.",
    "Exactly 2-3-4-5-6. Scores 20.": "Ровно 2-3-4-5-6. 20 очков.",
    "Three of one number and two of another, or five of a kind. Scores all dice; 1-1-1-2-2 adds 50.":
        "Три одного числа и два другого, или пять одинаковых. Очки — сумма всех кубиков; за 1-1-1-2-2 ещё 50.",
    "Four of the same number. Scores the four, plus 20.": "Четыре кубика с одним числом. Их сумма плюс 20.",
    "All five dice the same. Scores all dice, plus 50.": "Все пять кубиков одинаковые. Их сумма плюс 50.",
    "Any dice. Scores the total.": "Любые кубики. Очки — сумма.",
    "Three {n}s are par. Extra {n}s add to your school balance; fewer {n}s are paid from it, "
    "which crosses out this row's bonus.":
        "Три кубика «{n}» — норма. Каждый лишний добавляет {n} к балансу школы; каждый недостающий "
        "оплачивается из баланса, и бонус этой строки зачёркивается.",
    "{name} · exactly 3": "{name} · ровно 3",
    "Cross out {name}": "Зачеркнуть «{name}»",
    "Cross out {name} (lose the row and column bonuses)": "Зачеркнуть «{name}» (бонусы строки и столбца сгорают)",
    "Cross out {name} (lose the row bonus)": "Зачеркнуть «{name}» (бонус строки сгорает)",
    "Cross out {name} (lose the column bonus)": "Зачеркнуть «{name}» (бонус столбца сгорает)",
    "Write {name} (exactly three)": "Записать «{name}» (ровно три)",
    "Write {name} (+{n} balance)": "Записать «{name}» (+{n} к балансу)",
    "Write {name} (pay {n} from balance)": "Записать «{name}» (−{n} из баланса)",
    "Write {name} (pay {n} from balance, lose the row bonus)":
        "Записать «{name}» (−{n} из баланса, бонус строки сгорает)",
    "Write {name} (pay {n}, balance below zero: lose all bonuses)":
        "Записать «{name}» (−{n}, баланс ниже нуля: сгорают все бонусы)",
    "Score {value} in {name}": "Записать {value} в «{name}»",
    "Not counted: the School balance is below zero": "Не считается: баланс школы ниже нуля",
    # ----- scoreboard -----
    "School": "Школа",
    "Combinations": "Комбинации",
    "Bonuses & total": "Бонусы и итог",
    "Column bonus": "Бонус столбца",
    "Total": "Итого",
    "{score} pts": "{score} очк.",
    "balance {balance}": "баланс {balance}",
    "Row bonus": "Бонус строки",
    "Done": "Готово",
    "Crossed out": "Зачёркнуто",
    "Bonus crossed out": "Бонус зачёркнут",
    "This move crosses out the row bonus": "Этот ход зачёркивает бонус строки",
    "This move crosses out the column bonus": "Этот ход зачёркивает бонус столбца",
    "Complete a column with no crossed-out combinations": "Заполните столбец без зачёркнутых комбинаций",
    "Last move: {who} {what}": "Последний ход — {who}: {what}",
    "scored {value} in {name}": "{value} в «{name}»",
    # the computer's dice, left on the table until the next player rolls (Backlog item 35)
    "{name}’s last throw: {what}": "Последний бросок — {name}: {what}",
    "crossed out {name}": "зачёркнуто «{name}»",
    "wrote {name} (exactly three)": "«{name}», ровно три",
    "wrote {name} (balance now {value})": "«{name}», баланс теперь {value}",
    # Clubs and the running score at a table
    "Games at this table: {n}": "Игр за этим столом: {n}",
    "draws: {n}": "ничьих: {n}",
    "club game": "игра клуба",
    "Club rating · {name}": "Рейтинг клуба · {name}",
    "Club table": "Таблица клуба",
    "Clubs": "Клубы",
    "A leaderboard for your group of friends. Games started from a club count for its table.": "Таблица лидеров для вашей компании. Игры, начатые из клуба, идут в его зачёт.",
    "Club name": "Название клуба",
    "Lost your club? Find it by its name": "Потеряли клуб? Найдите его по названию",
    "For members who signed in with a PIN on the club's page.": "Для участников, которые вошли с PIN-кодом на странице клуба.",
    "Your name in the club": "Ваше имя в клубе",
    "Find club": "Найти клуб",
    "e.g. Friday dice": "например, Пятничные кости",
    "Create club": "Создать клуб",
    "Club code": "Код клуба",
    "e.g. K7PX2M": "например, K7PX2M",
    "Open club": "Открыть клуб",
    "No club with that code. Check it and try again.": "Клуба с таким кодом нет. Проверьте код и попробуйте снова.",
    "Games started on this page count for the table.": "Игры, начатые на этой странице, идут в зачёт таблицы.",
    "New club game": "Новая игра клуба",
    "Type the names the same way each time; capital letters do not matter.": "Пишите имена каждый раз одинаково; заглавные буквы не важны.",
    "Invite friends to the club with this link:": "Пригласите друзей в клуб по этой ссылке:",
    "You already have a club with this name. Here it is.": "Клуб с таким названием у вас уже есть. Вот он.",
    "Unfinished club games": "Незаконченные игры клуба",
    "Saved after every move, in this browser.": "Сохраняются после каждого хода, в этом браузере.",
    "You get a link to send to the other players. They can also join from this page while you wait.":
        "Вы получите ссылку, которую нужно отправить остальным игрокам. Пока вы ждёте, они могут "
        "присоединиться и с этой страницы.",
    "Whoever opens this link sees the club and can start its games. Members sign in with their name and a PIN, "
    "so nobody else can play under their name online.":
        "Кто откроет эту ссылку, видит клуб и может начинать его игры. Члены клуба входят со своим именем и "
        "PIN-кодом, и онлайн под их именем больше никто играть не сможет.",
    # ----- a club's members (Backlog item 46) -----
    "You play as {name}.": "Вы играете как {name}.",
    "not signed in yet": "ещё не входил(а)",
    "Members": "Члены клуба",
    "signed in with a PIN: only they can play under that name online.":
        "вошёл с PIN-кодом: онлайн под этим именем может играть только он сам.",
    "Nobody yet. Add yourself below.": "Пока никого. Добавьте себя ниже.",
    "You are **{name}** in this club, on this browser.": "В этом клубе вы — **{name}** (в этом браузере).",
    "You are **{name}** in this club, on this phone.": "В этом клубе вы — **{name}** (на этом телефоне).",
    "Sign out": "Выйти",
    "This is me": "Это я",
    "Pick your name or type a new one, and a PIN of 4 to 8 digits. The first time, the PIN you type becomes "
    "yours; on another device, type the same PIN.":
        "Выберите своё имя или введите новое и PIN-код из 4–8 цифр. В первый раз введённый PIN станет "
        "вашим; на другом устройстве введите тот же PIN.",
    "PIN": "PIN-код",
    "Sign in": "Войти",
    "Change the list": "Изменить список",
    "Add a member": "Добавить в клуб",
    "Add": "Добавить",
    "A member forgot their PIN, or a name was added by mistake:":
        "Кто-то забыл PIN-код или имя добавлено по ошибке:",
    "Member": "Член клуба",
    "Pick a member": "Выберите имя",
    "Clear the PIN": "Сбросить PIN",
    "One moment…": "Секунду…",
    "Where do you play?": "Где играете?",
    "Waiting for players": "Ждут игроков",
    "Online club games you can join now.": "Онлайн-игры клуба, к которым можно присоединиться сейчас.",
    "Join {names} · {seated} of {capacity}": "Присоединиться: {names} · {seated} из {capacity}",
    "These are the games played in this browser. On another device, open a game by its full code, from the "
    "game’s menu.":
        "Это игры, сыгранные в этом браузере. На другом устройстве откройте игру по полному коду "
        "из её меню.",
    "Club: {name}": "Клуб: {name}",
    "Without a club": "Без клуба",
    "Delete": "Удалить",
    "Remove": "Убрать",
    "Keep the game": "Оставить игру",
    "Delete game {code} ({names})? It cannot be brought back.":
        "Удалить игру {code} ({names})? Вернуть её будет нельзя.",
    "Remove game {code} ({names}) from this list? The game stays for its players, and its link opens it again.":
        "Убрать игру {code} ({names}) из этого списка? Сама игра останется у игроков, и её ссылка "
        "откроет её снова.",
    "Home": "На главную",
    "Table": "Таблица",
    "No games yet. Start one, and the table fills in when it ends.": "Игр пока нет. Начните игру — таблица заполнится, когда она закончится.",
    "Player": "Игрок",
    "Rating": "Рейтинг",
    "Games": "Игры",
    "Wins": "Победы",
    "Average": "Среднее",
    "Best": "Лучший",
    "Everyone starts at 1000. Beating a stronger player earns more.": "Все начинают с 1000. Победа над сильным игроком даёт больше.",
    "Latest games": "Последние игры",
    # The API for apps (abaka/api.py)
    "This app and the server do not match. Update the app, or try again later.":
        "Версии приложения и сервера не совпадают. Обновите приложение или попробуйте позже.",
    "Something went wrong on the server. Please try again.": "На сервере что-то пошло не так. Попробуйте ещё раз.",
    # The phone app's own texts (mobile/, exported by tools/export_texts.py)
    "Cannot reach the server. Check your connection.": "Нет связи с сервером. Проверьте подключение.",
    "Connecting…": "Подключение…",
    'Give your friends the game code. They open it under "Open game".':
        "Сообщите друзьям код игры. Они открывают его в «Открыть игру».",
    'Give your friends the club code. They open it under "Open club".':
        "Сообщите друзьям код клуба. Они открывают его в «Открыть клуб».",
    "Games started here count for the table.": "Игры, начатые здесь, идут в зачёт таблицы.",
    "Back": "Назад",
}
