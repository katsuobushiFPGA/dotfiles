"""collect.py のテスト。

実行: python3 -m unittest discover -s dot_claude/skills/work-persona/scripts -p 'test_*.py'
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import collect  # noqa: E402

JST = timezone(timedelta(hours=9))


def ms(year, month, day, hour, minute=0):
    """JST の壁時計時刻をエポックミリ秒にする。"""
    return int(datetime(year, month, day, hour, minute, tzinfo=JST).timestamp() * 1000)


def iso(year, month, day, hour, minute=0):
    """JST の壁時計時刻を transcript と同じ UTC の ISO 文字列にする。"""
    utc = datetime(year, month, day, hour, minute, tzinfo=JST).astimezone(timezone.utc)
    return utc.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def hist(display, ts, project="/w/app", session="s1"):
    return json.dumps(
        {"display": display, "pastedContents": {}, "timestamp": ts, "project": project, "sessionId": session},
        ensure_ascii=False,
    )


def user_event(content, ts, **extra):
    event = {"type": "user", "timestamp": ts, "sessionId": "s1", "cwd": "/w/app", "message": {"role": "user", "content": content}}
    event.update(extra)
    return event


def assistant_event(blocks, ts, model="claude-x"):
    return {"type": "assistant", "timestamp": ts, "sessionId": "s1", "message": {"model": model, "content": blocks}}


def tool_use(name, **tool_input):
    return {"type": "tool_use", "id": "t", "name": name, "input": tool_input}


def tool_result(text, is_error=False):
    return [{"type": "tool_result", "tool_use_id": "t", "content": text, "is_error": is_error}]


class ClassifyUserEventTest(unittest.TestCase):
    def test_string_content_is_human_prompt(self):
        self.assertEqual(collect.classify_user_event(user_event("直して", iso(2026, 11, 2, 10))), ("prompt", "直して"))

    def test_text_blocks_are_joined(self):
        event = user_event([{"type": "text", "text": "これ"}, {"type": "text", "text": "直して"}], iso(2026, 11, 2, 10))
        self.assertEqual(collect.classify_user_event(event), ("prompt", "これ\n直して"))

    def test_tool_result_is_not_a_prompt(self):
        event = user_event(tool_result("ok"), iso(2026, 11, 2, 10))
        self.assertEqual(collect.classify_user_event(event)[0], "tool_result")

    def test_explicit_user_rejection_is_detected(self):
        event = user_event(tool_result("The user doesn't want to proceed with this tool use.", True), iso(2026, 11, 2, 10))
        self.assertEqual(collect.classify_user_event(event)[0], "rejection")

    def test_automatic_permission_denial_is_not_a_user_rejection(self):
        event = user_event(tool_result("Permission for this action was denied by the Claude Code auto mode", True), iso(2026, 11, 2, 10))
        self.assertEqual(collect.classify_user_event(event)[0], "tool_result")

    def test_interruption_marker(self):
        event = user_event([{"type": "text", "text": "[Request interrupted by user for tool use]"}], iso(2026, 11, 2, 10))
        self.assertEqual(collect.classify_user_event(event)[0], "interrupt")

    def test_non_human_events_are_ignored(self):
        ts = iso(2026, 11, 2, 10)
        ignored = [
            user_event("x", ts, isMeta=True),
            user_event("x", ts, isSidechain=True),
            user_event("x", ts, isCompactSummary=True),
            user_event("<task-notification>done</task-notification>", ts),
            user_event("<bash-input>ls</bash-input>", ts),
            user_event("<local-command-caveat>x</local-command-caveat>", ts),
            user_event("<command-name>/clear</command-name>", ts),
            user_event("   ", ts),
            user_event('Another Claude session sent a message:\n<teammate-message teammate_id="a">いや違う</teammate-message>', ts),
            user_event("This session is being continued from a previous conversation that ran out of context.", ts),
        ]
        for event in ignored:
            self.assertEqual(collect.classify_user_event(event)[0], "ignore", event)


class CleanTextTest(unittest.TestCase):
    def test_strips_pasted_and_system_blocks(self):
        raw = '<pasted_content id="a1">長い貼り付け\n2行目</pasted_content> これ直して<system-reminder>x</system-reminder>'
        self.assertEqual(collect.clean_text(raw), "これ直して")

    def test_strips_pasted_block_whose_closing_tag_repeats_the_id(self):
        raw = '<pasted_content id="8ebe">\nいや違うログ\n</pasted_content id="8ebe"> これ教えて'
        self.assertEqual(collect.clean_text(raw), "これ教えて")

    def test_strips_history_paste_placeholders(self):
        self.assertEqual(collect.clean_text("[Pasted text #1 +19 lines] これ何が悪い？"), "これ何が悪い？")
        self.assertEqual(collect.clean_text("[Image #3] 一覧です"), "一覧です")


class LexiconTest(unittest.TestCase):
    def test_categories_are_detected(self):
        hits = collect.lexicon_hits("いや違うって。なんでこうなるの？")
        self.assertIn("correction", hits)
        self.assertIn("why", hits)
        self.assertNotIn("gratitude", hits)

    def test_each_category_counts_once_per_prompt(self):
        self.assertEqual(collect.lexicon_hits("ありがとう、ありがとう").count("gratitude"), 1)

    def test_kanari_is_not_uncertainty(self):
        self.assertNotIn("uncertainty", collect.lexicon_hits("かなり長文が表記されています"))
        self.assertIn("uncertainty", collect.lexicon_hits("これでいいのかな"))

    def test_stakeholder_next_to_japanese(self):
        for text in ("POに確認する", "このQAでテスト", "CSの人に聞く", "ユーザーさんの声"):
            self.assertIn("stakeholder", collect.lexicon_hits(text), text)
        self.assertNotIn("stakeholder", collect.lexicon_hits("POST で送る CSS を直す"))

    def test_deferential_oite_is_not_frustration(self):
        # 「しておいて」の「おい」を苛立ちに数えない
        self.assertNotIn("frustration", collect.lexicon_hits("コミットしておいて"))
        self.assertIn("frustration", collect.lexicon_hits("おいおいおい1480じゃないです"))


class MaskSecretsTest(unittest.TestCase):
    def test_known_token_shapes_are_masked(self):
        text = "key=AKIAABCDEFGHIJKLMNOP token ghp_abcdefghijklmnopqrstuvwxyz0123456789 password=hunter2 Bearer abc.def-ghi"
        masked = collect.mask_secrets(text)
        for secret in ("AKIAABCDEFGHIJKLMNOP", "ghp_abcdefghijklmnopqrstuvwxyz0123456789", "hunter2", "abc.def-ghi"):
            self.assertNotIn(secret, masked)
        self.assertIn("***", masked)

    def test_tokens_adjacent_to_japanese_are_masked(self):
        cases = [
            ("キーはsk-abcdefghijklmnopqrstuvwxyz1234です", "sk-abcdefghijklmnopqrstuvwxyz1234"),
            ("トークンghp_abcdefghijklmnopqrstuvwxyz0123456789を使う", "ghp_abcdefghijklmnopqrstuvwxyz0123456789"),
            ("キーAKIAABCDEFGHIJKLMNOPです", "AKIAABCDEFGHIJKLMNOP"),
        ]
        for text, secret in cases:
            masked = collect.mask_secrets(text)
            self.assertNotIn(secret, masked, text)
            self.assertIn("***", masked)

    def test_more_secret_shapes_are_masked(self):
        cases = [
            ("password: hunter2go", "hunter2go"),
            ('{"password":"hunter2go"}', "hunter2go"),
            ("パスワードはhunter2goです", "hunter2go"),
            ("API_KEY=abcd1234efgh", "abcd1234efgh"),
            ("AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMIK7MDENGbPxRfiCY", "wJalrXUtnFEMIK7MDENGbPxRfiCY"),
            ("pass=aaaa0000", "aaaa0000"),
            ("sk_live_abcdefghijklmnop1234", "sk_live_abcdefghijklmnop1234"),
            ("github_pat_11ABCDEFG0abcdefghijkl", "github_pat_11ABCDEFG0abcdefghijkl"),
            ("AIzaSyA1234567890abcdefghijklmnopqrstuv", "AIzaSyA1234567890abcdefghijklmnopqrstuv"),
            ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.abcDEF123456", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.abcDEF123456"),
            ("postgres://admin:s3cretpw@db.example.com/app", "s3cretpw"),
            ("Bearer  abc.def-ghi12345", "abc.def-ghi12345"),
            ("xoxb-1234567890-abcdefghij", "xoxb-1234567890-abcdefghij"),
            ("-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBg\n-----END PRIVATE KEY-----", "MIIEvQIBADANBg"),
            ("キーは0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdefです", "0123456789abcdef0123456789abcdef"),
        ]
        for text, secret in cases:
            masked = collect.mask_secrets(text)
            self.assertNotIn(secret, masked, text)
            self.assertIn("***", masked, text)

    def test_secrets_without_a_known_prefix_are_masked(self):
        cases = [
            ("https://hooks.slack.com/services/TEXAMPLE/BEXAMPLE/example-webhook-token", "BEXAMPLE/example-webhook-token"),
            ("APP_KEY=base64:AbCdEfGhIjKlMnOpQrStUvWxYz0123456789AbCdEfGh+/AbCdEf=", "+/AbCdEf="),
            ("ENCRYPTION_KEY=abcd1234efgh5678", "abcd1234efgh5678"),
            ("SIGNING_SECRET: abcd1234efgh5678", "abcd1234efgh5678"),
            ("Authorization: Basic dXNlcjpwYXNzd29yZA==", "dXNlcjpwYXNzd29yZA=="),
            ("Authorization: token abcdefgh12345678", "abcdefgh12345678"),
            ("キーはwJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY12です", "wJalrXUtnFEMI/K7MDENG"),
        ]
        for text, secret in cases:
            masked = collect.mask_secrets(text)
            self.assertNotIn(secret, masked, text)
            self.assertIn("***", masked, text)

    def test_paths_survive(self):
        text = "workspace/demoapps/docs/design/mock/customer/settings/index を見て"
        self.assertEqual(collect.mask_secrets(text), text)

    def test_ordinary_prose_and_identifiers_survive(self):
        for text in ("パスワードの変更と設定", "トークンは後で発行します", "getAdminCustomerPlan の404を変更", "T_CUSTOMER_CONTACT_FORM にカラム追加", "https://example.com/pull/1699 を見て"):
            self.assertEqual(collect.mask_secrets(text), text)

    def test_plain_text_is_untouched(self):
        self.assertEqual(collect.mask_secrets("パスワードの変更と設定"), "パスワードの変更と設定")


class AnalyzeHistoryTest(unittest.TestCase):
    def setUp(self):
        lines = [
            hist("/clear", ms(2026, 11, 2, 10)),  # 月曜
            hist("/model opus", ms(2026, 11, 2, 10, 5)),
            hist("いや違うって。なんでこうなるの？", ms(2026, 11, 2, 11)),
            hist("ありがとうございます。一旦これでOKです", ms(2026, 11, 2, 22), project="/w/api", session="s2"),
            hist("続けて", ms(2026, 11, 7, 2)),  # 土曜の深夜
            hist("exit", ms(2026, 11, 7, 3)),
            hist("x" * 400, ms(2026, 10, 30, 15)),
            "{broken json",
            "",
        ]
        self.result = collect.analyze_history(lines, tz=JST)

    def test_volume(self):
        volume = self.result["volume"]
        self.assertEqual(volume["prompts_total"], 7)
        self.assertEqual(volume["slash_total"], 2)
        self.assertEqual(volume["natural_total"], 4)  # exit は雑音として除く
        self.assertEqual(volume["active_days"], 3)
        self.assertEqual(volume["sessions"], 2)
        self.assertEqual(volume["skipped_lines"], 1)

    def test_slash_commands(self):
        self.assertEqual(self.result["slash_commands"], {"/clear": 1, "/model": 1})

    def test_time_distribution(self):
        time = self.result["time"]
        self.assertEqual(time["by_hour"][10], 2)
        self.assertEqual(time["by_hour"][2], 1)
        self.assertEqual(time["by_weekday"]["Sat"], 2)
        self.assertEqual(time["by_month"], {"2026-10": 1, "2026-11": 6})
        self.assertEqual(time["late_night_by_month"], {"2026-11": 2})
        self.assertAlmostEqual(time["weekend_ratio"], 2 / 7, places=3)

    def test_day_span(self):
        span = self.result["time"]["day_span"]
        # 11/2 は 10 時〜22 時の 12 時間
        self.assertEqual(span["long_days"], 1)
        self.assertEqual(span["max_span_hours"], 12.0)

    def test_work_day_starts_at_four(self):
        # 23 時から翌 2 時まで続けた作業は 1 日として数え、翌朝 10 時からは別の日
        lines = [
            hist("夜の作業です", ms(2026, 11, 2, 23)),
            hist("まだ続けます", ms(2026, 11, 3, 2)),
            hist("朝の作業です", ms(2026, 11, 3, 10)),
            hist("夕方の作業です", ms(2026, 11, 3, 18)),
        ]
        result = collect.analyze_history(lines, tz=JST)
        self.assertEqual(result["volume"]["active_days"], 2)
        span = result["time"]["day_span"]
        self.assertEqual(span["max_span_hours"], 8.0)
        self.assertEqual(span["long_days"], 0)

    def test_active_hours_ignore_gaps(self):
        # 朝と夜に 1 回ずつだけなら、間隔は 13 時間でも動いていた時間帯は 2 つ
        lines = [hist("朝だけ", ms(2026, 11, 2, 8)), hist("夜だけ", ms(2026, 11, 2, 21))]
        span = collect.analyze_history(lines, tz=JST)["time"]["day_span"]
        self.assertEqual(span["long_days"], 1)
        self.assertEqual(span["median_active_hours"], 2.0)
        self.assertEqual(span["long_active_days"], 0)

    def test_long_active_day_needs_twelve_distinct_hours(self):
        eleven = [hist("作業 %d" % h, ms(2026, 11, 2, h)) for h in range(9, 20)]
        twelve = [hist("作業 %d" % h, ms(2026, 11, 3, h)) for h in range(9, 21)]
        span = collect.analyze_history(eleven + twelve, tz=JST)["time"]["day_span"]
        self.assertEqual(span["long_active_days"], 1)
        self.assertEqual(span["long_active_days_by_month"], {"2026-11": 1})

    def test_broken_timestamp_is_skipped(self):
        lines = [hist("普通の依頼です", ms(2026, 11, 2, 10)), hist("壊れた行", 1e300), hist("壊れた行", 1e20)]
        result = collect.analyze_history(lines, tz=JST)
        self.assertEqual(result["volume"]["prompts_total"], 1)
        self.assertEqual(result["volume"]["skipped_lines"], 2)

    def test_until_includes_the_whole_day(self):
        lines = [hist("当日の夜です", ms(2026, 11, 30, 23, 30)), hist("翌日です", ms(2026, 12, 1, 0, 30))]
        result = collect.analyze_history(lines, tz=JST, since="2026-11-30", until="2026-11-30")
        self.assertEqual(result["volume"]["prompts_total"], 1)

    def test_prompt_style(self):
        style = self.result["prompt_style"]
        self.assertEqual(style["length_buckets"], {"<=10": 1, "<=30": 2, "<=100": 0, "<=300": 0, ">300": 1})
        self.assertAlmostEqual(style["question_ratio"], 1 / 4)
        self.assertAlmostEqual(style["polite_ratio"], 1 / 4)

    def test_lexicon_counts_and_monthly_trend(self):
        lexicon = self.result["lexicon"]
        self.assertEqual(lexicon["correction"]["count"], 1)
        self.assertEqual(lexicon["gratitude"]["by_month"], {"2026-11": 1})
        self.assertEqual(lexicon["provisional"]["count"], 1)

    def test_projects(self):
        self.assertEqual(self.result["projects"]["top"]["app"], 6)
        self.assertEqual(self.result["projects"]["distinct_by_month"]["2026-11"], 2)
        self.assertEqual(self.result["projects"]["top_by_month"]["2026-11"], {"app": 5, "api": 1})

    def test_sentence_starting_with_slash_is_not_a_command(self):
        lines = [
            hist("/self-reviewスキルを回して直してほしい", ms(2026, 11, 2, 10)),
            hist("/Users/me/.claude/plans/handoff.md", ms(2026, 11, 2, 11)),
            hist("/fix-loop /self-review --max 3", ms(2026, 11, 2, 12)),
            hist("/plugin:skill-name", ms(2026, 11, 2, 13)),
        ]
        result = collect.analyze_history(lines, tz=JST)
        self.assertEqual(result["slash_commands"], {"/fix-loop": 1, "/plugin:skill-name": 1})
        self.assertEqual(result["volume"]["natural_total"], 2)

    def test_since_until_filter(self):
        lines = [hist("古い依頼です", ms(2026, 10, 1, 10)), hist("新しい依頼です", ms(2026, 11, 2, 10))]
        result = collect.analyze_history(lines, tz=JST, since="2026-11-01", until="2026-11-30")
        self.assertEqual(result["volume"]["prompts_total"], 1)


class ChartDataTest(unittest.TestCase):
    def test_shape_for_report_template(self):
        lines = [
            hist("なんでこうなるの？", ms(2026, 10, 30, 15)),
            hist("いや違うって", ms(2026, 11, 2, 11)),
            hist("続けて", ms(2026, 11, 7, 2)),
        ]
        data = collect.chart_data(collect.analyze_history(lines, tz=JST))
        self.assertEqual(data["months"], ["2026-10", "2026-11"])
        self.assertEqual(data["prompts"], [1, 2])
        self.assertEqual(data["natural"], [1, 2])
        self.assertEqual(data["late_night"], [0, 1])
        self.assertEqual(data["long_days"], [0, 0])
        self.assertEqual(data["long_active_days"], [0, 0])
        self.assertEqual(len(data["by_hour"]), 24)
        self.assertEqual(data["lexicon_pct"]["why"], [100.0, 0.0])
        self.assertEqual(data["lexicon_pct"]["correction"], [0.0, 50.0])
        self.assertEqual(set(data["lexicon_pct"]), set(collect.LEXICON))

    def test_months_without_prompts_are_kept_as_zero(self):
        lines = [hist("年末の依頼です", ms(2026, 11, 20, 10)), hist("年明けの依頼です", ms(2027, 2, 3, 10))]
        data = collect.chart_data(collect.analyze_history(lines, tz=JST))
        self.assertEqual(data["months"], ["2026-11", "2026-12", "2027-01", "2027-02"])
        self.assertEqual(data["prompts"], [1, 0, 0, 1])
        self.assertEqual(data["lexicon_pct"]["why"], [0.0, 0.0, 0.0, 0.0])

    def test_rounding_and_slash_only_month(self):
        lines = [hist("なんでこうなるの", ms(2026, 10, 1, 10)), hist("続きをお願いします", ms(2026, 10, 1, 11)),
                 hist("これで進めましょう", ms(2026, 10, 1, 12)), hist("/clear", ms(2026, 11, 2, 10))]
        data = collect.chart_data(collect.analyze_history(lines, tz=JST))
        self.assertEqual(data["lexicon_pct"]["why"], [33.3, 0.0])
        self.assertEqual(data["natural"], [3, 0])

    def test_template_reads_only_keys_that_exist(self):
        import re
        template = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets", "report-template.html")
        with open(template, encoding="utf-8") as f:
            script = f.read().split("<script>")[1]
        data = collect.chart_data(collect.analyze_history([], tz=JST))
        self.assertTrue(set(re.findall(r"\bD\.([a-z_]+)", script)) <= set(data))
        lex = re.search(r"const LEX = (\[\[.*?\]\])", script, re.DOTALL).group(1)
        self.assertTrue(set(re.findall(r'\["([a-z_]+)",', lex)) <= set(collect.LEXICON))

    def test_empty_history(self):
        data = collect.chart_data(collect.analyze_history([], tz=JST))
        self.assertEqual(len(data["by_hour"]), 24)
        self.assertEqual(data["months"], [])
        self.assertEqual(data["lexicon_pct"]["why"], [])


class AnalyzeTranscriptTest(unittest.TestCase):
    def setUp(self):
        events = [
            user_event("一覧画面を直して", iso(2026, 11, 2, 10, 0)),
            assistant_event([{"type": "text", "text": "ボタンを青にしました"}, tool_use("Edit", file_path="a.tsx")], iso(2026, 11, 2, 10, 1)),
            user_event(tool_result("ok"), iso(2026, 11, 2, 10, 1)),
            assistant_event([tool_use("Bash", command="git add -A && git commit -m x && git push")], iso(2026, 11, 2, 10, 2)),
            user_event(tool_result("The user doesn't want to proceed with this tool use.", True), iso(2026, 11, 2, 10, 2)),
            user_event("いや違うって、緑にしてほしい", iso(2026, 11, 2, 10, 5)),
            assistant_event([tool_use("mcp__notion__notion-fetch", id="p"), tool_use("Bash", command="gh pr create --draft")], iso(2026, 11, 2, 10, 6)),
            user_event([{"type": "text", "text": "[Request interrupted by user]"}], iso(2026, 11, 2, 10, 7)),
            user_event("ありがとう", iso(2026, 11, 2, 10, 30)),
            user_event("x", iso(2026, 11, 2, 10, 31), isMeta=True),
            {"type": "ai-title", "title": "t"},
        ]
        self.summary = collect.analyze_transcript([json.dumps(e, ensure_ascii=False) for e in events] + ["{bad"], tz=JST)

    def test_turn_counts(self):
        self.assertEqual(self.summary["human_prompts"], 3)
        self.assertEqual(self.summary["interrupts"], 1)
        self.assertEqual(self.summary["rejections"], 1)
        self.assertEqual(self.summary["duration_min"], 30.0)
        self.assertEqual(self.summary["project"], "app")
        self.assertEqual(self.summary["date"], "2026-11-02")

    def test_tools_and_delivery(self):
        self.assertEqual(self.summary["tools"], {"Edit": 1, "Bash": 2, "mcp__notion__notion-fetch": 1})
        self.assertEqual(self.summary["delivery"], {"git_commit": 1, "git_push": 1, "pr_create": 1})
        self.assertEqual(self.summary["models"], {"claude-x": 3})

    def test_corrections_keep_preceding_assistant_text(self):
        self.assertEqual(self.summary["corrections"], 1)
        context = self.summary["correction_contexts"][0]
        self.assertEqual(context["assistant"], "ボタンを青にしました")
        self.assertEqual(context["user"], "いや違うって、緑にしてほしい")

    def test_date_uses_local_timezone(self):
        # JST 11/3 02:00 は UTC では 11/2
        events = [user_event("直して", iso(2026, 11, 3, 2)), assistant_event([{"type": "text", "text": "x"}], iso(2026, 11, 3, 2, 1))]
        summary = collect.analyze_transcript([json.dumps(e) for e in events], tz=JST)
        self.assertEqual(summary["date"], "2026-11-03")

    def test_rejection_followed_by_interrupt_counts_once(self):
        events = [
            user_event("直して", iso(2026, 11, 2, 10)),
            assistant_event([tool_use("Bash", command="rm -rf x")], iso(2026, 11, 2, 10, 1)),
            user_event(tool_result("The user doesn't want to proceed with this tool use.", True), iso(2026, 11, 2, 10, 2)),
            user_event([{"type": "text", "text": "[Request interrupted by user for tool use]"}], iso(2026, 11, 2, 10, 2)),
        ]
        summary = collect.analyze_transcript([json.dumps(e) for e in events], tz=JST)
        self.assertEqual(summary["rejections"], 1)
        self.assertEqual(summary["interrupts"], 0)

    def test_context_is_masked_before_truncation(self):
        secret = "ghp_" + "a" * 36
        events = [
            user_event("直して", iso(2026, 11, 2, 10)),
            assistant_event([{"type": "text", "text": "完了しました"}], iso(2026, 11, 2, 10, 1)),
            user_event("いや違う " + "x" * 280 + " " + secret, iso(2026, 11, 2, 10, 2)),
        ]
        context = collect.analyze_transcript([json.dumps(e) for e in events], tz=JST)["correction_contexts"][0]
        self.assertNotIn("ghp_", context["user"])

    def test_unexpected_shapes_do_not_crash(self):
        events = [
            user_event("直して", iso(2026, 11, 2, 10)),
            {"type": "assistant", "timestamp": iso(2026, 11, 2, 10, 1), "message": "text only"},
            {"type": "assistant", "timestamp": iso(2026, 11, 2, 10, 1), "message": {"model": 5, "content": [{"type": "tool_use", "name": "Bash", "input": "ls"}]}},
            user_event([{"type": "text", "text": None}], iso(2026, 11, 2, 10, 2)),
            {"type": "user", "timestamp": "2026-11-02T01:03:00", "message": {"content": "時刻にタイムゾーンが無い"}},
        ]
        summary = collect.analyze_transcript([json.dumps(e) for e in events], tz=JST)
        self.assertEqual(summary["human_prompts"], 2)
        self.assertEqual(summary["tools"], {"Bash": 1})

    def test_synthetic_model_is_not_counted(self):
        events = [
            user_event("直して", iso(2026, 11, 2, 10)),
            assistant_event([{"type": "text", "text": "x"}], iso(2026, 11, 2, 10, 1), model="<synthetic>"),
        ]
        summary = collect.analyze_transcript([json.dumps(e) for e in events], tz=JST)
        self.assertEqual(summary["models"], {})

    def test_empty_transcript_returns_none(self):
        self.assertIsNone(collect.analyze_transcript(['{"type":"ai-title"}'], tz=JST))


class AggregateSessionsTest(unittest.TestCase):
    def test_rollup(self):
        def session(date, project, prompts, tools, corrections=0, interrupts=0, duration=10.0):
            return {
                "date": date, "project": project, "human_prompts": prompts, "interrupts": interrupts, "rejections": 0,
                "corrections": corrections, "duration_min": duration, "tools": tools,
                "delivery": {"git_commit": 1, "git_push": 0, "pr_create": 0}, "models": {"m": 1}, "correction_contexts": [],
            }

        sessions = [
            session("2026-11-02", "app", 4, {"Edit": 6, "mcp__notion__notion-fetch": 2}, corrections=1, interrupts=1),
            session("2026-11-02", "api", 2, {"Bash": 4}, duration=30.0),
            session("2026-11-03", "app", 4, {"Read": 8}),
        ]
        rollup = collect.aggregate_sessions(sessions)
        self.assertEqual(rollup["count"], 3)
        self.assertEqual(rollup["coverage"], {"first": "2026-11-02", "last": "2026-11-03"})
        self.assertEqual(rollup["by_month"], {"2026-11": 3})
        self.assertEqual(rollup["human_prompts"], 10)
        self.assertEqual(rollup["tool_calls_per_prompt"], 2.0)
        self.assertEqual(rollup["correction_rate"], 0.1)
        self.assertEqual(rollup["interrupt_rate"], 0.1)
        self.assertEqual(rollup["median_duration_min"], 10.0)
        self.assertEqual(rollup["parallelism"], {"median_projects_per_day": 1.5, "max_projects_per_day": 2, "median_sessions_per_day": 1.5, "max_sessions_per_day": 2})
        self.assertEqual(rollup["tool_categories"], {"edit": 6, "shell": 4, "read": 8, "mcp:notion": 2})
        self.assertEqual(rollup["delivery"]["git_commit"], 3)

    def test_no_sessions(self):
        self.assertEqual(collect.aggregate_sessions([])["count"], 0)


class PickSamplesTest(unittest.TestCase):
    def setUp(self):
        self.prompts = [
            {"text": "いや違うって %d ghp_abcdefghijklmnopqrstuvwxyz0123456789" % i, "month": "2026-11", "stamp": "11-02 10:%02d" % i, "project": "app", "categories": ["correction"]}
            for i in range(20)
        ] + [{"text": "なんでこうなるの", "month": "2026-10", "stamp": "10-30 15:00", "project": "api", "categories": ["why"]}]

    def test_capped_per_category_and_month(self):
        samples = collect.pick_samples(self.prompts, per_bucket=5)
        self.assertEqual(len(samples["correction"]["2026-11"]), 5)
        self.assertEqual(len(samples["why"]["2026-10"]), 1)

    def test_deterministic_and_spread(self):
        first = collect.pick_samples(self.prompts, per_bucket=5)
        self.assertEqual(first, collect.pick_samples(self.prompts, per_bucket=5))
        stamps = [s["stamp"] for s in first["correction"]["2026-11"]]
        self.assertEqual(len(set(stamps)), 5)
        self.assertEqual(stamps, sorted(stamps))
        self.assertEqual(stamps[0], "11-02 10:00")
        self.assertGreaterEqual(stamps[-1], "11-02 10:12")

    def test_samples_are_masked_and_truncated(self):
        secret = "ghp_" + "a" * 36
        prompts = [{"text": "あ" * 40 + secret + "い" * 400, "month": "2026-11", "stamp": "s", "project": "p", "categories": ["long"]}]
        sample = collect.pick_samples(prompts, per_bucket=1, max_chars=50)["long"]["2026-11"][0]
        self.assertLessEqual(len(sample["text"]), 51)
        self.assertNotIn("ghp_", sample["text"])
        masked = collect.pick_samples(self.prompts, per_bucket=1)["correction"]["2026-11"][0]["text"]
        self.assertNotIn("ghp_", masked)


class CliTest(unittest.TestCase):
    def test_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            history = os.path.join(tmp, "history.jsonl")
            projects = os.path.join(tmp, "projects", "-w-app")
            os.makedirs(projects)
            with open(history, "w", encoding="utf-8") as f:
                f.write(hist("いや違うって。なんでこうなるの？", ms(2026, 11, 2, 11)) + "\n")
                f.write(hist("ありがとうございます", ms(2026, 11, 2, 12)) + "\n")
            with open(os.path.join(projects, "s1.jsonl"), "w", encoding="utf-8") as f:
                f.write(json.dumps(user_event("直して", iso(2026, 11, 2, 11)), ensure_ascii=False) + "\n")
                f.write(json.dumps(assistant_event([tool_use("Edit")], iso(2026, 11, 2, 11, 1)), ensure_ascii=False) + "\n")
            with open(os.path.join(projects, "broken.jsonl"), "wb") as f:
                f.write(b"\xff\xfe not json\n")
            out = os.path.join(tmp, "out")
            script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "collect.py")
            proc = subprocess.run(
                [sys.executable, script, "--history", history, "--projects", os.path.join(tmp, "projects"), "--out", out],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            with open(os.path.join(out, "metrics.json"), encoding="utf-8") as f:
                metrics = json.load(f)
            self.assertEqual(metrics["history"]["volume"]["prompts_total"], 2)
            self.assertEqual(metrics["sessions"]["count"], 1)
            self.assertEqual(metrics["sessions"]["tool_categories"], {"edit": 1})
            with open(os.path.join(out, "samples.md"), encoding="utf-8") as f:
                samples = f.read()
            self.assertIn("いや違うって", samples)
            self.assertIn("correction", samples)
            self.assertIn("metrics.json", proc.stdout)
            with open(os.path.join(out, "chart-data.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["months"], ["2026-11"])

    def _run(self, tmp, *extra):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "collect.py")
        return subprocess.run(
            [sys.executable, script, "--history", os.path.join(tmp, "history.jsonl"), "--projects", os.path.join(tmp, "projects"), "--out", os.path.join(tmp, "out")] + list(extra),
            capture_output=True, text=True,
        )

    def _fixture(self, tmp):
        projects = os.path.join(tmp, "projects", "-w-app")
        os.makedirs(projects)
        with open(os.path.join(tmp, "history.jsonl"), "w", encoding="utf-8") as f:
            f.write(hist("10月の依頼です", ms(2026, 10, 30, 11)) + "\n")
            f.write(hist("11月の依頼です", ms(2026, 11, 2, 11)) + "\n")
        for name, day in (("old", 30), ("new", 2)):
            month = 10 if name == "old" else 11
            events = [
                user_event("直して", iso(2026, month, day, 11)),
                assistant_event([{"type": "text", "text": "青にしました"}], iso(2026, month, day, 11, 1)),
                user_event("いや違う、緑で\n2行目", iso(2026, month, day, 11, 2)),
            ]
            with open(os.path.join(projects, name + ".jsonl"), "w", encoding="utf-8") as f:
                f.write("\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n")
        with open(os.path.join(projects, "weird.jsonl"), "w", encoding="utf-8") as f:
            f.write('{"type":"assistant","timestamp":"2026-11-02T02:00:00.000Z","message":{"content":5}}\n')
        return projects

    def test_since_filters_sessions_and_renders_contexts(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._fixture(tmp)
            proc = self._run(tmp, "--since", "2026-11-01")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            with open(os.path.join(tmp, "out", "metrics.json"), encoding="utf-8") as f:
                metrics = json.load(f)
            self.assertEqual(metrics["history"]["volume"]["prompts_total"], 1)
            self.assertEqual(metrics["sessions"]["count"], 1)
            self.assertEqual(metrics["sessions"]["skipped_files"], 1)
            with open(os.path.join(tmp, "out", "samples.md"), encoding="utf-8") as f:
                samples = f.read()
            self.assertIn("  - Claude: 青にしました", samples)
            self.assertIn("  - User: いや違う、緑で ⏎ 2行目", samples)
            self.assertEqual(os.stat(os.path.join(tmp, "out", "samples.md")).st_mode & 0o077, 0)

    def test_since_after_until_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._fixture(tmp)
            proc = self._run(tmp, "--since", "2026-11-02", "--until", "2026-11-01")
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("--since", proc.stderr)

    def test_invalid_date_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._fixture(tmp)
            proc = self._run(tmp, "--since", "2026-1-1")
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("YYYY-MM-DD", proc.stderr)

    def test_missing_history_fails_with_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "collect.py")
            proc = subprocess.run(
                [sys.executable, script, "--history", os.path.join(tmp, "none.jsonl"), "--projects", tmp, "--out", os.path.join(tmp, "o")],
                capture_output=True, text=True,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("history", proc.stderr)


if __name__ == "__main__":
    unittest.main()
