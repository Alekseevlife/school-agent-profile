#!/usr/bin/env python3
"""Codex lifecycle gates for explicitly scoped Git changes."""
# Эта версия опубликована через школьный контур SSH-подписей.
# 2026-11-26: блокер требует внешнего препятствия. Разрешённые коммит, пуш, сообщение Джарвису и повторную проверку выполняй сам.
from difflib import SequenceMatcher
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys

EMPTY = hashlib.sha256().hexdigest()
GATES = {"review": "проверка diff", "live": "живая проверка", "commit": "коммит"}


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, *args], stderr=subprocess.DEVNULL, timeout=15)


def snapshot(root, base):
    diff = git(root, "diff", "--binary", "--no-ext-diff", base, "--")
    untracked = git(root, "ls-files", "--others", "--exclude-standard", "-z")
    digest = hashlib.sha256(diff)
    for name in sorted(filter(None, untracked.split(b"\0"))):
        path = Path(root, os.fsdecode(name))
        if path.is_symlink():
            digest.update(os.fsencode(os.readlink(path)))
        elif path.is_file():
            with path.open("rb") as handle:
                digest.update(hashlib.file_digest(handle, "sha256").digest())
        digest.update(b"\0" + name + b"\0")
    return digest.hexdigest()


def state_file(root):
    cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "codex-delivery"
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    return cache / (hashlib.sha256(os.fsencode(root)).hexdigest() + ".json")


