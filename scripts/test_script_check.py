#!/usr/bin/env python3
"""script_check.py 的測試。執行：python3 test_script_check.py"""
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import script_check as sc


class ReadNumber(unittest.TestCase):
    def test_integers(self):
        cases = {0: "零", 5: "五", 10: "十", 15: "十五", 20: "二十", 45: "四十五", 100: "一百",
                 105: "一百零五", 110: "一百一十", 1200: "一千二百", 1005: "一千零五",
                 10000: "一萬", 10050: "一萬零五十", 12000: "一萬二千", 100000: "十萬",
                 100000001: "一億零一"}
        for n, want in cases.items():
            self.assertEqual(sc.read_integer(n), want, n)

    def test_decimal_and_separator(self):
        self.assertEqual(sc.read_number("3.5"), "三點五")
        self.assertEqual(sc.read_number("1,200"), "一千二百")
        self.assertEqual(sc.read_number("0.25"), "零點二五")
        self.assertEqual(sc.read_number("1,200,000"), "一百二十萬")  # 有千分位就不是電話

    def test_digit_by_digit(self):
        self.assertEqual(sc.read_number("0912345678"), "零九一二三四五六七八")
        self.assertEqual(sc.read_number("2026", "年"), "二零二六")
        self.assertEqual(sc.read_number("2026", "元"), "二千零二十六")


class English(unittest.TestCase):
    def test_acronym_by_letter(self):
        self.assertEqual(sc.english_units("AI"), 2)
        self.assertEqual(sc.english_units("SEO"), 3)
        self.assertEqual(sc.english_units("WWW"), 9)

    def test_syllables(self):
        self.assertEqual(sc.english_units("Reels"), 1)
        self.assertEqual(sc.english_units("Instagram"), 3)
        self.assertEqual(sc.english_units("TikTok"), 2)
        self.assertEqual(sc.english_units("YouTube"), 2)
        self.assertEqual(sc.english_units("Google"), 2)
        self.assertEqual(sc.english_units("LINE"), 1)  # 當一個詞唸
        self.assertEqual(sc.english_units("APP"), 3)  # 台灣習慣一個字母一個字母唸
        self.assertEqual(sc.english_units("app"), 3)

    def test_non_letters(self):
        self.assertEqual(sc.english_units("---"), 0)


class SpokenUnits(unittest.TestCase):
    def test_pure_chinese_ignores_punctuation(self):
        self.assertEqual(sc.spoken_units("你好，世界！")["units"], 4)
        self.assertEqual(sc.spoken_units("「真的嗎？」……對。")["units"], 4)

    def test_mixed(self):
        info = sc.spoken_units("用 AI 寫 Reels 腳本，30 秒就好")
        # 用寫腳本秒就好 = 7、AI = 2、Reels = 1、30 → 三十 = 2
        self.assertEqual(info["cjk"], 7)
        self.assertEqual(info["english_units"], 3)
        self.assertEqual(info["number_units"], 2)
        self.assertEqual(info["units"], 12)

    def test_percent_and_time(self):
        self.assertEqual(sc.spoken_units("30%")["units"], 5)  # 百分之三十
        self.assertEqual(sc.spoken_units("10:30")["units"], 5)  # 十點三十分
        self.assertEqual(sc.spoken_units("9:00")["units"], 2)  # 九點

    def test_year(self):
        self.assertEqual(sc.spoken_units("2026年")["units"], 5)

    def test_stage_directions_and_placeholders_not_counted(self):
        info = sc.spoken_units("先看這裡（停一拍）價格是【請填：實際價格】元")
        self.assertEqual(info["units"], 8)
        self.assertEqual(info["placeholders"], ["【請填：實際價格】"])

    def test_number_list(self):
        self.assertEqual(sc.spoken_units("3 個步驟，省 1,200 元")["number_list"], ["3", "1,200"])

    def test_empty(self):
        self.assertEqual(sc.spoken_units("")["units"], 0)
        self.assertEqual(sc.spoken_units("。，！\n")["units"], 0)

    def test_bopomofo_counts(self):
        self.assertEqual(sc.spoken_units("ㄅㄆㄇ")["units"], 3)


