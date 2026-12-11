#!/usr/bin/env python3
"""video_plan.py 的測試。執行：python3 test_video_plan.py"""
import copy
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import video_plan as vp

EX = os.path.join(HERE, "..", "references", "examples")


def example(name="contrast"):
    with open(os.path.join(EX, f"video-{name}.json"), encoding="utf-8") as f:
        return json.load(f)


def ready():
    """人物、場景都確認、報價也同意的版本。"""
    p = example()
    p["preview"] = False
    for e in p["elements"].values():
        e["confirmed"] = True
    p["quote"] = {"model": "x", "clips": len(p["clips"]), "credits_total": 1, "checked_at": "2026-01-01", "approved": True}
    return p


class ScriptGate(unittest.TestCase):
    good = {"status": "confirmed", "point": "a", "last_line": "b", "action": "c"}

    def test_blocked_until_user_confirms(self):
        self.assertTrue(vp.gate_script({}))
        self.assertTrue(vp.gate_script({"conclusion": {**self.good, "status": "open"}}))
        self.assertEqual(vp.gate_script({"conclusion": self.good}), [])

    def test_provisional_only_when_user_said_you_decide(self):
        c = {**self.good, "status": "provisional"}
        self.assertTrue(vp.gate_script({"conclusion": c}))
        self.assertEqual(vp.gate_script({"conclusion": {**c, "user_said_you_decide": True}}), [])

    def test_every_part_is_needed(self):
        for key in ("point", "last_line", "action"):
            self.assertTrue(vp.gate_script({"conclusion": {**self.good, key: " "}}), key)


class PromptGate(unittest.TestCase):
    def test_everything_must_be_confirmed_unless_preview(self):
        p = example()
        self.assertEqual(vp.gate_prompts(p), [])
        p["preview"] = False
        self.assertEqual(len(vp.gate_prompts(p)), len(p["elements"]))

    def test_real_person_needs_consent_even_in_preview(self):
        p = example()
        p["elements"]["BOSS"]["real_person"] = True
        self.assertTrue(any("同意" in x for x in vp.gate_prompts(p)))
        p["elements"]["BOSS"]["consent"] = True
        self.assertEqual(vp.gate_prompts(p), [])

    def test_real_product_needs_photo(self):
        p = example()
        p["elements"]["PHONE"]["real_product"] = True
        self.assertTrue(any("照片" in x for x in vp.gate_prompts(p)))

    def test_needs_a_scene(self):
        p = example()
        p["elements"] = {k: e for k, e in p["elements"].items() if e["type"] != "scene"}
        self.assertIn("還沒有場景", vp.gate_prompts(p))


class GenerateGate(unittest.TestCase):
    def test_ready(self):
        self.assertEqual(vp.gate_generate(ready()), [])

    def test_preview_unapproved_or_stale_quote_is_blocked(self):
        for change in ({"preview": True}, {"quote": {}}, {"quote": {**ready()["quote"], "approved": False}},
                       {"quote": {**ready()["quote"], "clips": 1}}):
            self.assertTrue(vp.gate_generate({**ready(), **change}), change)


class Clips(unittest.TestCase):
    def problems(self, i=0, plan=None, **change):
        p = copy.deepcopy(plan or example())
        p["clips"][i].update(change)
        return " ".join(vp.check(p))

    def test_examples_pass(self):
        for name in ("contrast", "argument"):
            self.assertEqual(vp.check(example(name)), [], name)

    def test_more_than_five_seconds_is_blocked(self):
        for sec in (5.5, 6, 10):
            self.assertIn("太長", self.problems(seconds=sec))
        self.assertEqual(self.problems(seconds=5), "")

    def test_too_short_or_not_supported_by_model(self):
        self.assertIn("太短", self.problems(seconds=2, use_seconds=2))
        self.assertIn("最短要 4 秒", self.problems(seconds=3, use_seconds=3))
        self.assertIn("整數秒", self.problems(seconds=4.5))
        self.assertIn("沒有寫秒數", self.problems(seconds=None))
        self.assertIn("比生成的還長", self.problems(use_seconds=5))

    def test_required_fields(self):
        for key, name in vp.REQUIRED.items():
            self.assertIn(name, self.problems(**{key: ""}), key)

    def test_one_camera_move(self):
        self.assertIn("一種主要運鏡", self.problems(framing="Wide shot, then the camera pans left."))
        self.assertIn("運鏡要用", self.problems(move="whoosh"))

    def test_lens_must_be_a_spec(self):
        self.assertIn("鏡頭規格", self.problems(lens="cinematic beautiful lens"))

    def test_expression_rules(self):
        self.assertIn("至少寫兩個", self.problems(expression="He looks natural."))
        for bad in ("a big smile", "He grins", "mouth wide open", "She is shocked"):
            self.assertIn("表情太大", self.problems(expression=f"His eyes blink, lips closed, {bad}."), bad)
        self.assertIn("嘴巴張開的幅度", self.problems(2, expression="His eyes stay on the phone, brows still."))

    def test_dialogue_must_fit(self):
        self.assertIn("講不完", self.problems(2, sound="He says: {" + "字" * 17 + "}"))

    def test_must_be_readable_alone(self):
        for bad in ("Continue from the previous clip.", "Same as clip 1.", "跟前面一樣"):
            self.assertIn("單獨拿出來看不懂", self.problems(start=bad), bad)
        self.assertIn("uses 沒有列", self.problems(start="<STORM> appears."))

    def test_undefined_references(self):
        self.assertIn("沒有定義的代號", self.problems(uses=["BOSS", "NOBODY", "BEACH"]))
        self.assertIn("沒有定義的圖", self.problems(start_image="F99"))
        self.assertIn("剛好一個場景", self.problems(uses=["BOSS", "PHONE", "CHAIR"]))

    def test_argument_has_no_violence(self):
        self.assertIn("肢體暴力", self.problems(plan=example("argument"), action="He slaps the counter."))

    def test_chart_needs_real_public_data(self):
        p = example()
        p["charts"] = [{"title": "t"}]
        self.assertEqual(len(vp.check(p)), 3)
        p["charts"] = [{"title": "t", "data": [1], "source": "s", "public_ok": True}]
        self.assertEqual(vp.check(p), [])