def save(path, state):
    temp = path.with_suffix(f".{os.getpid()}.tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False))
    temp.replace(path)


def profile_has_disney_rules():
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        with (home / "AGENTS.md").open(encoding="utf-8") as handle:
            rules = handle.read(32768)
    except (OSError, UnicodeError):
        return False
    return ("Режимы Disney в личном Codex" in rules
            and "disney/references/codex-workflow.md" in rules
            and "disney/references/visual-design.md" in rules)


def route_disney(prompt):
    text = prompt.strip()
    if not text or text.startswith((
        "Stop hook feedback:", "This session is being continued",
        "<task-notification>", "<hook_prompt ",
    )):
        return
    voice = text.casefold().startswith("[голосовое сообщение сергея")
    words = re.findall(r"\b[a-zа-яё]{5,7}\b", text.casefold())
    named = any(SequenceMatcher(None, name, word).ratio() >= 5 / 6
                for word in words for name in ("дисней", "диснея", "диснею", "диснеем", "disney"))
    ui_change = (
        re.search(r"\b(?:экран|интерфейс|страниц|дашборд|ui\b)\w*", text, re.I)
        and re.search(r"\b(?:создай|переделай|переработай|измени|добавь|размести|оформи|нарисуй|сделай)\b", text, re.I)
    )
    if profile_has_disney_rules():
        context = (
            "Выбери режим Disney по AGENTS.md. Стандартный или осторожный даже без слова Disney: "
            "сразу в план свежую независимую приёмку и для правки кода или конфига два ревью. "
            "Трекер вызывай напрямую, без обёрток. "
            "В многошаговой или неоднозначной задаче Постановщик ТЗ — sergey_spec_planner. "
            + ("Это голосовая расшифровка. " if voice else "")
            + ("Возможный явный вызов Disney. " if named else "")
            + ("Примени «Визуал по смыслу задачи» к изменению экрана. " if ui_change else "")
        )
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit", "additionalContext": context.strip(),
        }}, ensure_ascii=False))
        return
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "UserPromptSubmit",
        "additionalContext": (
            ("Распознана голосовая расшифровка Сергея. Примени «Сначала ТЗ себе» ниже, "
             "даже если это разговорный вопрос или обрывок. Исключение — только одна очевидная "
             "простая команда без нюансов. Собери ТЗ молча, а в финале явно сверь критерии. "
             if voice else "") +
            ("Возможный явный вызов Disney: учитывай опечатку, форму слова и голосовую расшифровку. "
             "Если по смыслу Сергей просит применить этот процесс, используй Disney сразу и выбирай "
             "масштаб по самой задаче. Не уточняй написание. "
             if named else "") +
            ("Дизайн-проход Disney: если задача меняет видимую структуру экрана, до реализации "
             "запиши в план бриф и отдельные роли UI-дизайнера, Фантазёра, UX-ревьюера и Проверяющего. "
             "При наличии подагентов поручай дизайн отдельному UI-дизайнеру. На первой рабочей "
             "версии запусти Фантазёра и UX-ревьюера как независимые параллельные проверки, дождись "
             "их результатов, внеси подтверждённые правки и пройди финальную приёмку. "
             "Для нужных визуалов Директор сам составляет промпт и использует доступный ImageGen. "
             "Если подагентов нет, выполни и явно назови отдельные проходы. "
             if ui_change else "") +
            (
            "Disney: применяй с начала этой задачи, даже если пользователь не назвал Disney. "
            "Перед первым действием определи конечный результат глазами пользователя, "
            "где он его увидит и каким наблюдением подтвердишь. Для вопроса, статуса или "
            "короткой проверки пройди этот цикл кратко. "
            "Сначала ТЗ себе: для запроса Сергея сложнее одной простой команды, особенно голосового, "
            "сформулируй цель и нужный Сергею результат, 3–5 критериев «Сергей делает X → видит Y», "
            "применимые края (пусто, ошибка, битые данные, телефон), что нельзя трогать и живой способ проверки. "
            "Собери ТЗ молча: не показывай Сергею и не согласовывай. Сам принимай обратимые решения. "
            "О смысле задай один вопрос только при двух существенно разных толкованиях и высокой цене ошибки. "
            "Пройди все применимые критерии через обычный вход. В финале дай факт по каждому критерию: "
            "«Факт: …» с наблюдением или «Не проверено: …» с конкретной причиной. "
            "Для многошаговой или неоднозначной "
            "задачи сначала используй роль Постановщика ТЗ (sergey_spec_planner), "
            "запиши в общий план результат, приёмку и допустимые допущения. "
            "Если делегирование недоступно или исключено, выполни роли отдельными проходами. "
            "Перед финалом отдельно проверь исходные критерии по свежему результату обычного входа. "
            "Уточнение пользователя "
            "применяй к открытой задаче и продолжай с доступного шага. "
            "Безопасное обратимое в рамках запроса выполни сразу, без ОК. "
            "Если буквальное выполнение прямой команды опасно, сам выполни безопасную версию, "
            "которая даёт нужный результат в пределах прав: просмотр, копию, черновик или dry-run "
            "с выполнением безопасной части. Проверь её и кратко сообщи, что сделано и что можно расширить. "
            "Если нет разрешения на необратимое, расходы, отправку людям или изменение прода, "
            "не делай этот шаг: сначала закончи независимое, затем в финале дай dry-run «было → станет» "
            "и «БЛОКЕР: факт | Нужно: действие». Явные ограничения сохраняй. "
            "Если задача — подготовить отправку или выкладку без выполнения, покажи готовый текст "
            "и dry-run «было → станет», не проси снять запрет. "
            "Отделяй наблюдаемую приёмку от прогноза и проверки части пути. "
            "После выполнения проверь конечный результат через обычный вход."
            " Ограничение песочницы не доказывает состояние хоста. Проверь на настоящей системе "
            "штатным разрешённым способом. Если поясняешь переход: «в моей песочнице нет X, "
            "на хосте проверю так: <команда>» — и выполни команду в этом ходе, если можешь. "
            "Если не можешь, укажи точную команду и какой доступ отсутствует."
            )
        ),
    }}, ensure_ascii=False))


