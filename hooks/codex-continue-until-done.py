#!/usr/bin/env python3
"""Stop-хук Codex с нативным планом и резервным трекером для Desktop.

Держит также явно нумерованный многошаговый запрос, если агент не создал план.
Держит активный план в пределах корневого хода. Явные внешние блокеры не считаются
доступными шагами. Предел: 12 продолжений без прогресса и 25 на ход, CODEX_AUTOCONTINUE=0 выключает хук.
Раскатка на школу — шаг 4 dna/agent-setup/school_disney_deploy.sh (системный /etc/codex/config.toml).
"""
import base64
import glob
import json
import os
import re
import sys

MAX_NO_PROGRESS = 12
MAX_CONTINUATIONS = 25
TRACKER = re.compile(r"codex-continue-until-done\.py[\"']?\s+plan\s+")
PTY_POLL = re.compile(r"tools\.write_stdin\(\s*\{\s*session_id\s*:\s*(\d+)\b")
MARKER = re.compile(r"CODEX_PROFILE_PLAN_V1:([A-Za-z0-9+/=]+)")
BLOCKER = re.compile(r"^БЛОКЕР:\s*\S.+?\s*\|\s*Нужно:\s*\S", re.IGNORECASE)
STATUSES = {"pending", "in_progress", "completed"}


def valid_steps(steps):
    return isinstance(steps, list) and all(
        isinstance(step, dict) and isinstance(step.get("step"), str) and step["step"].strip()
        and isinstance(step.get("status"), str) and step["status"] in STATUSES
        for step in steps
    )


def tracker_cli():
    try:
        steps = json.loads(sys.argv[2])
        if not valid_steps(steps):
            raise ValueError
    except (IndexError, ValueError):
        sys.exit("Ожидается JSON-массив шагов со статусами pending, in_progress или completed.")
    payload = base64.b64encode(json.dumps(steps, ensure_ascii=False).encode()).decode()
    print("CODEX_PROFILE_PLAN_V1:" + payload)


def tracker_pty_session(output):
    if not isinstance(output, list):
        return None
    for block in output:
        if not isinstance(block, dict) or not isinstance(block.get("text"), str):
            continue
        try:
            result = json.loads(block["text"])
        except ValueError:
            continue
        if isinstance(result, dict) and isinstance(result.get("session_id"), int):
            return result["session_id"]
    return None


def tracker_plan(output):
    blocks = [output] if isinstance(output, str) else output if isinstance(output, list) else []
    for block in blocks:
        text = block.get("text") if isinstance(block, dict) else block
        match = MARKER.search(text) if isinstance(text, str) else None
        if match:
            try:
                steps = json.loads(base64.b64decode(match.group(1), validate=True))
            except ValueError:
                continue
            if valid_steps(steps):
                return [(step["step"], step["status"]) for step in steps]
    return None


PAIR = re.compile(
    r"""(?<![\w$])["']?(step|status)["']?\s*:\s*(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)'|`([^`]*)`)""")
# вопрос-разрешение «продолжить?» — не настоящий вопрос к ученику, держим. Только короткий вопрос (≤6 слов)
# без вариантов («или»/«or»): «Какое имя дать файлу?», «Should I use React or Vue?» — настоящие, отпускаем.
ASK_TO_GO_ON = re.compile(
    r"продолж|дальше|приступ|следующ\w* (шаг|пункт)|к (следующему )?шагу|(остальн|оставш)\w* (шаг|пункт)|^(что )?делать\?|сделать\?$"
    r"|хотите,? чтобы я|можно (начинать|приступ)|continue|proceed|go on|go ahead|next step|want me to", re.I)
OPTIONS = re.compile(r"(?<!\w)(или|либо|or)(?!\w)", re.I)
NUMBERED_STEPS = re.compile(r"(?:^|\s)1[.)]\s+.*?(?:^|\s)2[.)]\s+", re.I | re.S)