class Estimate(unittest.TestCase):
    def test_seconds_and_back(self):
        self.assertAlmostEqual(sc.seconds_for(240, 240), 60.0)
        self.assertAlmostEqual(sc.seconds_for(180, 240), 45.0)
        self.assertEqual(sc.units_for(45, 240), 180)
        self.assertEqual(sc.units_for(30, 220), 110)

    def test_speed_changes_estimate(self):
        self.assertGreater(sc.seconds_for(200, 220), sc.seconds_for(200, 270))

    def test_research_range_matches(self):
        # 研究整理：45 秒約 165–200 字、30 秒約 110–135 字
        self.assertEqual((sc.units_for(45, 220), sc.units_for(45, 270)), (165, 202))
        self.assertEqual((sc.units_for(30, 220), sc.units_for(30, 270)), (110, 135))

    def test_verdict(self):
        self.assertEqual(sc.verdict(45, 45), "合格")
        self.assertEqual(sc.verdict(49, 45), "合格")
        self.assertEqual(sc.verdict(51, 45), "太長")
        self.assertEqual(sc.verdict(39, 45), "太短")


class Pause(unittest.TestCase):
    def test_only_stage_directions_with_seconds_count(self):
        self.assertEqual(sc.pause_seconds("壓一下（動作 2 秒）再放開（停一拍）(停 1.5 秒)"), 3.5)
        self.assertEqual(sc.pause_seconds("煮 30 秒就好"), 0)
        self.assertEqual(sc.spoken_units("壓一下（動作 2 秒）")["units"], 3)


class Plan(unittest.TestCase):
    def test_all_lengths_and_structures_cover_whole_video(self):
        for structure in sc.STRUCTURES:
            for seconds in (15, 30, 45, 60, 90, 20, 37, 75, 120):
                rows = sc.plan(seconds, structure)
                self.assertEqual(rows[0]["start"], 0)
                self.assertEqual(rows[-1]["end"], seconds, (structure, seconds))
                for a, b in zip(rows, rows[1:]):
                    self.assertEqual(a["end"], b["start"])
                    self.assertGreater(a["end"], a["start"])

    def test_hook_is_about_ten_seconds_and_first_beat_is_short(self):
        for opening, spec in sc.OPENINGS.items():
            structure = "skit" if opening == "skit" else None
            for seconds, hook in ((15, 4), (30, 8), (45, 10), (60, 10), (90, 10)):
                rows = sc.plan(seconds, structure, opening=opening)
                self.assertLessEqual(rows[0]["end"], 3, (opening, seconds))
                self.assertIn(hook, [r["end"] for r in rows], (opening, seconds))

    def test_short_video_has_fewer_segments(self):
        self.assertLess(len(sc.plan(15)), len(sc.plan(45)))
        self.assertLess(len(sc.plan(45)), len(sc.plan(60)))

    def test_turn_count(self):
        def turns(seconds, structure="mistake"):
            return sum("轉折" in r["segment"] for r in sc.plan(seconds, structure))
        self.assertEqual(turns(15), 0)
        self.assertEqual(turns(30), 1)
        self.assertEqual(turns(45), 1)
        self.assertEqual(turns(60), 2)
        self.assertEqual(turns(90), 2)

    def test_every_structure_has_at_most_two_turns(self):
        for structure in sc.STRUCTURES:
            for seconds in (15, 30, 45, 60, 90):
                n = sum("轉折" in r["segment"] for r in sc.plan(seconds, structure))
                self.assertLessEqual(n, 1 if seconds < 55 else 2, (structure, seconds))

    def test_turn_position_roughly_matches_research(self):
        # 研究整理：45 秒轉折約 20–25 秒、30 秒約 12–15 秒（業界經驗，允許前後幾秒）
        t45 = next(r for r in sc.plan(45) if r["segment"] == "轉折")
        t30 = next(r for r in sc.plan(30) if r["segment"] == "轉折")
        self.assertTrue(17 <= t45["start"] <= 25, t45)
        self.assertTrue(10 <= t30["start"] <= 17, t30)

    def test_too_short(self):
        with self.assertRaises(ValueError):
            sc.plan(5)

    def test_units_follow_speed(self):
        slow = sum(r["units"] for r in sc.plan(45, cpm=220))
        fast = sum(r["units"] for r in sc.plan(45, cpm=270))
        self.assertLess(slow, fast)