PROMISE = re.compile(
    r"(?:^|[.!]\s+|\n)\s*(?:сейчас (?:сделаю|соберу|настрою|займусь)|"
    r"приступаю|начинаю работу|иду (?:дальше|делать)|дальше (?:беру|делаю|настрою)|"
    r"продолжаю дальше|следующим шагом)\b"
    r"|\bсоберу черновик\b"
    r"|(?:^|[.!]\s+|\n)\s*(?:если (?:нужно|хочешь),?\s+)?"
    r"могу (?:собрать|подготовить|проверить|сделать)\b"
    r"|(?:^|[.!]\s+|\n)\s*(?:\*\*)?(?:подтверждаешь|продолжать|дать ход)\s*\?",
    re.I
)
UNCHECKED = re.compile(
    r"\bфактическую (?:отправку|доставку|выкладку)[^.!?\n]{0,70}\bне проверял[аи]?\b", re.I
)
UNFINISHED = re.compile(
    r"\b(?:выполнено частично|не опубликован\w*|после публикации|не проверял[аи]?|предстоит)\b",
    re.I,
)
INLINE_QUOTATION = re.compile(
    r'«[^»\n]*»|“[^”\n]*”|„[^“\n]*“|"[^"\n]*"'
    r'|(?<!`)(?P<ticks>`+)(?!`)[^\n]*?(?<!`)(?P=ticks)(?!`)'
)
RECIPIENT_INSTALLATION = re.compile(
    r"(?:^[ \t]*(?:(?:[-*+]|\d+[.)])[ \t]+)?|(?<=[.!?])[ \t]+)"
    r"На (?:компьютере|устройстве) получателя "
    r"установку (?:я )?не проверял[аи]?(?:[.!]|$)", re.I,
)
RECIPIENT_INSTRUCTIONS = re.compile(
    r"\bполучатель\s+(?:открыва\w*|откро\w*|запуска\w*|запуст\w*|устанавлива\w*|установ\w*)", re.I,
)
INSTALLATION_QUESTION = re.compile(
    r"(?:(?:(?:а|и)\s+)?как\s+(?:(?:мне|самому|самой|правильно|лучше)\s+){0,2}"
    r"(?:установить|инсталлировать)\b[^.!?\n]*"
    r"|(?!.*\b(?:установи(?:ть|те)?|инсталлируй\w*)\b)"
    r"[^.!?\n]{0,100}\bустанов(?:ится|ятся)(?:[ ,]+(?:да|как надо|сам[аи]?|автоматически))*)\?", re.I,
)
VERIFY_INSTALLATION = re.compile(
    r"\b(?:провер\w*|прогон\w*|прогони\w*|свер\w*|протест\w*|убед\w*|глянь\w*|посмотр\w*)\b", re.I,
)
READ_ONLY = re.compile(r"только (?:локальное )?чтение|вне запроса|по (?:явному )?запрету", re.I)
BLOCKER = re.compile(r"(?m)^\s*(?:[-*]\s+)?(?:\*\*)?БЛОКЕР:\s*\S[^\n]*\|\s*Нужно:\s*\S")

BLOCKER_LINE = re.compile(r"(?im)^[ \t]*(?:[-*]\s+)?(?:\*\*)?БЛОКЕР:\s*([^\n]+)")
REQUIRED_ACTION = re.compile(r"(?im)(?:^|\|)\s*(?:\*\*)?нужно:\s*(?:\*\*)?\s*([^\n]+)")
APPROVAL = re.compile(r"^(?:нужно\s+)?ваше разрешение(?:\s+на)?[\s:–—-]*", re.I)
SELF_ACTION = re.compile(
    r"^(?:коммит\w*|пуш\w*|(?:git\s+)?(?:commit|push)|сообщени\w*\s+Джарвису|"
    r"(?:повторн\w*|перезапуск\w*|повторить|перезапустить)\s+проверк\w*)\b", re.I
)
LOCAL_LIMIT = re.compile(
    r"\b(?:здесь|в этой среде|в песочнице)\b[^|\n]*"
    r"(?:нет (?:сети|DNS)|не разрешается через DNS|cron не запущен)", re.I
)
BARE_DONE = re.compile(
    r"(?i)^(?:(?:вс[её]\s+)?(?:готово|сделано|выполнено|проверено|исправлено|работает)"
    r"|все критерии (?:выполнены|проверены|пройдены))[.!\s]*$|^готово[.!]\s+[^:\d.!?\n]+[.!]?$"
)
SUMMARY_ONLY = re.compile(r"(?i)(?:^|[.!\n][ \t]*)вс[её] (?:готово|работает|проверено)[.!\s]*$")
EMPTY_CRITERION = re.compile(
    r"(?im)^[ \t]*(?:[-*][ \t]+)?(?:[КK]\d+[.:) —–-]+(?:факт:|не проверено:)?"
    r"|факт:|не проверено:)[ \t]*(?:(?:вс[её] )?(?:готово|работает|да|нет|ок|проверено|выполнено)|…|\.\.\.)?[.! \t]*$"
)
DEFERRED_SAFE_WORK = re.compile(
    r"\b(?:пока не (?:выдал[аи]?|сделал[аи]?)|(?:доступ|права) не выдал[аи]?|"
    r"не выдал[аи]? (?:доступ|права)|нужна отдельная роль)\b"
    r"|(?:^|[.!?][ \t]*)[ \t]*(?:[-*]+[ \t]*)?"
    r"(?:не сделал[аи]?\b|для этого нужно (?:создать|добавить|настроить|внедрить|выдать)\b)", re.I
)
SAFE_RESULT = re.compile(
    r"\b(?:вош[её]л[аи]?|вошли|заходят|могут зайти)\b[^.!?\n]{0,100}"
    r"\b(?:просмотр|чтение|только смотреть|без записи)\b"
    r"|\b(?:создал[аи]?|подготовил[аи]?|сохранил[аи]?|включил[аи]?)\b[^.!?\n]{0,80}"
    r"\b(?:черновик|копию|снимок|роль)\b[^.!?\n]{0,110}"
    r"\b(?:статус|вернул[аи]?|открывается|виден|видна|сверил[аи]?|HTTP\s+200)\b", re.I
)
NEGATED_RESULT = re.compile(r"\b(?:не|нельзя|безуспешно)\b", re.I)