VERIFY_REQUEST = re.compile(
    r"\b(?:обнови(?:те)?|импортируй(?:те)?|выложи(?:те)?|синхронизируй(?:те)?)\b"
    r"[^.!?\n]{0,160}\b(?:проверь(?:те)?|глянь(?:те)?|сверь(?:те)?)\b", re.I)
ROUTE_FOLLOWUP = re.compile(
    r"^\s*(?:джарвис(?:\s+сервис)?|через\s+джарвис|используй\s+сервис\s+джарвиса|продолжай|глянь|проверь)[.!]?\s*$", re.I)
STATUS_FOLLOWUP = re.compile(
    r"^\s*(?:(?:ну(?:\s+и)?|так|вот\s+да),?\s+)?(?:что дальше|а дальше|что теперь|что делать дальше|"
    r"что делать теперь будешь|что теперь будешь делать|как ид[её]т работа|что уже готово|"
    r"как продвигается (?:работа|задача))\s*[?!.]*\s*$", re.I)
PROOF = re.compile(r"^ПОДТВЕРЖДЕНО:\s*(\S.{8,})$", re.I)


def asks_to_go_on(q):
    return len(q.split()) <= 6 and not OPTIONS.search(q) and bool(ASK_TO_GO_ON.search(q))


CLOSE = {"(": ")", "[": "]", "{": "}"}


def skip_to_close(src, i):
    """Индекс за парной скобкой к src[i]; строки и шаблоны JS пропускаются. Нет пары — -1."""
    stack = [CLOSE[src[i]]]
    i += 1
    while i < len(src):
        c = src[i]
        if c in "\"'`":
            i += 1
            while i < len(src) and src[i] != c:
                i += 2 if src[i] == "\\" else 1
        elif c in CLOSE:
            stack.append(CLOSE[c])
        elif c in ")]}":
            if c != stack.pop():
                return -1
            if not stack:
                return i + 1
        i += 1
    return -1


def pairs(text):
    steps, cur = [], None
    for m in PAIR.finditer(text):
        val = next(v for v in m.groups()[1:] if v is not None)
        if m.group(1) == "step":
            cur = val
        elif cur is not None:
            steps.append((cur, val))
            cur = None
    return steps


def plan_from_call(item):
    """Шаги из вызова update_plan: прямой function_call или JS внутри exec.

    None — вызова нет; [] — вызов есть, но шаги не разобрать (считаем «плана нет», не держим).
    """
    if item.get("type") == "function_call" and item.get("name") == "update_plan":
        try:
            args = json.loads(item.get("arguments") or "{}")
        except ValueError:
            return None
        steps = args.get("plan") if isinstance(args, dict) else None
        return [(step["step"], step["status"]) for step in steps] if valid_steps(steps) else None
    if item.get("type") != "custom_tool_call":
        return None
    src = item.get("input") or ""
    i = src.rfind("update_plan(")
    if i < 0:
        return None
    a = i + len("update_plan")
    b = skip_to_close(src, a)
    if b < 0:
        return []
    arg = src[a:b]
    m = re.search(r"(?<![\w$])[\"']?plan[\"']?\s*:\s*", arg)
    if not m:
        return []
    rest = arg[m.end():]
    if rest.startswith("["):
        e = skip_to_close(rest, 0)
        return pairs(rest[:e]) if e > 0 else []
    v = re.match(r"[A-Za-z_$][\w$]*", rest)
    if not v:
        return []
    # план в переменной: последнее присваивание «имя = [...]» до вызова
    found = None
    for d in re.finditer(r"(?<![\w$.])%s\s*=\s*\[" % re.escape(v.group(0)), src[:i]):
        found = d
    if not found:
        return []
    e = skip_to_close(src, found.end() - 1)
    return pairs(src[found.end() - 1:e]) if e > 0 else []


