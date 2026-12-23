#!/usr/bin/env python3
"""Claude Code の利用ログから、仕事の人物像を評価するための材料を集める。

入力:
  ~/.claude/history.jsonl          入力したプロンプトの履歴（全期間・全プロジェクト）
  ~/.claude/projects/*/*.jsonl     会話本文（保持期間ぶんだけ残る）

出力（--out で指定したディレクトリ）:
  metrics.json   定量指標
  samples.md     観点別・月別に抜き出した発言例（秘密情報はマスク済み）
  chart-data.json  レポートのテンプレートに貼るグラフ用データ

評価そのものはしない。数えることと抜き出すことだけを担当する。
標準ライブラリのみで動く（Python 3.9 以上）。
"""
import argparse
import collections
import glob
import json
import os
import re
import statistics
import sys
from datetime import datetime, timedelta, timezone

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
LATE_NIGHT_HOURS = range(0, 6)
LONG_DAY_HOURS = 12
# 中央値が 10 前後になるので、それより明確に長い日だけを拾う
LONG_ACTIVE_HOURS = 12
# 深夜まで続いた作業を前日の続きとして数えるため、1 日の区切りを 4 時に置く
WORK_DAY_START_HOUR = 4
LONG_PROMPT_CHARS = 150
NOISE_PROMPTS = {"exit", "quit", "q"}
MAX_CONTEXTS_PER_SESSION = 5

# 1 プロンプトにつき各カテゴリ 1 回まで数える。過剰検知しやすい語は入れない。
LEXICON = {
    "gratitude": r"ありがと|助かる|助かり|感謝",
    "apology": r"ごめん|すみません|すいません|申し訳|嘘でした|あー嘘|言葉が足り|言い方が良くな",
    "correction": r"^(いや|いえ)|違う|ちがう|じゃなくて|ではなく|そうじゃな|戻して|やり直",
    "frustration": r"おいおい|頼むぜ|勝手に|気に食わ|ぶっちゃけ|微妙|ダサ|読めません|AI臭|何度|！！！",
    "praise": r"いいね|最高|すごい|完璧|さすが|えらい|素晴らし",
    "why": r"なんで|なぜ|どうして|理由|どういう(こと|意味)|ってなんだっけ|って何",
    "understanding": r"理解|[わ分]かっていない|知っておきたい|説明して|図解|教えて",
    "approval": r"^(OK|ok|ＯＫ|はい|了解|いいよ|お願い)|OKです",
    "provisional": r"一旦|とりあえず|まあ.{0,6}いいか|後で|あとで",
    "concision": r"簡潔|短く|冗長|長すぎ|多すぎ|コンパクト|[わ分]かりやす|伝わ|見づら|読みにく",
    "consistency": r"他と同じ|統一|揃え|規約|共通|現行|準拠|命名|一貫",
    "verification": r"確認|テスト|レビュー|self-review|検証|エビデンス|スクショ|スクリーンショット",
    "stakeholder": r"[一-龥ァ-ヶー]{1,6}さん|(?<![A-Za-z])(PO|QA|CS)(?![A-Za-z])|チーム|MTG|議事録|Slack|周知|アジェンダ|営業",
    "delegation": r"しておいて|やっておいて|お願い|任せ|まとめて|ループして",
    "planning": r"計画|方針|設計|論点|壁打ち|整理|タスク|優先",
    "uncertainty": r"うーん|んー|かな(?!り)|気が(する|します)|どうなんだろ|悩ましい|・・・",
}
_LEXICON_RE = {name: re.compile(pattern, re.MULTILINE) for name, pattern in LEXICON.items()}