def deferred_safe_work(note):
    """Страховка для типовых ранних финалов, не проверка истинности отчёта."""
    if BLOCKER.search(note) or any(
        not NEGATED_RESULT.search(note[max(0, match.start() - 3):match.end()])
        for match in SAFE_RESULT.finditer(note)
    ):
        return False
    unquoted = INLINE_QUOTATION.sub(" ", note)
    return any(DEFERRED_SAFE_WORK.search(line) and not READ_ONLY.search(line)
               for line in unquoted.splitlines())


def false_blocker(note):
    def self_action(action):
        return SELF_ACTION.match(APPROVAL.sub("", action).lstrip("*\x60 "))

    if any(APPROVAL.match(action) and self_action(action)
           for action in REQUIRED_ACTION.findall(note)):
        return True
    for line in BLOCKER_LINE.findall(note):
        required = REQUIRED_ACTION.search(line)
        if required:
            if self_action(required[1]):
                return True
        else:
            line = line.lstrip("* ")
            if (APPROVAL.match(line) and self_action(line)) or LOCAL_LIMIT.search(line):
                return True
    return False


def informational_install_request(transcript, turn_id):
    """Recognize a recent installation question without rescanning the rollout."""
    if not transcript or not turn_id:
        return False
    try:
        with Path(transcript).open("rb") as handle:
            start = max(0, handle.seek(0, 2) - 65536)
            handle.seek(start)
            lines = handle.read(65536).splitlines()
    except OSError:
        return False
    request = ""
    for line in reversed(lines[bool(start):]):
        try:
            row = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(row, dict):
            continue
        payload = row.get("payload")
        if not isinstance(payload, dict):
            continue
        kind = payload.get("type")
        if row.get("type") == "event_msg" and kind == "task_started":
            return (payload.get("turn_id") == turn_id and bool(INSTALLATION_QUESTION.fullmatch(request))
                    and not VERIFY_INSTALLATION.search(request))
        if request:
            continue
        if row.get("type") == "event_msg" and kind == "user_message":
            value = payload.get("message")
        elif row.get("type") == "response_item" and kind == "message" and payload.get("role") == "user":
            content = payload.get("content")
            if not isinstance(content, list):
                continue
            value = "\n".join(part["text"] for part in content if isinstance(part, dict)
                              and part.get("type") == "input_text" and isinstance(part.get("text"), str))
        else:
            continue
        if isinstance(value, str) and not value.lstrip().startswith(("<hook_prompt ", "Stop hook feedback:")):
            # Jarvis appends a transport instruction in its own paragraph.
            request = value.partition("\n\nВ промежуточных комментариях начни с «Статус: »")[0].strip()
    return False