class Consistency(unittest.TestCase):
    def test_every_prompt_carries_identical_descriptions(self):
        for name in ("contrast", "argument"):
            p = example(name)
            for c in p["clips"]:
                text = vp.compose(p, c)
                for u in c["uses"]:
                    self.assertEqual(text.count(p["elements"][u]["desc"]), 1, (name, c["id"], u))

    def test_every_prompt_stands_alone(self):
        for name in ("contrast", "argument"):
            p = example(name)
            for c in p["clips"]:
                text = vp.compose(p, c)
                self.assertIsNone(vp.DANGLING.search(text), c["id"])
                for word in ("9:16", "First frame:", "Action:", "Performance", "Camera:", "Light:", "Sound:", "Last frame:", "Keep:"):
                    self.assertIn(word, text, c["id"])
                for code in set(vp.re.findall(r"<([A-Z]+)>", text)):
                    self.assertIn(p["elements"][code]["desc"], text, (c["id"], code))

    def test_edited_prompt_with_changed_description_is_caught(self):
        p = example()
        p["clips"][0]["prompt"] = vp.compose(p, p["clips"][0])
        self.assertEqual(vp.check(p), [])
        p["clips"][0]["prompt"] = p["clips"][0]["prompt"].replace("early forties", "late twenties")
        self.assertTrue(any("一字不差" in x for x in vp.check(p)))

    def test_image_numbers_match_upload_order(self):
        p = example()
        for c in p["clips"]:
            self.assertEqual(len(set(vp.re.findall(r"@Image \d+", vp.compose(p, c)))), len(vp.upload_order(p, c)), c["id"])

    def test_several_photos_of_one_person(self):
        p = example()
        p["elements"]["BOSS"]["photos"] = ["正面", "側面", "背面"]
        text, order = vp.compose(p, p["clips"][0]), vp.upload_order(p, p["clips"][0])
        self.assertIn("<BOSS> is shown in @Image 2, @Image 3 and @Image 4, all the same one", text)
        self.assertIn("<BEACH> is @Image 5", text)
        self.assertEqual(order[1:4], ["小店老闆：正面", "小店老闆：側面", "小店老闆：背面"])

    def test_image_prompts_are_filled(self):
        for name in ("contrast", "argument"):
            text = vp.render_images(example(name))
            self.assertNotIn("[[", text)
            for view in ("front view", "side view", "back view"):
                self.assertIn(view, text)


def voiced():
    """兩段：第一段旁白，第二段對嘴。"""
    p = example()
    p["clips"] = [json.loads(json.dumps(c)) for c in p["clips"][:2]]
    a, b = p["clips"]
    for c in (a, b):
        c["sound"], c["seconds"], c["use_seconds"] = "Quiet room tone.", 5, 4
        c["uses"] = [u for u in p["clips"][0]["uses"]]
        for k in ("start", "action", "end", "keep", "framing", "light"):
            c[k] = a[k]
        c["expression"] = "His eyes stay on the phone. His lips stay closed, his lips part only slightly."
    a["say"], b["say"] = "為什麼用了 AI，", "你反而更忙？"
    b["lips"], b["audio_ref"] = True, True
    b["sound"] = "Dialogue language: Mandarin Chinese. He says quietly: {你反而更忙？}"
    p["narration"] = "為什麼用了 AI，你反而更忙？"
    return p