class Openings(unittest.TestCase):
    def test_every_route_covers_whole_video(self):
        for opening in sc.OPENINGS:
            for structure in sc.STRUCTURES:
                if (structure == "skit") != (opening == "skit"):
                    continue
                for seconds in (15, 30, 45, 60, 90):
                    rows = sc.plan(seconds, structure, opening=opening)
                    self.assertEqual(rows[-1]["end"], seconds, (opening, structure, seconds))
                    for a, b in zip(rows, rows[1:]):
                        self.assertEqual(a["end"], b["start"])
                    self.assertTrue(all(r["end"] > r["start"] for r in rows))

    def test_visual_routes_return_to_topic_in_time(self):
        for opening in ("spectacle", "cliffhanger", "contrast", "argument"):
            for seconds in (15, 30, 45, 60, 90):
                bridge = next(r for r in sc.plan(seconds, opening=opening) if r["segment"] == "接回主題")
                self.assertLessEqual(bridge["start"], 7)

    def test_skit_host_steps_out_in_time(self):
        for seconds in (15, 30, 45, 60, 90):
            out = next(r for r in sc.plan(seconds, "skit") if r["segment"] == "主角跳出來，接回主題")
            self.assertLessEqual(out["start"], min(11, seconds * 0.35), seconds)

    def test_cliffhanger_reveals_before_the_ending(self):
        for seconds in (15, 45, 90):
            labels = [r["segment"] for r in sc.plan(seconds, opening="cliffhanger")]
            self.assertEqual(labels[-2:], ["交代開頭畫面的結果", "收尾和行動"])

    def test_opening_seconds_override(self):
        self.assertEqual(sc.plan(45, opening="spectacle", opening_seconds=10)[2]["start"], 10)
        rows = sc.plan(45, opening="contrast", opening_seconds=5)
        self.assertEqual([r["end"] for r in rows[:2]], [3, 5])
        with self.assertRaises(ValueError):
            sc.plan(15, opening="spectacle", opening_seconds=12)
        with self.assertRaises(ValueError):
            sc.plan(45, opening="contrast", opening_seconds=1)

    def test_skit_cannot_mix_with_other_structure(self):
        with self.assertRaises(ValueError):
            sc.plan(45, "steps", opening="skit")
        with self.assertRaises(ValueError):
            sc.plan(45, "skit", opening="why")
        self.assertEqual(sc.resolve(None, "skit"), ("skit", "skit"))

    def why(self, text, opening, **kw):
        return " ".join(h["why"] for h in sc.lint_opening(text, opening, **kw))

    def test_silent_lead_is_allowed_for_visual_but_not_for_why(self):
        text = "（畫面 2 秒）\n船底破一個洞。\n（接回主題）你的廣告也一樣。"
        self.assertEqual(self.why(text, "spectacle"), "")
        self.assertIn("沒有人講話", self.why(text, "why"))
        self.assertIn("沒有人講話", self.why(text.replace("2 秒", "5 秒"), "spectacle"))

    def test_bridge_missing_or_late(self):
        self.assertIn("沒有標（接回主題）", self.why("船底破一個洞。", "spectacle"))
        late = "字" * 48 + "（接回主題）你的廣告也一樣。"
        self.assertIn("才接回主題", self.why(late, "contrast"))
        ok = "字" * 40 + "（接回主題）你的廣告也一樣。"
        self.assertEqual(self.why(ok, "skit"), "")
        self.assertEqual(self.why(ok, "argument"), "")
        self.assertIn("才接回主題", self.why(ok, "skit", target=15))

    def test_cliffhanger_needs_result_after_bridge(self):
        base = "球快要打到了。\n（接回主題）你的廣告也是這樣。"
        self.assertIn("沒有標（交代結果）", self.why(base, "cliffhanger"))
        self.assertEqual(self.why(base + "\n（交代結果）打中了。", "cliffhanger"), "")
        self.assertIn("太早", self.why("（交代結果）打中了。\n" + base, "cliffhanger"))

    def test_speaker_names_not_counted(self):
        self.assertEqual(sc.spoken_units("〔老闆〕加錢！")["units"], 2)
        self.assertEqual(sc.first_spoken_index("（畫面 1 秒）〔老闆〕加錢"), 12)