def check_final_promise(event):
    left, scope = [], event.get("turn_id")
    transcript = event.get("transcript_path")
    if transcript and Path(transcript).is_file():
        for directory in (Path(__file__).parent, Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "hooks"):
            parser = directory / "codex-continue-until-done.py"
            if parser.is_file():
                left, _, scope = runpy.run_path(str(parser))["plan_state"](transcript, scope)
                break
    note = event.get("last_assistant_message") or ""
    note = re.sub(r"(?ms)^\s*```[^\n]*\n.*?^\s*```[^\n]*$", "", note)
    note = re.sub(r"(?m)^[ \t]*>[^\n]*", "", note)
    unquoted = INLINE_QUOTATION.sub(" ", note)
    instruction_answer = (
        not left and RECIPIENT_INSTRUCTIONS.search(unquoted)
        and any(RECIPIENT_INSTALLATION.search(line) for line in unquoted.splitlines())
        and informational_install_request(transcript, event.get("turn_id"))
    )
    marker_lines = [
        line for line, raw_line in zip(unquoted.split("\n"), note.split("\n"))
        if UNFINISHED.search(
            RECIPIENT_INSTALLATION.sub("", line) if instruction_answer else line
        ) and not BLOCKER.search(raw_line) and not READ_ONLY.search(line)
    ]
    false = false_blocker(note)
    plain = note.replace("**", "").strip()
    deferred = deferred_safe_work(plain)
    no_evidence = BARE_DONE.fullmatch(plain) or EMPTY_CRITERION.search(plain)
    no_evidence = no_evidence or (SUMMARY_ONLY.search(plain) and not re.search(r"(?i)факт:|не проверено:", plain))
    tail = unquoted[-500:]
    if not (left or marker_lines or no_evidence or false or deferred or PROMISE.search(tail)
            or (UNCHECKED.search(tail) and not READ_ONLY.search(tail))):
        return False
    if BLOCKER.search(note) and not (left or marker_lines or no_evidence or false):
        return False
    session = event.get("session_id") or transcript
    if session and scope:
        path = state_file(f"stop:{session}:{scope}")
        try:
            attempts = json.loads(path.read_text()).get("attempts", 0)
        except (OSError, ValueError):
            attempts = 0
    else:
        path = None
        attempts = int(bool(event.get("stop_hook_active")))
    details = "; ".join(left or marker_lines[:6]) or (
        "безопасная версия не подтверждена" if deferred else "проверка результата")
    if left:
        details += (
            ". Если журнал оставил старый открытый план после update_plan с переменной, "
            "передай весь актуальный список шагов явно или прямо вызови "
            "codex-continue-until-done.py plan и выведи полный маркер CODEX_PROFILE_PLAN_V1"
        )
    if attempts >= 6:
        print(json.dumps({"systemMessage": "Лимит Stop исчерпан. Финал должен начинаться с «НЕ ДОДЕЛАНО:» и списка: " + details}, ensure_ascii=False))
        return True
    if path:
        save(path, {"attempts": attempts + 1})
    elif attempts:
        return False
    if attempts == 5:
        print(json.dumps({"decision": "block", "reason":
            "Последний возврат Stop. Выполни доступные шаги; если останутся, начни финал с «НЕ ДОДЕЛАНО:» и списка: " + details},
            ensure_ascii=False))
        return True
    if no_evidence:
        print(json.dumps({"decision": "block", "reason":
            "В финале нет наблюдаемого результата. Сверь каждый критерий с обычным входом и "
            "укажи факты проверки, а для недоступного — конкретную причину. ТЗ не показывай."},
            ensure_ascii=False))
        return True
    if deferred and not (left or marker_lines or false):
        print(json.dumps({"decision": "block", "reason":
            "Не останавливайся на объяснении отказа: выполни и проверь безопасную версию прямой команды "
            "в пределах уже выданных прав. Сообщи наблюдаемый результат и границу. Если доступная часть "
            "исчерпана, укажи реальный «БЛОКЕР: факт | Нужно: действие». Не обходи запреты и не выдумывай факты."},
            ensure_ascii=False))
        return True
    print(json.dumps({"decision": "block",
                      "reason": "Перепроверь финал: выполни доступный шаг и приёмку сейчас. " + details + ". "
                                "Если есть реальный барьер, закрой независимое и укажи "
                                "«БЛОКЕР: факт | Нужно: действие» только после исчерпания разрешённых способов. "
                                "Ограничение песочницы — не внешний блокер: проверь на реальной системе "
                                "при штатном разрешённом доступе в этом ходе; если доступа нет, назови точную "
                                "команду проверки на хосте и что помешало запустить её. "
                                "Разрешённые коммит, пуш, сообщение Джарвису и повторную проверку выполни сам. "
                                "Если требуется разрешение, "
                                "дай dry-run «было → станет». Сохраняй явные запреты; "
                                "не выполняй действия за границей запроса."}, ensure_ascii=False))
    return True