def goal_from_call(item):
    """Состояние нового трекера Codex: create_goal/update_goal внутри exec."""
    if item.get("type") != "custom_tool_call":
        return None
    src = item.get("input") or ""
    create = src.rfind("tools.create_goal(")
    update = src.rfind("tools.update_goal(")
    if create < 0 and update < 0:
        return None
    if create > update:
        return "active"
    tail = src[update:]
    match = re.search(r'["\']?status["\']?\s*:\s*["\'](complete|blocked|paused)["\']', tail)
    return match.group(1) if match else "active"


def last_question(text):
    """Последнее предложение, если сообщение кончается вопросом, иначе пусто."""
    t = text.strip().rstrip("*_`»\"' ")
    return re.split(r"(?<=[.!?\n])\s+", t)[-1] if t.endswith("?") else ""


def user_text(payload, item):
    if payload.get("type") == "user_message":
        return payload.get("message") if isinstance(payload.get("message"), str) else ""
    content = item.get("content") if isinstance(item.get("content"), list) else []
    return "\n".join(part.get("text", "") for part in content if isinstance(part, dict) and isinstance(part.get("text"), str))


def plan_state(path, expected_turn):
    plan = None
    goal = None
    needs_plan = verify = False
    previous = (None, False, False, [])
    has_request = False
    active_turn = root_turn = ""
    tracker_calls = set()
    tracker_sessions = set()
    observations = []
    with open(path, encoding="utf-8", errors="replace") as transcript:
        for line_number, line in enumerate(transcript, 1):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or not isinstance(row.get("payload"), dict):
                continue
            payload = row["payload"]
            event = payload.get("type")
            item = payload.get("item") if isinstance(payload.get("item"), dict) else {}
            if row.get("type") == "event_msg" and event == "task_started" and payload.get("turn_id"):
                active_turn = payload["turn_id"]
                root = payload.get("root_turn_id") or active_turn
                if root != root_turn:
                    previous = (plan, needs_plan, verify, observations)
                    plan = None
                    goal = None
                    needs_plan = verify = False
                    tracker_calls.clear()
                    tracker_sessions.clear()
                    observations = []
                    root_turn = root
            elif row.get("type") == "event_msg" and (
                event == "user_message" or item.get("type") == "UserMessage"
            ):
                # Старыми версиями turn_id мог не записываться в rollout.
                if not active_turn:
                    root_turn = f"message-{line_number}"
                request = user_text(payload, item)
                preceding_plan = previous[0] if plan is None else plan
                continues_open_work = STATUS_FOLLOWUP.fullmatch(request) and any(
                    status in {"pending", "in_progress"} and not BLOCKER.match(step)
                    for step, status in (preceding_plan or [])
                )
                if ROUTE_FOLLOWUP.fullmatch(request) or continues_open_work:
                    if plan is None:
                        plan, needs_plan, verify, prior_observations = previous
                        if continues_open_work:
                            observations = prior_observations
                    if plan is None and has_request and "джарвис" in request.casefold():
                        needs_plan = True
                else:
                    plan = None
                    goal = None
                    verify = bool(VERIFY_REQUEST.search(request))
                    needs_plan = verify or bool(NUMBERED_STEPS.search(request))
                previous = (None, False, False, [])
                has_request = True
                tracker_calls.clear()
                tracker_sessions.clear()
                if not continues_open_work:
                    observations.clear()
            elif row.get("type") == "response_item":
                steps = plan_from_call(payload)
                call_id = payload.get("call_id")
                if call_id and event in {"function_call", "custom_tool_call"}:
                    source = payload.get("input") or payload.get("arguments") or ""
                    if payload.get("name") in {"exec", "exec_command", "shell_command"} and TRACKER.search(source):
                        tracker_calls.add(call_id)
                    elif payload.get("name") == "exec" and (poll := PTY_POLL.search(source)):
                        session = int(poll.group(1))
                        if session in tracker_sessions:
                            tracker_sessions.remove(session)
                            tracker_calls.add(call_id)
                elif event in {"function_call_output", "custom_tool_call_output"} and call_id in tracker_calls:
                    tracker_calls.remove(call_id)
                    output = payload.get("output")
                    steps = tracker_plan(output)
                    session = tracker_pty_session(output)
                    if steps is None and session is not None:
                        tracker_sessions.add(session)
                if verify and call_id and event in {"function_call_output", "custom_tool_call_output"}:
                    output = payload.get("output")
                    blocks = output if isinstance(output, list) else [output]
                    for block in blocks:
                        value = block.get("text") if isinstance(block, dict) else block
                        if isinstance(value, str):
                            observations.append(MARKER.sub("", value))
                if steps:
                    plan = steps
                    needs_plan = False
                goal_update = goal_from_call(payload)
                if goal_update is not None:
                    goal = goal_update
                    needs_plan = needs_plan and verify
    if expected_turn and active_turn and expected_turn != active_turn:
        return [], False, root_turn
    runnable = [
        step for step, status in (plan or [])
        if status in {"pending", "in_progress"} and not BLOCKER.match(step)
    ]
    if verify and plan and not runnable:
        blocked = any(status != "completed" and BLOCKER.match(step) for step, status in plan)
        proven = any(
            status == "completed" and (match := PROOF.fullmatch(step))
            and any(match[1] in observation for observation in observations)
            for step, status in plan
        )
        if not blocked and not proven:
            runnable.append("Запишите отдельный выполненный шаг «ПОДТВЕРЖДЕНО: …» с точным фрагментом вывода проверки на целевой стороне.")
    if goal == "active" and not runnable:
        runnable.append("цель")
    return runnable, plan is None and needs_plan, root_turn