class Lint(unittest.TestCase):
    def kinds(self, text):
        return [h["kind"] for h in sc.lint(text)]

    def test_greeting_opening(self):
        self.assertIn("開頭", self.kinds("大家好我是小芽\n今天教你烤吐司\n記得追蹤"))

    def test_clean_script_has_no_opening_or_written_hint(self):
        k = self.kinds("你的吐司為什麼老是塌？\n問題在發酵，不在烤箱。\n想看完整做法，留言吐司。")
        self.assertNotIn("開頭", k)
        self.assertNotIn("書面語", k)
        self.assertNotIn("行動", k)

    def test_written_and_mainland_words(self):
        k = self.kinds("此外這個視頻的質量很好\n留言告訴我")
        self.assertEqual(k.count("書面語"), 3)

    def test_long_clause(self):
        self.assertIn("拗口", self.kinds("這是一句完全沒有任何停頓而且一直講一直講都不換氣的超級長句子\n留言告訴我"))

    def test_multiple_actions(self):
        hints = sc.lint("重點就是這樣\n記得按讚追蹤，再留言告訴我")
        self.assertTrue(any(h["kind"] == "行動" and "不只一個" in h["why"] for h in hints))

    def test_visit_counts_as_action(self):
        self.assertNotIn("行動", self.kinds("挑魚，看三個地方就好。\n想買魚，來找我的攤子。"))

    def test_missing_action(self):
        hints = sc.lint("重點就是這樣\n今天先到這裡")
        self.assertTrue(any(h["kind"] == "行動" and "沒有看到" in h["why"] for h in hints))

    def test_hype_and_numbers_and_placeholder(self):
        k = self.kinds("保證 7 天見效\n價格【請填】\n留言告訴我")
        self.assertIn("誇大或法規", k)
        self.assertIn("數字", k)
        self.assertIn("待填", k)


class Cli(unittest.TestCase):
    def run_cli(self, argv, stdin=""):
        old = sys.stdin
        sys.stdin = io.StringIO(stdin)
        buf = io.StringIO()
        try:
            with redirect_stdout(buf):
                code = sc.main(argv)
        finally:
            sys.stdin = old
        return code, buf.getvalue()

    def test_count_json_by_line(self):
        code, out = self.run_cli(["count", "-", "--target", "10", "--by-line", "--json"],
                                 "你的吐司為什麼老是塌\n\n問題在發酵不在烤箱\n留言吐司我傳做法給你")
        data = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(data["units"], 29)
        self.assertEqual(len(data["lines"]), 3)
        self.assertEqual(data["lines"][0]["start"], 0)
        self.assertAlmostEqual(data["lines"][-1]["end"], data["estimated_seconds"], delta=0.2)
        self.assertEqual(data["verdict"], "太短")

    def test_pause_is_added_to_time_and_removed_from_calibration(self):
        _, out = self.run_cli(["count", "-", "--target", "12", "--by-line", "--json"], "字" * 40 + "（動作 2 秒）")
        data = json.loads(out)
        self.assertEqual((data["estimated_seconds"], data["verdict"], data["adjust_units"]), (12.0, "合格", 0))
        self.assertEqual(data["lines"][0]["end"], 12.0)
        _, out = self.run_cli(["calibrate", "-", "--seconds", "12", "--json"], "字" * 40 + "（動作 2 秒）")
        self.assertEqual(json.loads(out)["cpm"], 240)

    def test_calibrate_rejects_bad_seconds(self):
        with open(os.devnull, "w") as null:
            old, sys.stderr = sys.stderr, null
            try:
                code, _ = self.run_cli(["calibrate", "-", "--seconds", "0"], "字")
            finally:
                sys.stderr = old
        self.assertEqual(code, 2)

    def test_count_text_output_mentions_estimate(self):
        _, out = self.run_cli(["count", "-"], "留言告訴我")
        self.assertIn("估算", out)

    def test_plan_cli(self):
        code, out = self.run_cli(["plan", "--seconds", "60", "--structure", "steps", "--json"])
        data = json.loads(out)
        self.assertEqual(data["rows"][-1]["end"], 60)

    def test_plan_cli_openings(self):
        code, out = self.run_cli(["plan", "--seconds", "45", "--opening", "skit", "--json"])
        self.assertEqual((code, json.loads(out)["structure"]), (0, "情境劇"))
        with open(os.devnull, "w") as null:
            old, sys.stderr = sys.stderr, null
            try:
                code, _ = self.run_cli(["plan", "--structure", "steps", "--opening", "skit"])
            finally:
                sys.stderr = old
        self.assertEqual(code, 2)

    def test_count_cli_with_opening(self):
        _, out = self.run_cli(["count", "-", "--opening", "cliffhanger", "--by-line", "--json"],
                              "（畫面 2 秒）\n球快要打到了。\n（接回主題）廣告也是。\n（交代結果）打中了。留言跟我說。")
        data = json.loads(out)
        self.assertEqual((data["lines"][0]["units"], data["lines"][0]["end"]), (0, 2.0))
        self.assertNotIn("開頭畫面", [h["kind"] for h in data["hints"]])

    def test_calibrate(self):
        code, out = self.run_cli(["calibrate", "-", "--seconds", "30", "--json"], "字" * 100)
        self.assertEqual(json.loads(out)["cpm"], 200)


if __name__ == "__main__":
    unittest.main(verbosity=1)