# 日本語は \w に含まれるため \b は使わず、ASCII の英数字だけを境界にする
_B = r"(?<![A-Za-z0-9])"
_E = r"(?![A-Za-z0-9])"
_SECRET_PATTERNS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL), "***"),
    (re.compile(r"(?<=://)([^\s/:@]+):[^\s/@]+@"), r"\1:***@"),
    (re.compile(_B + r"eyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}"), "***"),
    (re.compile(_B + r"sk[-_][A-Za-z0-9_-]{16,}"), "***"),
    (re.compile(_B + r"A[KS]IA[0-9A-Z]{16}" + _E), "***"),
    (re.compile(_B + r"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{16,})"), "***"),
    (re.compile(_B + r"xox[abeprs]-[A-Za-z0-9-]{10,}"), "***"),
    (re.compile(_B + r"AIza[0-9A-Za-z_-]{30,}"), "***"),
    (re.compile(r"hooks\.slack\.com/services/\S+"), "hooks.slack.com/services/***"),
    (re.compile(r"""(?i)(authorization["']?\s*[:=]\s*["']?(?:basic|token|bearer)\s+)\S+"""), r"\1***"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1***"),
    (re.compile(
        r"""(?i)((?:password|passwd|pwd|pass|secret|token|key)"""
        r"""[A-Za-z0-9_]*["']?\s*[:=]\s*["']?)[^\s"',}]{4,}"""
    ), r"\1***"),
    (re.compile(r"((?:パスワード|暗証番号)(?:は|[:：=])\s*)[!-~]{4,}"), r"\1***"),
    # 形式で拾えない鍵への保険。コミットハッシュやページ ID も消えるが、人物像の評価には要らない
    (re.compile(_B + r"[A-Za-z0-9_-]{32,}" + _E), "***"),
    # base64 らしい連続。パスを巻き込まないよう、数字・大文字・小文字がそろうものに限る
    (re.compile(_B + r"(?=[A-Za-z0-9+/]*[0-9])(?=[A-Za-z0-9+/]*[A-Z])(?=[A-Za-z0-9+/]*[a-z])[A-Za-z0-9+/]{40,}={0,2}"), "***"),
]

_STRIP_BLOCKS = re.compile(
    r"<(pasted_content|system-reminder|artifact-content-authored-by-others)\b[^>]*>.*?</\1[^>]*>", re.DOTALL
)
_STRIP_PLACEHOLDERS = re.compile(r"\[(Pasted text #\d+[^\]]*|Image #\d+|Image:[^\]]*)\]")
# 本人が打っていない user イベント（通知・シェル出力・他セッションからの自動メッセージ・圧縮後の引き継ぎ文）
_NON_HUMAN_PREFIX = re.compile(
    r"\s*(<(task-notification|bash-input|bash-stdout|bash-stderr|local-command-|command-name|command-message)"
    r"|Another Claude session sent a message|This session is being continued)"
)
_INTERRUPT_PREFIX = "[Request interrupted by user"
_REJECTION_MARKERS = ("doesn't want to proceed", "The user rejected")
_TYPE_PREFILTER = re.compile(r'"type"\s*:\s*"(user|assistant)"')
_GIT_COMMIT = re.compile(r"\bgit\s+(?:-\S+\s+\S+\s+)*commit\b")
_GIT_PUSH = re.compile(r"\bgit\s+(?:-\S+\s+\S+\s+)*push\b")
_PR_CREATE = re.compile(r"\bgh\s+pr\s+create\b")
# 「/self-reviewスキルを回して」のような依頼文やファイルパスはコマンドに数えない
_SLASH_COMMAND = re.compile(r"(/[a-z][a-z0-9:_-]*)(?:\s|$)")
_POLITE = re.compile(r"です|ます|ください|でしょう")
_QUESTION = re.compile(r"[?？]")

_TOOL_CATEGORIES = {
    "Edit": "edit", "Write": "edit", "NotebookEdit": "edit",
    "Bash": "shell",
    "Read": "read", "Grep": "read", "Glob": "read",
    "Agent": "agent", "Task": "agent", "Workflow": "agent",
    "Skill": "skill",
    "WebSearch": "web", "WebFetch": "web",
    "Artifact": "artifact",
}


def clean_text(raw):
    """貼り付けやシステム挿入を除き、本人が打った文だけを残す。"""
    text = _STRIP_BLOCKS.sub("", raw)
    text = _STRIP_PLACEHOLDERS.sub("", text)
    return text.strip()


def lexicon_hits(text):
    return [name for name, pattern in _LEXICON_RE.items() if pattern.search(text)]


