"""LarpLinux desktop hub. Runs as the signed-in user, never as root."""
from pathlib import Path
import os
import platform
import random
import subprocess
import sys

# The launcher runs python -IB. Never import from the user's current directory.
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from catalog import TOPICS, PICTURES, launch_args, media, personal
import desktop
from storage import live_session


def caption():
    topic = random.choice(tuple(TOPICS.values()))
    print(f"{topic[0]}  /  LarpLinux\n{random.choice(topic[2])}")


if __name__ == "__main__":
    if "--meme" in sys.argv:
        caption()
        raise SystemExit(0)
    if "--session" in sys.argv:
        try:
            desktop.configure_session()
        except (OSError, subprocess.SubprocessError):
            pass
        if not live_session() and (desktop.SETTINGS / "skip-welcome").exists():
            raise SystemExit(0)

from PySide6.QtCore import QFileSystemWatcher, QProcess, Qt
from PySide6.QtGui import QFont, QImageReader, QPixmap
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QMainWindow, QMessageBox,
                               QSizePolicy, QStackedWidget, QWidget)
from widgets import STYLE, box, button, card, divider, header, label, scroll

LEFT = Qt.AlignmentFlag.AlignLeft
CENTER = Qt.AlignmentFlag.AlignCenter


def start(command):
    if not QProcess.startDetached(command[0], command[1:])[0]:
        QMessageBox.warning(None, "LarpLinux", "Не удалось открыть приложение.")


def open_folder(directory):
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        start(["/usr/bin/thunar", str(directory)])
    except OSError:
        QMessageBox.warning(None, "LarpLinux", "Не удалось открыть каталог.")


class Library(QWidget):
    def __init__(self):
        super().__init__()
        self.active = None
        self.index = 0
        self.items = []
        self.watch = QFileSystemWatcher(self)
        self.watch.directoryChanged.connect(self.refresh)
        layout = box(self, gap=18, pad=(32, 22, 32, 24))
        layout.addLayout(header("Коллекция", "ЛОКАЛЬНЫЕ ФАЙЛЫ"))
        main = box(row=True, gap=18)
        layout.addLayout(main, 1)
        menu = box(gap=5)
        self.group = QButtonGroup(self)
        self.buttons = {}
        for i, (key, (name, _, _)) in enumerate(TOPICS.items(), 1):
            b = button(f"{i:02}    {name}", lambda k=key: self.select(k), "topic")
            b.setCheckable(True)
            b.setMinimumWidth(180)
            self.group.addButton(b)
            self.buttons[key] = b
            menu.addWidget(b)
        menu.addStretch()
        menu.addWidget(button("Мои файлы   ↗", self.files))
        main.addLayout(menu)
        panel, content = card(pad=24, gap=10)
        main.addWidget(panel, 1)
        heading = box(row=True)
        self.title = label(name="meta", wrap=False)
        self.counter = label(name="meta", wrap=False)
        heading.addWidget(self.title)
        heading.addStretch()
        heading.addWidget(self.counter)
        content.addLayout(heading)
        self.story = label(name="meme")
        self.story.setMinimumHeight(135)
        self.story.setMinimumWidth(200)
        self.story.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.story.setAlignment(Qt.AlignmentFlag.AlignVCenter | LEFT)
        content.addWidget(self.story, 1)
        self.picture = label()
        self.picture.setAlignment(CENTER)
        self.picture.setMinimumSize(200, 150)
        self.picture.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        content.addWidget(self.picture, 1)
        self.message = label(name="small")
        content.addWidget(self.message)
        bottom = box(row=True, gap=8)
        self.action = button("Открыть", self.open, "primary")
        self.wall = button("На фон", self.wallpaper)
        bottom.addWidget(self.action)
        bottom.addWidget(self.wall)
        bottom.addStretch()
        bottom.addWidget(button("←", lambda: self.shift(-1)))
        bottom.addWidget(button("→", lambda: self.shift(1)))
        content.addLayout(bottom)
        layout.addWidget(label("Положи фото или видео в папку выбранной темы. Новые файлы появятся здесь автоматически.", "small"))
        self.select(next(iter(TOPICS)))

    def files(self):
        open_folder(personal() / self.active)
        self.observe()

    def observe(self):
        if self.watch.directories():
            self.watch.removePaths(self.watch.directories())
        folder = personal() / self.active
        if folder.is_dir() and not folder.is_symlink():
            self.watch.addPath(str(folder))

    def select(self, key):
        self.active = key
        self.buttons[key].setChecked(True)
        self.observe()
        self.refresh()

    def refresh(self, *_):
        self.index = 0
        self.items = [*media(self.active), *TOPICS[self.active][2]]
        self.render()

    def shift(self, step):
        self.index = (self.index + step) % len(self.items)
        self.render()

    def render(self):
        name, accent, _ = TOPICS[self.active]
        self.title.setText(name.upper())
        self.title.setStyleSheet(f"color: {accent}")
        self.counter.setText(f"{self.index + 1:02}  /  {len(self.items):02}")
        item = self.items[self.index]
        file = isinstance(item, Path)
        image = file and item.suffix.lower() in PICTURES
        self.story.setVisible(not image)
        self.picture.setVisible(image)
        self.wall.setVisible(image)
        self.action.setText(("Открыть" if image else "Смотреть  ▶") if file else "Скопировать")
        self.action.setEnabled(True)
        self.wall.setEnabled(True)
        self.message.clear()
        if image:
            reader = QImageReader(str(item))
            reader.setAutoTransform(True)
            size = reader.size()
            if size.isValid() and size.width() * size.height() <= 40_000_000:
                reader.setScaledSize(size.scaled(420, 192, Qt.AspectRatioMode.KeepAspectRatio))
                pixmap = QPixmap.fromImage(reader.read())
            else:
                pixmap = QPixmap()
            if pixmap.isNull():
                self.picture.setText("Недоступное изображение")
                self.wall.setEnabled(False)
            else:
                self.picture.setPixmap(pixmap)
        elif file:
            self.story.setText(item.stem[:64])
            self.message.setText("Видео   /   " + item.suffix.upper().lstrip("."))
        else:
            self.story.setText(item)

    def open(self):
        item = self.items[self.index]
        if isinstance(item, Path):
            if item.is_file() and not item.is_symlink():
                start(launch_args(item))
            else:
                self.refresh()
        else:
            QApplication.clipboard().setText(item)
            self.message.setText("Текст скопирован")

    def wallpaper(self):
        item = self.items[self.index]
        try:
            if isinstance(item, Path) and item.is_file() and not item.is_symlink():
                desktop.set_wallpaper(item)
                self.message.setText("Фон рабочего стола изменён")
        except (OSError, subprocess.SubprocessError):
            self.message.setText("Не удалось изменить фон Xfce")