class Voice(unittest.TestCase):
    def test_good(self):
        self.assertEqual(vp.check(voiced()), [])

    def test_narration_must_match_word_for_word(self):
        for text in ("為什麼用了 AI，你更忙？", "為什麼用了 AI，你反而更忙？真的。", ""):
            p = voiced()
            p["narration"] = text or "別的"
            self.assertTrue(any("口白" in x for x in vp.check(p)), text)

    def test_punctuation_counts_but_spaces_do_not(self):
        p = voiced()
        p["narration"] = "為什麼用了AI， 你反而更忙？"
        self.assertEqual(vp.check(p), [])
        p["narration"] = "為什麼用了AI。你反而更忙？"
        self.assertNotEqual(vp.check(p), [])

    def test_too_many_words_for_the_used_seconds(self):
        p = voiced()
        p["clips"][0]["use_seconds"] = 1.5
        self.assertTrue(any("講不完" in x for x in vp.check(p)))

    def test_acronym_is_read_letter_by_letter(self):
        self.assertEqual(vp.spoken_chars("用了 AI，"), 4)

    def test_lips_need_the_same_line_in_the_prompt(self):
        p = voiced()
        p["clips"][1]["sound"] = "He says: {你更忙？}"
        self.assertTrue(any("對嘴" in x for x in vp.check(p)))

    def test_voice_over_clip_has_no_dialogue(self):
        p = voiced()
        p["clips"][0]["sound"] = "He says: {為什麼用了 AI，}"
        self.assertTrue(any("旁白" in x for x in vp.check(p)))

    def test_audio_reference_is_named_and_listed(self):
        p = voiced()
        self.assertNotIn("@Audio", vp.compose(p, p["clips"][0]))
        self.assertIn("@Audio 1 defines <BOSS>'s voice", vp.compose(p, p["clips"][1]))
        self.assertIn("聲音參考", vp.render(p))

    def test_audio_reference_needs_one_speaker(self):
        p = voiced()
        p["clips"][1]["speaker"] = "NOBODY"
        self.assertTrue(any("誰在講" in x for x in vp.check(p)))


class Notes(unittest.TestCase):
    def test_repeated_shot_and_move(self):
        p = voiced()
        for c in p["clips"]:
            c["shot"], c["move"], c["move_note"] = "medium, front", "push-in", "a little"
        text = " ".join(vp.notes(p))
        self.assertIn("構圖", text)
        self.assertIn("運鏡", text)
        p["clips"][1]["shot"], p["clips"][1]["move"] = "wide, side", "locked"
        self.assertFalse([x for x in vp.notes(p) if "構圖" in x or "運鏡" in x])

    def test_voice_over_face_should_keep_the_mouth_closed(self):
        p = voiced()
        p["clips"][0]["expression"] = "His eyes stay on the phone. His shoulders drop."
        self.assertTrue(any("嘴巴" in x for x in vp.notes(p)))

    def test_missing_narration_is_not_silent(self):
        self.assertFalse([x for x in vp.notes(voiced()) if "narration" in x])
        self.assertTrue(any("narration" in x for x in vp.notes({**voiced(), "narration": ""})))

    def test_alternative_is_marked(self):
        p = voiced()
        p["clips"][0]["alt_for"] = "老闆的螢幕錄影"
        self.assertIn("有「老闆的螢幕錄影」就不用生這段", vp.render(p))

    def test_scene_picture_does_not_decide_the_light(self):
        p = example()
        self.assertIn("The camera angle and light follow the text below", vp.compose(p, p["clips"][0]))


class Cli(unittest.TestCase):
    def run_cli(self, argv, data):
        old, sys.stdin = sys.stdin, io.StringIO(data if isinstance(data, str) else json.dumps(data))
        out, err = io.StringIO(), io.StringIO()
        try:
            with redirect_stdout(out), redirect_stderr(err):
                code = vp.main(argv)
        finally:
            sys.stdin = old
        return code, out.getvalue(), err.getvalue()

    def test_exit_codes(self):
        self.assertEqual(self.run_cli(["gate", "script", "-"], {})[0], 1)
        self.assertEqual(self.run_cli(["gate", "script", "-"], {"conclusion": ScriptGate.good})[0], 0)
        self.assertEqual(self.run_cli(["check", "-"], "not json")[0], 2)
        self.assertEqual(self.run_cli(["check", "-"], "[]")[0], 2)

    def test_render_refuses_a_bad_plan(self):
        p = example()
        p["clips"][0]["seconds"] = 8
        code, out, err = self.run_cli(["render", "-"], p)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("太長", err)

    def test_first_clip_before_the_rest(self):
        self.assertIn("先只生第一段", self.run_cli(["gate", "generate", "-"], ready())[1])
        self.assertNotIn("先只生第一段", self.run_cli(["gate", "generate", "-"], {**ready(), "first_clip_ok": True})[1])


if __name__ == "__main__":
    unittest.main(verbosity=1)
