"""Non-root installer UI. The privileged helper repeats all checks independently."""
import json
from pathlib import Path
import subprocess

from PySide6.QtCore import QElapsedTimer, QProcess, QTimer, Qt
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QLineEdit, QProgressBar,
                               QStackedWidget, QWidget)
from storage import INSTALLER, Refused, check_user, disks, select, validate
from widgets import box, button, card, divider, forget, header, label, scroll

LEFT = Qt.AlignmentFlag.AlignLeft


def field(title, example="", *, secret=False):
    column = box(gap=5)
    column.addWidget(label(title, "small", wrap=False))
    edit = QLineEdit()
    edit.setPlaceholderText(example)
    edit.setMaxLength(128 if secret else 63)
    edit.setAccessibleName(title)
    if secret:
        edit.setEchoMode(QLineEdit.EchoMode.Password)
        edit.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
    column.addWidget(edit)
    return column, edit


class Wizard(QStackedWidget):
    def __init__(self, hub):
        super().__init__()
        self.hub = hub
        self.running = False
        self.selected = None
        self.group = QButtonGroup(self)
        self.process = None
        self.complete = False
        self.failure = ""
        self.payload = None
        self.elapsed = QElapsedTimer()
        self.clock = QTimer(self)
        self.clock.setInterval(1000)
        self.clock.timeout.connect(self.update_time)
        self.addWidget(scroll(self.disk_screen()))
        self.addWidget(scroll(self.user_screen()))
        self.addWidget(scroll(self.review_screen()))
        self.addWidget(scroll(self.result_screen()))

    def enter(self):
        if self.currentIndex() == 0:
            self.refresh_disks()

    def goto(self, n):
        self.setCurrentIndex(n)
        self.currentWidget().verticalScrollBar().setValue(0)
        if n == 0:
            self.refresh_disks()
        elif n == 1:
            self.username.setFocus()
        elif n == 2:
            self.confirm.setFocus()

    def disk_screen(self):
        page = QWidget()
        layout = box(page, gap=15, pad=(32, 24, 32, 22))
        layout.addLayout(header("Куда установить?", "01   /   03"))
        layout.addWidget(label("Выбери пустой внутренний диск от 24 ГиБ. Установщик займёт его целиком. "
                               "Диски с разделами недоступны для выбора."))
        self.disk_list = box(gap=9)
        layout.addLayout(self.disk_list)
        self.disk_note = label(name="warning")
        layout.addWidget(self.disk_note)
        layout.addStretch()
        layout.addWidget(label("Разметка GPT   ·   EFI 1 ГиБ   ·   Остальное под систему ext4", "small"))
        layout.addWidget(divider())
        line = box(row=True)
        line.addWidget(button("Обновить список", self.refresh_disks))
        line.addStretch()
        self.next = button("Далее   →", self.to_user, "primary")
        self.next.setEnabled(False)
        line.addWidget(self.next)
        layout.addLayout(line)
        return page

    def refresh_disks(self):
        self.selected = None
        self.next.setEnabled(False)
        self.disk_note.clear()
        for b in self.group.buttons():
            self.group.removeButton(b)
        forget(self.disk_list)
        if not Path("/sys/firmware/efi/efivars").is_dir():
            self.disk_note.setText("Для установки требуется загрузка в режиме UEFI.")
            return
        try:
            candidates = disks()
        except (OSError, ValueError, subprocess.SubprocessError, KeyError):
            self.disk_note.setText("Не удалось прочитать список носителей. Проверь подключение.")
            return
        for drive in candidates:
            if drive.reason:
                self.disk_list.addWidget(label(f"{drive.description}\n{drive.reason}", "small"))
            else:
                option = button(drive.description, lambda d=drive: self.choose(d), "disk")
                option.setCheckable(True)
                self.group.addButton(option)
                self.disk_list.addWidget(option)
        if not self.group.buttons():
            self.disk_note.setText("Подходящих дисков нет. Подключи отдельный пустой диск и обнови список.")

    def choose(self, disk):
        self.selected = disk
        self.next.setEnabled(True)

    def to_user(self):
        if self.selected is not None:
            self.goto(1)

    def user_screen(self):
        page = QWidget()
        layout = box(page, gap=12, pad=(32, 22, 32, 20))
        layout.addLayout(header("Учётная запись", "02   /   03"))
        row = box(row=True, gap=16)
        col, self.username = field("Логин", "Например, ivan")
        self.username.setMaxLength(31)
        row.addLayout(col, 1)
        col, self.hostname = field("Имя компьютера")
        self.hostname.setText("larplinux")
        row.addLayout(col, 1)
        layout.addLayout(row)
        row = box(row=True, gap=16)
        col, self.password = field("Пароль пользователя", "Не менее 12 символов", secret=True)
        row.addLayout(col, 1)
        col, self.repeat = field("Повтори пароль", secret=True)
        row.addLayout(col, 1)
        layout.addLayout(row)
        self.encrypt = QCheckBox("Зашифровать системный раздел с помощью LUKS2")
        self.encrypt.setChecked(True)
        layout.addWidget(self.encrypt)
        self.phrase_fields = QWidget()
        row = box(self.phrase_fields, row=True, gap=16)
        col, self.phrase = field("Отдельный пароль диска", "От 12 символов, раскладка US", secret=True)
        row.addLayout(col, 1)
        col, self.again = field("Повтори пароль диска", secret=True)
        row.addLayout(col, 1)
        layout.addWidget(self.phrase_fields)
        self.encrypt.toggled.connect(self.toggle_luks)
        self.security_note = label(name="small")
        layout.addWidget(self.security_note)
        self.toggle_luks(True)
        self.user_error = label(name="warning")
        layout.addWidget(self.user_error)
        layout.addStretch()
        row = box(row=True)
        row.addWidget(button("←   Диск", self.reset_user))
        row.addStretch()
        row.addWidget(button("Проверить   →", self.review, "primary"))
        layout.addLayout(row)
        return page

    def reset_user(self):
        self.clear_secrets()
        self.user_error.clear()
        self.goto(0)

    def clear_secrets(self):
        for edit in (self.password, self.repeat, self.phrase, self.again, self.confirm):
            edit.clear()
        self.consent.setChecked(False)

    def toggle_luks(self, enabled):
        self.phrase_fields.setVisible(enabled)
        if not enabled:
            self.phrase.clear()
            self.again.clear()
        self.security_note.setText(
            "Пароль диска вводится при каждом включении. Если забыть его, данные будут потеряны."
            if enabled else "Без шифрования любой человек с физическим доступом сможет прочитать диск.")

    def request(self):
        if self.password.text() != self.repeat.text() or self.phrase.text() != self.again.text():
            raise Refused("Пароли в одной из пар не совпадают.")
        if self.selected is None:
            raise Refused("Сначала выбери диск.")
        return dict(disk=self.selected.name, identity=self.selected.identity,
                    username=self.username.text(), hostname=self.hostname.text(),
                    password=self.password.text(), encrypted=self.encrypt.isChecked(),
                    passphrase=self.phrase.text(), confirmation=self.confirm.text(),
                    acknowledged=self.consent.isChecked())

    def review(self):
        try:
            request = self.request()
            check_user(*(request[k] for k in ("username", "hostname", "password", "encrypted", "passphrase")))
        except (Refused, UnicodeError) as error:
            self.user_error.setText(str(error) if isinstance(error, Refused) else "Проверь символы в полях.")
            return
        self.user_error.clear()
        self.review_error.clear()
        self.confirm.clear()
        self.consent.setChecked(False)
        self.target.setText(self.selected.description)
        mode = "С шифрованием LUKS2" if request["encrypted"] else "Без шифрования"
        self.summary.setText(f"{request['username']}@{request['hostname']}     ·     {mode}\n"
                             "CachyOS     ·     Xfce     ·     systemd-boot     ·     Москва (UTC+3)")
        self.prompt.setText(f"Для подтверждения введи  {self.selected.confirmation}")
        self.armed()
        self.goto(2)

    def review_screen(self):
        page = QWidget()
        layout = box(page, gap=13, pad=(32, 24, 32, 22))
        layout.addLayout(header("Проверь перед записью", "03   /   03"))
        panel, content = card(pad=18)
        self.target = label(name="mid")
        self.summary = label()
        content.addWidget(self.target)
        content.addWidget(self.summary)
        layout.addWidget(panel)
        layout.addWidget(label("Данные на диске будут потеряны. Автопроверка может не распознать часть данных. "
                               "Сверь модель и объём диска.", "warning"))
        self.consent = QCheckBox("Я проверил диск и разрешаю удалить всё его содержимое")
        self.consent.toggled.connect(self.armed)
        layout.addWidget(self.consent)
        self.prompt = label(name="meta")
        layout.addWidget(self.prompt)
        self.confirm = QLineEdit()
        self.confirm.setMaxLength(48)
        self.confirm.setPlaceholderText("Введи подтверждение в раскладке US")
        self.confirm.setAccessibleName("Подтверждение записи")
        self.confirm.textChanged.connect(self.armed)
        layout.addWidget(self.confirm)
        self.review_error = label(name="warning")
        layout.addWidget(self.review_error)
        layout.addStretch()
        line = box(row=True)
        line.addWidget(button("←   Назад", lambda: self.goto(1)))
        line.addStretch()
        self.commit = button("Стереть диск и установить", self.begin, "danger")
        self.commit.setEnabled(False)
        line.addWidget(self.commit)
        layout.addLayout(line)
        return page

    def armed(self, *_):
        self.commit.setEnabled(self.selected is not None and not self.running and self.consent.isChecked()
                               and self.confirm.text() == self.selected.confirmation)

    def begin(self):
        if self.running or not self.commit.isEnabled() or self.currentIndex() != 2:
            return
        try:
            obj = self.request()
            validate(obj)
            select(disks(), obj)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            self.review_error.setText(str(error) if isinstance(error, Refused) else "Проверь диск ещё раз.")
            self.commit.setEnabled(False)
            return
        self.payload = json.dumps(obj).encode("utf-8")
        self.running = True
        self.complete = False
        self.failure = ""
        self.clear_secrets()
        self.finished_action.hide()
        self.result_title.setText("Установка LarpLinux")
        self.status.setText("Проверяю доступ к диску")
        self.hint.setText("Не выключай компьютер и не отключай носитель. Окно можно свернуть.")
        self.bar.setValue(0)
        self.percent.setText("0%")
        self.elapsed.start()
        self.update_time()
        self.clock.start()
        self.goto(3)
        self.process = QProcess(self)
        self.process.setStandardErrorFile(QProcess.nullDevice())
        self.process.started.connect(self.started)
        self.process.readyReadStandardOutput.connect(self.read)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.process_error)
        self.process.start("/usr/bin/systemd-inhibit",
                           ["--what=sleep:shutdown", "--mode=block", "--who=LarpLinux",
                            "--why=Установка системы", "/usr/bin/pkexec", "--disable-internal-agent", str(INSTALLER)])

    def started(self):
        self.process.write(self.payload)
        self.payload = None
        self.process.closeWriteChannel()

    def update_time(self):
        if self.elapsed.isValid():
            minutes, seconds = divmod(self.elapsed.elapsed() // 1000, 60)
            self.duration.setText(f"{minutes:02}:{seconds:02}")

    def read(self):
        while self.process.canReadLine():
            try:
                line = json.loads(bytes(self.process.readLine()))
                percent = int(line["percent"])
                if percent < 0:
                    self.failure = line["message"]
                elif percent <= 100:
                    self.bar.setValue(percent)
                    self.percent.setText(f"{percent}%")
                    self.status.setText(line["message"])
                    self.complete = percent == 100
            except (KeyError, ValueError, TypeError):
                continue

    def process_error(self, code):
        if code == QProcess.ProcessError.FailedToStart:
            self.failure = "Не удалось запустить установщик."
            self.finished(1)

    def finished(self, code, *_):
        self.clock.stop()
        self.update_time()
        self.payload = None
        self.read()
        self.running = False
        if code == 0 and self.complete and not self.failure:
            self.result_title.setText("LarpLinux установлена")
            self.status.setText("Загрузи компьютер с нового диска.")
            self.hint.setText("Выключи компьютер, извлеки установочный носитель и включи его снова. "
                              "Если потребуется, выбери новый диск в меню загрузки UEFI.")
            self.finished_action.setText("Выключить компьютер")
        else:
            self.complete = False
            self.result_title.setText("Установка остановлена")
            self.status.setText(self.failure or "Сбой запуска или недостаточно прав для установки.")
            self.hint.setText("Если началась разметка, на диске могли остаться изменения. "
                              "Режим Live продолжает работать.")
            self.finished_action.setText("К выбору диска")
        self.finished_action.show()

    def result_screen(self):
        page = QWidget()
        layout = box(page, pad=(42, 34, 42, 34))
        layout.addStretch()
        row = box(row=True)
        self.result_title = label(name="title")
        self.duration = label(name="meta", wrap=False)
        row.addWidget(self.result_title, 1)
        row.addWidget(self.duration)
        layout.addLayout(row)
        row = box(row=True)
        self.status = label()
        self.percent = label("0%", "success", wrap=False)
        row.addWidget(self.status, 1)
        row.addWidget(self.percent)
        layout.addLayout(row)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        layout.addWidget(self.bar)
        self.hint = label(name="small")
        layout.addWidget(self.hint)
        layout.addSpacing(10)
        self.finished_action = button("", self.after, "primary")
        layout.addWidget(self.finished_action, 0, LEFT)
        layout.addStretch()
        return page

    def after(self):
        if self.complete:
            QProcess.startDetached("/usr/bin/systemctl", ["poweroff"])
        else:
            self.goto(0)