class Home(QWidget):
    def __init__(self, hub):
        super().__init__()
        self.hub = hub
        self.tip = 0
        layout = box(self, pad=(32, 24, 32, 20), gap=22)
        top = box(row=True, gap=22)
        layout.addLayout(top)
        left = box(gap=9)
        top.addLayout(left, 6)
        left.addWidget(label("ARCH LINUX   /   X86_64", "meta"))
        left.addWidget(label("Твой ход.", "hero"))
        note = ("Система запущена с носителя. Попробуй её или установи на пустой диск."
                if hub.live else "Система установлена. Здесь можно настроить рабочий стол и открыть свою коллекцию.")
        left.addWidget(label(note))
        left.addSpacing(6)
        quick = box(row=True, gap=10)
        if hub.live:
            quick.addWidget(button("Установить LarpLinux   →", lambda: hub.go(2), "primary"))
        else:
            quick.addWidget(button("Настроить Xfce   ↗", lambda: start(["/usr/bin/xfce4-settings-manager"]), "primary"))
        quick.addWidget(button("Терминал", lambda: start(["/usr/bin/xfce4-terminal"])))
        quick.addStretch()
        left.addLayout(quick)
        left.addStretch()
        panel, right = card(pad=18, gap=11)
        top.addWidget(panel, 4)
        right.addWidget(label("СИСТЕМА", "meta"))
        kernel = platform.release() if sys.platform == "linux" else "linux-cachyos"
        for key, value in (("Ядро", kernel), ("Рабочий стол", "Xfce"), ("Раскладка", "Alt + Shift")):
            line = box(row=True, gap=10)
            line.addWidget(label(key, "small", wrap=False))
            line.addStretch()
            line.addWidget(label(value, "", wrap=False))
            right.addLayout(line)
        right.addWidget(divider())
        right.addWidget(button("Сетевые подключения   ↗", lambda: start(["/usr/bin/nm-connection-editor"]), "text"))
        tile, story = card(gap=10, pad=(22, 17, 22, 17))
        layout.addWidget(tile, 1)
        title = box(row=True)
        self.topic = label(name="meta", wrap=False)
        title.addWidget(self.topic)
        title.addStretch()
        title.addWidget(button("В коллекцию   ↗", self.collection, "text"))
        story.addLayout(title)
        line = box(row=True, gap=18)
        self.quote = label(name="meme")
        self.quote.setMinimumHeight(58)
        line.addWidget(self.quote, 1)
        line.addWidget(button("→", self.another))
        story.addLayout(line, 1)
        self.another()
        if not hub.live:
            option = QCheckBox("Открывать при входе")
            option.setChecked(not (desktop.SETTINGS / "skip-welcome").exists())
            option.toggled.connect(self.autostart)
            layout.addWidget(option, 0, LEFT)

    def another(self):
        self.current = tuple(TOPICS)[self.tip % len(TOPICS)]
        name, accent, captions = TOPICS[self.current]
        self.topic.setText(name.upper())
        self.topic.setStyleSheet(f"color: {accent}")
        self.quote.setText(captions[(self.tip // len(TOPICS)) % len(captions)])
        self.tip += 1

    def collection(self):
        self.hub.go(1)
        self.hub.library.select(self.current)

    def autostart(self, checked):
        marker = desktop.SETTINGS / "skip-welcome"
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            if checked:
                marker.unlink(missing_ok=True)
            else:
                marker.touch()
        except OSError:
            QMessageBox.warning(self, "LarpLinux", "Не удалось сохранить настройку.")


class Hub(QMainWindow):
    def __init__(self, live):
        super().__init__()
        self.live = live
        self.setWindowTitle("LarpLinux")
        self.setMinimumSize(748, 480)
        available = QApplication.primaryScreen().availableGeometry()
        self.resize(min(960, available.width() - 24), min(632, available.height() - 52))
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        layout = box(root, gap=0)
        bar = box(row=True, gap=5, pad=(30, 16, 30, 16))
        layout.addLayout(bar)
        title = label("LarpLinux", "wordmark", wrap=False)
        title.setTextFormat(Qt.TextFormat.RichText)
        title.setText('<span style="color:#bef461">Larp</span>Linux')
        bar.addWidget(title)
        bar.addSpacing(34)
        self.menu = QButtonGroup(self)
        for i, text in enumerate(["Обзор", "Коллекция"] + (["Установка"] if live else [])):
            nav = button(text, lambda page=i: self.go(page), "nav")
            nav.setCheckable(True)
            self.menu.addButton(nav, i)
            bar.addWidget(nav)
        bar.addStretch()
        bar.addWidget(label("●  LIVE" if live else "●  XFCE", "badge", wrap=False))
        layout.addWidget(divider())
        self.pages = QStackedWidget()
        self.library = Library()
        self.home = Home(self)
        self.pages.addWidget(scroll(self.home))
        self.pages.addWidget(scroll(self.library))
        self.wizard = None
        if live:
            sys.path.insert(0, str(HERE / "live"))
            from wizard import Wizard
            self.wizard = Wizard(self)
            self.pages.addWidget(self.wizard)
        layout.addWidget(self.pages, 1)
        layout.addWidget(divider())
        footer = box(row=True, pad=(32, 12, 32, 12))
        footer.addWidget(label("Создатель  ·  Иван Бог Сони", "small"))
        footer.addStretch()
        footer.addWidget(label("LarpLinux   /   Rolling", "small", wrap=False))
        layout.addLayout(footer)
        self.go(0)

    def go(self, index):
        self.menu.button(index).setChecked(True)
        self.pages.setCurrentIndex(index)
        if index == 2:
            self.wizard.enter()
        elif index == 1:
            self.library.refresh()

    def closeEvent(self, event):
        if self.wizard and self.wizard.running:
            event.ignore()
            return
        super().closeEvent(event)


def main():
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        raise SystemExit("Запускай LarpLinux от обычного пользователя.")
    app = QApplication(sys.argv)
    app.setApplicationName("LarpLinux")
    app.setStyle("Fusion")
    app.setFont(QFont("Inter Variable", 10))
    app.setStyleSheet(STYLE)
    window = Hub(live_session())
    if "--library" in sys.argv:
        window.go(1)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