def main():
    if os.environ.get("CODEX_AUTOCONTINUE", "1") == "0":
        return
    data = json.load(sys.stdin)
    session = str(data.get("session_id") or "")
    if not re.fullmatch(r"[A-Za-z0-9-]{8,80}", session):
        return
    path = data.get("transcript_path") or ""
    if not os.path.isfile(path):
        home = os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")
        found = glob.glob(os.path.join(home, "sessions", "*", "*", "*", "rollout-*%s.jsonl" % session))
        if not found:
            return
        path = found[0]
    left, missing_plan, scope = plan_state(path, data.get("turn_id"))
    if not left and not missing_plan:
        return
    question = last_question(data.get("last_assistant_message") or "")
    if question and not left and not missing_plan and not asks_to_go_on(question):
        return

    state_dir = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"),
                             "codex-autocontinue")
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    state_file = os.path.join(state_dir, session + ".json")
    try:
        with open(state_file, encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    if st.get("scope") != scope:
        st = {}
    if st.get("exhausted"):
        return
    open_count = len(left) if left else 1
    n = int(st.get("n", 0))
    total = int(st.get("total", 0))
    if open_count < int(st.get("open", 1 << 30)):
        n = 0
    exhausted = n >= MAX_NO_PROGRESS or total >= MAX_CONTINUATIONS
    tmp = state_file + ".tmp%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({
            "n": n if exhausted else n + 1,
            "total": total if exhausted else total + 1,
            "open": open_count,
            "scope": scope,
            "exhausted": exhausted,
        }, f)
    os.replace(tmp, state_file)
    if exhausted:
        print(json.dumps({
            "systemMessage": "Достигнут лимит автопродолжения Codex. В плане остались незакрытые шаги."
        }, ensure_ascii=False))
        return

    if missing_plan:
        reason = ("Запрос требует проверки результата, но update_plan не создан. "
                  "Создайте план через доступный трекер, проверьте выполненные шаги и отметьте все completed; "
                  "разрешения продолжать не спрашивайте.")
    else:
        reason = ("План не закрыт: осталось " + "; ".join(left) +
                  ". Выполните следующий доступный шаг и обновите план. Если шаг упирается во внешний "
                  "блокер, укажите в плане «БЛОКЕР: факт | Нужно: действие» и выполните остальные шаги.")
    sys.stdout.write(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "plan":
        tracker_cli()
    else:
        try:
            main()
        except (OSError, ValueError, TypeError, AttributeError):
            print("Codex Stop: не удалось проверить состояние плана.", file=sys.stderr)