def main():
    cli = len(sys.argv) > 1
    event = {} if cli else json.load(sys.stdin)
    if not cli and event.get("hook_event_name") == "PreToolUse":
        guard = Path(__file__).with_name("pytest-gate.sh")
        tool = event.get("tool_input")
        if isinstance(tool, dict) and isinstance(tool.get("command"), str) and guard.is_file():
            result = subprocess.run(["bash", str(guard)], input=json.dumps(event),
                                    capture_output=True, text=True, timeout=15, check=True)
            if result.stdout:
                print(result.stdout, end="")
        return
    if not cli and event.get("hook_event_name") == "UserPromptSubmit":
        route_disney(event.get("prompt") or "")
        return
    cwd = sys.argv[2] if cli else event.get("cwd")
    if not cwd or (not cli and event.get("hook_event_name") != "Stop"):
        return
    if not cli and check_final_promise(event):
        return
    root = os.fsdecode(git(cwd, "rev-parse", "--show-toplevel").strip())
    path = state_file(root)
    if cli and sys.argv[1] == "begin":
        if path.exists():
            sys.exit("В этом checkout уже есть открытая приёмка. Используйте отдельный checkout.")
        base = os.fsdecode(git(root, "rev-parse", "HEAD").strip())
        initial = snapshot(root, base)
        if initial != EMPTY:
            sys.exit("Для приёмки используйте чистый checkout, чтобы сохранить чужие правки.")
        save(path, {"base": base, "initial": initial, "gates": {}, "attempts": 0})
        print(root)
        return
    if not path.exists():
        if cli:
            sys.exit("Сначала запустите begin для этого checkout.")
        return
    state = json.loads(path.read_text())
    digest = snapshot(root, state["base"])
    if cli and sys.argv[1] in ("review", "live"):
        evidence = sys.argv[3].strip()
        if not evidence:
            sys.exit("Укажите наблюдаемый результат проверки.")
        state["gates"][sys.argv[1]] = {"digest": digest, "evidence": evidence}
        save(path, state)
        return
    missing = []
    if digest != state["initial"]:
        missing.extend(key for key in ("review", "live")
                       if state["gates"].get(key, {}).get("digest") != digest)
        if snapshot(root, "HEAD") != EMPTY:
            missing.append("commit")
    if cli:
        if sys.argv[1] == "cancel":
            path.unlink()
            return
        if sys.argv[1] != "finish":
            sys.exit("Команды: begin, review, live, finish, cancel.")
        if missing:
            sys.exit("Открыто: " + ", ".join(GATES.get(key, key) for key in missing))
        dna = Path(__file__).with_name("codex-dna.py")
        if dna.is_file() and (Path(root) / "dna/RULES.md").is_file():
            check = subprocess.run([sys.executable, str(dna), "--check", root], check=False)
            if check.returncode:
                sys.exit("Проверь и обнови DNA Джарвиса перед завершением.")
        path.unlink()
        print("Гейты приёмки закрыты")
    elif missing and state["attempts"] < 3:
        state["attempts"] += 1
        save(path, state)
        print(json.dumps({"decision": "block", "reason": "Гейты Codex: " + ", ".join(GATES.get(key, key) for key in missing)}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.SubprocessError) as exc:
        if len(sys.argv) > 1:
            sys.exit(str(exc))

# School release: Disney verification passes, published from the author Mac.
