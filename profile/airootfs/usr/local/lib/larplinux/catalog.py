"""Offline LarpLinux library. File names double as stable import directories."""
from pathlib import Path
import os
import random

# (directory, display name, accent, original short captions)
TOPICS = {
    "chess": ("Шахматы", "#c0f769", (
        "Я всё просчитал на 12 ходов вперёд.\nОн сходил по-другому.",
        "Зевнул ферзя. Сижу с лицом человека, который только что начал атаку.",
        "Шахматный движок пишет «−9». Это мой рейтинг ауры?",
        "У меня был план на эндшпиль. До эндшпиля я не дошёл.",
    )),
    "mentalist": ("Менталист", "#ffcb75", (
        "Я знаю, что ты сделал.\nТы снова не читал вывод pacman.",
        "Я раскрыл дело за две секунды. Caps Lock был включён.",
        "Патрик Джейн заметил бы всё. Я заметил, что чай остыл.",
        "Он сказал «я ничего не менял» и отвёл взгляд от .bashrc.",
    )),
    "dexter": ("Декстер", "#ff847c", (
        "У меня есть кодекс.\nСначала бэкап, потом эксперимент.",
        "Днём я чиню баги. Ночью изучаю, кто их написал. Это я.",
        "На месте происшествия остался один отпечаток. git blame.",
        "Весь день изображал обычного человека. Дома открыл журнал ядра.",
    )),
    "joe-goldberg": ("Джо Голдберг", "#85dfbe", (
        "Я открыл браузер за одной вещью.\nИ вот ты снова здесь. ArchWiki.",
        "У тебя 43 открытые вкладки. Но я знаю, какая из них играет музыку.",
        "Казалось, мы расстались навсегда. А потом я увидел тебя в корзине.",
        "Ты оставила закладку в книге. Я оставил 89 в Firefox.",
    )),
    "mr-robot": ("Мистер Робот", "#ff808e", (
        "Худи. Тёмная комната. Три терминала.\nМеняю часовой пояс.",
        "Смотрю в терминал уже 20 минут. Он тоже ждёт, когда я нажму Enter.",
        "Хакерская музыка на максимуме. Ввожу пароль от своего Wi-Fi.",
        "Единственный, кто знает моё настоящее имя, — whoami.",
    )),
    "rick-and-morty": ("Рик и Морти", "#92ceff", (
        "В этой вселенной всё работает.\nМорти, сохрани конфиг.",
        "Открыл портал на второй рабочий стол. Там тоже 17 терминалов.",
        "Где-то во вселенной я лёг спать до обновления ядра.",
        "Пять минут на настройку панели. Прошло три измерения.",
    )),
}
PICTURES = {".png", ".jpg", ".jpeg", ".webp"}
MOVIES = {".mp4", ".webm", ".mkv"}
SYSTEM = Path("/usr/local/share/larplinux/media")
PLAYER = ("/usr/bin/mpv", "--no-config", "--load-scripts=no", "--ytdl=no",
          "--access-references=no", "--load-unsafe-playlists=no", "--sub-auto=no",
          "--audio-file-auto=no", "--autoload-files=no")


def personal():
    return Path.home() / "LarpLinux"


def matching_header(ext, header):
    """Reject renamed playlists, HTML and scripts. This is not a full decoder."""
    valid = {
        ".png": header.startswith(b"\x89PNG\r\n\x1a\n"),
        ".jpg": header.startswith(b"\xff\xd8\xff"),
        ".jpeg": header.startswith(b"\xff\xd8\xff"),
        ".webp": header.startswith(b"RIFF") and header[8:12] == b"WEBP",
        ".mp4": header[4:8] == b"ftyp",
        ".webm": header.startswith(b"\x1aE\xdf\xa3"),
        ".mkv": header.startswith(b"\x1aE\xdf\xa3"),
    }
    return valid.get(ext.lower(), False)


def readable(path):
    try:
        if (path.is_symlink() or path.parent.is_symlink() or path.name.startswith(".")
                or path.suffix.lower() not in PICTURES | MOVIES or not path.is_file()):
            return False
        with path.open("rb") as stream:
            return matching_header(path.suffix, stream.read(32))
    except OSError:
        return False


def media(topic):
    if topic not in TOPICS:
        raise ValueError("Неизвестный раздел")
    result = []
    for base in (personal(), SYSTEM):
        folder = base / topic
        if folder.is_symlink() or not folder.is_dir():
            continue
        try:
            for path in sorted(folder.iterdir(), key=lambda p: p.name.casefold()):
                if (not path.name.startswith(".") and not path.is_symlink()
                        and path.suffix.lower() in PICTURES | MOVIES and path.is_file()):
                    result.append(path)
        except OSError:
            continue
    return result


def launch_args(path):
    # No shell, external tracks, online video resolver or player plug-ins.
    return [*PLAYER, "--image-display-duration=inf", "--keep-open=yes", "--", os.fspath(path.absolute())]


def feed_args():
    # Mix all locally available themes. Bound the argv size even for a huge collection.
    pool = [p for topic in TOPICS for p in media(topic)]
    random.shuffle(pool)
    paths = []
    length = 0
    for path in pool:
        if not readable(path):
            continue
        name = os.fspath(path.absolute())
        length += len(os.fsencode(name)) + 1
        if length > 96 * 1024:
            break
        paths.append(name)
        if len(paths) == 256:
            break
    if not paths:
        return []
    return [*PLAYER, "--fullscreen", "--loop-playlist=inf", "--image-display-duration=6",
            "--input-conf=/usr/local/share/larplinux/feed.conf", "--osd-playing-msg=↑ ↓   Лента     Esc   Выход",
            "--", *paths]