def mask_secrets(text):
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def _local(dt_or_seconds, tz):
    if isinstance(dt_or_seconds, datetime):
        return dt_or_seconds.astimezone(tz)
    if tz is None:
        return datetime.fromtimestamp(dt_or_seconds).astimezone()
    return datetime.fromtimestamp(dt_or_seconds, tz)


def _parse_iso(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _in_range(date, since, until):
    return (since is None or date >= since) and (until is None or date <= until)


def _median(values, digits=1):
    return round(statistics.median(values), digits) if values else None


def _block_text(content):
    if isinstance(content, str):
        return content
    parts = []
    for block in content or []:
        if isinstance(block, dict):
            parts.append(block.get("text") or "")
        else:
            parts.append(str(block))
    return "\n".join(parts)


def classify_user_event(event):
    """user イベントを (種別, 本文) に分類する。

    種別: prompt（本人の発話）/ interrupt（中断）/ rejection（ツール実行の明示的な拒否）
          / tool_result / ignore
    """
    if event.get("isMeta") or event.get("isSidechain") or event.get("isCompactSummary"):
        return ("ignore", "")
    content = (event.get("message") or {}).get("content")
    if isinstance(content, list):
        results = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"]
        if results:
            for block in results:
                if block.get("is_error") and any(m in _block_text(block.get("content")) for m in _REJECTION_MARKERS):
                    return ("rejection", "")
            return ("tool_result", "")
        text = "\n".join(b.get("text") or "" for b in content if isinstance(b, dict) and b.get("type") == "text")
    elif isinstance(content, str):
        text = content
    else:
        return ("ignore", "")
    if text.lstrip().startswith(_INTERRUPT_PREFIX):
        return ("interrupt", "")
    if _NON_HUMAN_PREFIX.match(text):
        return ("ignore", "")
    cleaned = clean_text(text)
    if not cleaned:
        return ("ignore", "")
    return ("prompt", cleaned)


def scan_history(lines, tz=None, since=None, until=None):
    """history.jsonl を集計し、(指標, サンプル抽出用のプロンプト一覧) を返す。"""
    by_hour = [0] * 24
    by_weekday = collections.Counter()
    by_month = collections.Counter()
    natural_by_month = collections.Counter()
    late_by_month = collections.Counter()
    per_day = collections.defaultdict(list)
    calendar_days = set()
    slash = collections.Counter()
    projects = collections.Counter()
    projects_by_month = collections.defaultdict(collections.Counter)
    sessions = set()
    lexicon = {name: collections.Counter() for name in LEXICON}
    buckets = collections.OrderedDict((label, 0) for label in ("<=10", "<=30", "<=100", "<=300", ">300"))
    lengths = []
    prompts = []
    total = skipped = weekend = questions = polite = 0

    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
            display = entry["display"]
            local = _local(entry["timestamp"] / 1000, tz)
        except (ValueError, KeyError, TypeError, OverflowError, OSError):
            skipped += 1
            continue
        if not isinstance(display, str) or not _in_range(local.strftime("%Y-%m-%d"), since, until):
            continue
        calendar_days.add(local.strftime("%Y-%m-%d"))
        work = local - timedelta(hours=WORK_DAY_START_HOUR)

        total += 1
        month = local.strftime("%Y-%m")
        by_hour[local.hour] += 1
        by_weekday[WEEKDAYS[local.weekday()]] += 1
        by_month[month] += 1
        per_day[work.strftime("%Y-%m-%d")].append(work.hour + work.minute / 60 + WORK_DAY_START_HOUR)
        weekend += local.weekday() >= 5  # 時刻別・曜日別・週末は暦どおり。4 時区切りは day_span だけに使う
        if local.hour in LATE_NIGHT_HOURS:
            late_by_month[month] += 1
        project = os.path.basename(str(entry.get("project") or "").rstrip("/")) or "(unknown)"
        projects[project] += 1
        projects_by_month[month][project] += 1
        if entry.get("sessionId"):
            sessions.add(entry["sessionId"])

        command = _SLASH_COMMAND.match(display.strip())
        if command:
            slash[command.group(1)] += 1
            continue
        text = clean_text(display)
        if not text or text.lower() in NOISE_PROMPTS or text.startswith("!"):
            continue

        natural_by_month[month] += 1
        lengths.append(len(text))
        for label, limit in (("<=10", 10), ("<=30", 30), ("<=100", 100), ("<=300", 300)):
            if len(text) <= limit:
                buckets[label] += 1
                break
        else:
            buckets[">300"] += 1
        questions += bool(_QUESTION.search(text))
        polite += bool(_POLITE.search(text))
        categories = lexicon_hits(text)
        for name in categories:
            lexicon[name][month] += 1
        if len(text) >= LONG_PROMPT_CHARS:
            categories = categories + ["long"]
        prompts.append({
            "text": text, "month": month, "stamp": local.strftime("%m-%d %H:%M"),
            "project": project, "categories": categories,
        })

    natural = len(lengths)
    spans = {day: max(hours) - min(hours) for day, hours in per_day.items()}
    long_days_by_month = collections.Counter(day[:7] for day, span in spans.items() if span >= LONG_DAY_HOURS)
    active_hours = {day: len({int(hour) for hour in hours}) for day, hours in per_day.items()}
    long_active_by_month = collections.Counter(day[:7] for day, count in active_hours.items() if count >= LONG_ACTIVE_HOURS)
    max_day = max(per_day.items(), key=lambda item: len(item[1])) if per_day else None

    def ratio(count, base):
        return round(count / base, 4) if base else 0.0

    metrics = {
        "volume": {
            "prompts_total": total,
            "slash_total": sum(slash.values()),
            "natural_total": natural,
            "active_days": len(per_day),
            "prompts_per_active_day": round(total / len(per_day), 1) if per_day else 0,
            "max_day": {"date": max_day[0], "prompts": len(max_day[1])} if max_day else None,
            "sessions": len(sessions),
            "skipped_lines": skipped,
            "first_day": min(calendar_days) if calendar_days else None,
            "last_day": max(calendar_days) if calendar_days else None,
        },
        "time": {
            "by_hour": by_hour,
            "by_weekday": {name: by_weekday.get(name, 0) for name in WEEKDAYS},
            "by_month": dict(sorted(by_month.items())),
            "natural_by_month": dict(sorted(natural_by_month.items())),
            "late_night_by_month": dict(sorted(late_by_month.items())),
            "late_night_ratio": ratio(sum(late_by_month.values()), total),
            "weekend_ratio": ratio(weekend, total),
            "day_span": {
                "median_first_hour": _median([min(h) for h in per_day.values()]),
                "median_last_hour": _median([max(h) for h in per_day.values()]),
                "median_span_hours": _median(list(spans.values())),
                "max_span_hours": round(max(spans.values()), 1) if spans else None,
                "long_days": sum(long_days_by_month.values()),
                "long_days_by_month": dict(sorted(long_days_by_month.items())),
                "median_active_hours": _median(list(active_hours.values())),
                "long_active_days": sum(long_active_by_month.values()),
                "long_active_days_by_month": dict(sorted(long_active_by_month.items())),
            },
        },
        "prompt_style": {
            "length_buckets": dict(buckets),
            "median_length": _median(lengths),
            "question_ratio": ratio(questions, natural),
            "polite_ratio": ratio(polite, natural),
        },
        "lexicon": {
            name: {"count": sum(counter.values()), "ratio": ratio(sum(counter.values()), natural), "by_month": dict(sorted(counter.items()))}
            for name, counter in lexicon.items()
        },
        "slash_commands": dict(slash.most_common(40)),
        "projects": {
            "top": dict(projects.most_common(25)),
            "distinct_by_month": {month: len(counter) for month, counter in sorted(projects_by_month.items())},
            "top_by_month": {month: dict(counter.most_common(5)) for month, counter in sorted(projects_by_month.items())},
        },
    }
    return metrics, prompts


def analyze_history(lines, tz=None, since=None, until=None):
    return scan_history(lines, tz=tz, since=since, until=until)[0]


def _month_range(by_month):
    """最初の月から最後の月まで、プロンプトの無い月も含めて並べる（空白期間を軸から消さない）。"""
    if not by_month:
        return []
    year, month = (int(part) for part in min(by_month).split("-"))
    last = max(by_month)
    months = []
    while "%04d-%02d" % (year, month) <= last:
        months.append("%04d-%02d" % (year, month))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return months


def chart_data(history):
    """レポートのテンプレートがそのまま読む、月別にそろえたグラフ用データを作る。"""
    time = history["time"]
    months = _month_range(time["by_month"])
    natural = time["natural_by_month"]

    def series(by_month):
        return [by_month.get(month, 0) for month in months]

    return {
        "months": months,
        "prompts": series(time["by_month"]),
        "natural": series(natural),
        "late_night": series(time["late_night_by_month"]),
        "long_days": series(time["day_span"]["long_days_by_month"]),
        "long_active_days": series(time["day_span"]["long_active_days_by_month"]),
        "by_hour": time["by_hour"],
        "lexicon_pct": {
            name: [round(100 * entry["by_month"].get(month, 0) / natural[month], 1) if natural.get(month) else 0.0 for month in months]
            for name, entry in history["lexicon"].items()
        },
    }


def analyze_transcript(lines, tz=None):
    """会話本文 1 ファイルを 1 セッションの要約にする。会話が無ければ None。"""
    tools = collections.Counter()
    models = collections.Counter()
    delivery = collections.Counter({"git_commit": 0, "git_push": 0, "pr_create": 0})
    contexts = []
    stamps = []
    cwd = None
    last_assistant_text = ""
    previous = None
    prompts = interrupts = rejections = corrections = 0

    for line in lines:
        if not _TYPE_PREFILTER.search(line):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        stamp = _parse_iso(event.get("timestamp"))

        if kind == "assistant":
            if event.get("isSidechain"):
                continue
            previous = "assistant"
            message = event.get("message")
            if not isinstance(message, dict):
                message = {}
            model = message.get("model")
            if isinstance(model, str) and model and not model.startswith("<"):
                models[model] += 1
            for block in message.get("content") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text" and (block.get("text") or "").strip():
                    last_assistant_text = block["text"].strip()
                elif block.get("type") == "tool_use":
                    name = block.get("name") or "(unknown)"
                    tools[name] += 1
                    if name == "Bash":
                        tool_input = block.get("input")
                        command = str(tool_input.get("command") or "") if isinstance(tool_input, dict) else ""
                        delivery["git_commit"] += len(_GIT_COMMIT.findall(command))
                        delivery["git_push"] += len(_GIT_PUSH.findall(command))
                        delivery["pr_create"] += len(_PR_CREATE.findall(command))
        elif kind == "user":
            category, text = classify_user_event(event)
            if category == "ignore":
                continue
            cwd = cwd or event.get("cwd")
            if category == "interrupt":
                # ツール実行を拒否すると中断の印も続けて記録される。同じ行為を 2 回数えない
                if previous != "rejection":
                    interrupts += 1
            elif category == "rejection":
                rejections += 1
            elif category == "prompt":
                prompts += 1
                if last_assistant_text and "correction" in lexicon_hits(text):
                    corrections += 1
                    if len(contexts) < MAX_CONTEXTS_PER_SESSION:
                        contexts.append({
                            "assistant": mask_secrets(last_assistant_text)[-300:],
                            "user": mask_secrets(text)[:300],
                        })
            previous = category
        else:
            continue
        if stamp:
            stamps.append(stamp)

    if not stamps:
        return None
    first = _local(min(stamps), tz)
    return {
        "date": first.strftime("%Y-%m-%d"),
        "project": os.path.basename(str(cwd or "").rstrip("/")) or "(unknown)",
        "human_prompts": prompts,
        "interrupts": interrupts,
        "rejections": rejections,
        "corrections": corrections,
        "duration_min": round((max(stamps) - min(stamps)).total_seconds() / 60, 1),
        "tools": dict(tools),
        "delivery": dict(delivery),
        "models": dict(models),
        "correction_contexts": contexts,
    }


def _tool_category(name):
    if name.startswith("mcp__"):
        server = name.split("__")[1] if name.count("__") >= 2 else name[5:]
        return "mcp:" + re.sub(r"^claude_ai_", "", server).lower()
    return _TOOL_CATEGORIES.get(name, "other")


def aggregate_sessions(sessions):
    """セッション要約の一覧を全体の指標にまとめる。"""
    if not sessions:
        return {"count": 0}
    tools = collections.Counter()
    categories = collections.Counter()
    models = collections.Counter()
    delivery = collections.Counter()
    delivery_by_month = collections.defaultdict(collections.Counter)
    projects_per_day = collections.defaultdict(set)
    sessions_per_day = collections.Counter()
    for session in sessions:
        for name, count in session["tools"].items():
            tools[name] += count
            categories[_tool_category(name)] += count
        models.update(session["models"])
        delivery.update(session["delivery"])
        delivery_by_month[session["date"][:7]].update(session["delivery"])
        projects_per_day[session["date"]].add(session["project"])
        sessions_per_day[session["date"]] += 1

    prompts = sum(s["human_prompts"] for s in sessions)

    def rate(key):
        return round(sum(s[key] for s in sessions) / prompts, 4) if prompts else 0.0

    project_counts = [len(names) for names in projects_per_day.values()]
    session_counts = list(sessions_per_day.values())
    dates = [s["date"] for s in sessions]
    return {
        "count": len(sessions),
        "coverage": {"first": min(dates), "last": max(dates)},
        "by_month": dict(sorted(collections.Counter(date[:7] for date in dates).items())),
        "human_prompts": prompts,
        "median_human_prompts": _median([s["human_prompts"] for s in sessions]),
        "median_duration_min": _median([s["duration_min"] for s in sessions]),
        "tool_calls_per_prompt": round(sum(tools.values()) / prompts, 2) if prompts else 0.0,
        "correction_rate": rate("corrections"),
        "interrupt_rate": rate("interrupts"),
        "rejection_rate": rate("rejections"),
        "parallelism": {
            "median_projects_per_day": _median(project_counts),
            "max_projects_per_day": max(project_counts),
            "median_sessions_per_day": _median(session_counts),
            "max_sessions_per_day": max(session_counts),
        },
        "tool_categories": dict(categories.most_common()),
        "tools_top": dict(tools.most_common(25)),
        "delivery": dict(delivery),
        "delivery_by_month": {month: dict(counter) for month, counter in sorted(delivery_by_month.items())},
        "models": dict(models.most_common()),
    }


def pick_samples(prompts, per_bucket=6, max_chars=300):
    """カテゴリ×月ごとに、時系列で等間隔に per_bucket 件まで抜き出す。"""
    grouped = collections.defaultdict(lambda: collections.defaultdict(list))
    for prompt in prompts:
        for category in prompt["categories"]:
            grouped[category][prompt["month"]].append(prompt)
    samples = {}
    for category in sorted(grouped):
        samples[category] = {}
        for month in sorted(grouped[category]):
            items = grouped[category][month]
            count = min(per_bucket, len(items))
            picked = [items[i * len(items) // count] for i in range(count)]
            samples[category][month] = [
                {"stamp": item["stamp"], "project": item["project"], "text": _truncate(mask_secrets(item["text"]), max_chars)}
                for item in picked
            ]
    return samples


def _truncate(text, max_chars):
    return text if len(text) <= max_chars else text[:max_chars] + "…"


def _one_line(text):
    return re.sub(r"\s*\n\s*", " ⏎ ", text)


def render_samples(samples, contexts):
    lines = ["# work-persona samples", "", "カテゴリは語彙による機械的な分類。文脈を読んで解釈し直すこと。", ""]
    for category, months in samples.items():
        lines.append("## " + category)
        for month, items in months.items():
            lines.append("### " + month)
            lines.extend("- [%s|%s] %s" % (item["stamp"], item["project"], _one_line(item["text"])) for item in items)
        lines.append("")
    lines.append("## correction_contexts")
    lines.append("訂正の直前に Claude が言っていたこと。原因が指示側か Claude 側かを判断する材料。")
    for context in contexts:
        lines.append("- [%s|%s]" % (context["date"], context["project"]))
        lines.append("  - Claude: " + _one_line(context["assistant"]))
        lines.append("  - User: " + _one_line(context["user"]))
    return "\n".join(lines) + "\n"


def collect_sessions(projects_dir, tz=None, since=None, until=None):
    """会話本文を読み、(セッション要約の一覧, 読めずに飛ばしたファイル数) を返す。

    期間はセッションの開始日で絞る。transcript は安定した形式ではないので、
    想定外の形で落ちたファイルは飛ばして数だけ残す。
    """
    sessions = []
    skipped = 0
    for path in sorted(glob.glob(os.path.join(projects_dir, "*", "*.jsonl"))):
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                summary = analyze_transcript(handle, tz=tz)
        except Exception:  # noqa: BLE001 形式の変化で全体を止めない
            skipped += 1
            continue
        if summary and _in_range(summary["date"], since, until):
            sessions.append(summary)
    return sessions, skipped


def _spread(items, limit):
    if len(items) <= limit:
        return items
    return [items[i * len(items) // limit] for i in range(limit)]


def _write_private(path, text):
    """本人の発言を含むので、所有者だけが読める権限で書く。"""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.chmod(path, 0o600)


def _date_arg(value):
    # 期間は文字列の大小で比べるので、ゼロ埋めの無い日付（2026-1-1）は受け付けない
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError(value)
        return datetime.strptime(value, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise argparse.ArgumentTypeError("YYYY-MM-DD で指定してください: %s" % value)


def main(argv=None):
    home = os.path.expanduser("~/.claude")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--history", default=os.path.join(home, "history.jsonl"))
    parser.add_argument("--projects", default=os.path.join(home, "projects"))
    parser.add_argument("--out", required=True, help="出力ディレクトリ")
    parser.add_argument("--since", type=_date_arg, help="YYYY-MM-DD（この日を含む）")
    parser.add_argument("--until", type=_date_arg, help="YYYY-MM-DD（この日を含む）")
    parser.add_argument("--per-bucket", type=int, default=4, help="カテゴリ×月ごとの発言例の件数")
    parser.add_argument("--max-contexts", type=int, default=60, help="訂正の前後関係を載せる件数")
    args = parser.parse_args(argv)

    if args.since and args.until and args.since > args.until:
        parser.error("--since は --until 以前の日付にしてください")
    if not os.path.isfile(args.history):
        print("history not found: %s" % args.history, file=sys.stderr)
        return 2

    with open(args.history, encoding="utf-8", errors="replace") as handle:
        history, prompts = scan_history(handle, since=args.since, until=args.until)
    sessions, skipped_files = collect_sessions(args.projects, since=args.since, until=args.until)
    contexts = [
        dict(context, date=session["date"], project=session["project"])
        for session in sorted(sessions, key=lambda s: s["date"])
        for context in session["correction_contexts"]
    ]

    metrics = {
        "meta": {
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "since": args.since,
            "until": args.until,
            "history_path": args.history,
            "projects_dir": args.projects,
        },
        "history": history,
        "sessions": dict(aggregate_sessions(sessions), skipped_files=skipped_files),
    }
    os.makedirs(args.out, mode=0o700, exist_ok=True)
    metrics_path = os.path.join(args.out, "metrics.json")
    samples_path = os.path.join(args.out, "samples.md")
    chart_path = os.path.join(args.out, "chart-data.json")
    _write_private(metrics_path, json.dumps(metrics, ensure_ascii=False, indent=2))
    _write_private(chart_path, json.dumps(chart_data(history), ensure_ascii=False))
    _write_private(samples_path, render_samples(pick_samples(prompts, per_bucket=args.per_bucket), _spread(contexts, args.max_contexts)))

    volume = history["volume"]
    coverage = metrics["sessions"].get("coverage") or {}
    print("history : %s 件 / %s 〜 %s" % (volume["prompts_total"], volume["first_day"], volume["last_day"]))
    print("sessions: %s 件 / %s 〜 %s" % (metrics["sessions"]["count"], coverage.get("first"), coverage.get("last")))
    print(metrics_path)
    print(samples_path)
    print(chart_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
