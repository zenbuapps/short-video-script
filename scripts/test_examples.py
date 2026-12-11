#!/usr/bin/env python3
"""檢查 references/ 的範例和時間表跟工具一致。執行：python3 test_examples.py"""
import os
import re
import sys
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REF = os.path.join(HERE, "..", "references")
sys.path.insert(0, HERE)
import script_check as sc


def read(*parts):
    with open(os.path.join(REF, *parts), encoding="utf-8") as f:
        return f.read()


def rows_of(md):
    body = md.split("## 分鏡表")[1].split("## 發布用")[0]
    return [[c.strip() for c in ln.strip("|").split("|")]
            for ln in body.strip().splitlines() if re.match(r"\| \d", ln)]


class Examples(unittest.TestCase):
    def each(self):
        for key in [*sc.STRUCTURES, "argument"]:
            md = read("examples", key + ".md")
            target = int(re.search(r"目標 (\d+) 秒", md).group(1))
            script = re.search(r"## 純口白稿\s+```\n(.*?)\n```", md, re.S).group(1)
            yield key, md, target, rows_of(md), script

    def marked(self, md):
        """帶標記的稿，和這份範例的開頭路線。"""
        text = re.search(r"## 給工具檢查的稿[^\n]*\s+```\n(.*?)\n```", md, re.S).group(1)
        return text, re.search(r"開頭路線：[^（]*（`(\w+)`）", md).group(1)

    def test_labelled_as_demo(self):
        for key, md, *_ in self.each():
            self.assertIn("虛構", md, key)

    def test_length_within_tolerance(self):
        for key, md, target, rows, _ in self.each():
            text, _ = self.marked(md)
            est = sc.seconds_for(sc.spoken_units(text)["units"], sc.CPM_DEFAULT) + sc.pause_seconds(text)
            self.assertAlmostEqual(est, float(rows[-1][0].split("–")[1]), delta=0.5, msg=key)
            self.assertEqual(sc.verdict(est, target), "合格", (key, est, target))

    def test_table_matches_script_word_for_word(self):
        for key, _, _, rows, script in self.each():
            self.assertEqual([r[1] for r in rows if r[1] != "（不講話）"], script.split("\n\n"), key)

    def test_times_are_continuous(self):
        for key, _, _, rows, _ in self.each():
            spans = [tuple(map(float, r[0].split("–"))) for r in rows]
            self.assertEqual(spans[0][0], 0)
            for a, b in zip(spans, spans[1:]):
                self.assertEqual(a[1], b[0], key)

    def test_every_row_complete(self):
        for key, _, _, rows, _ in self.each():
            for r in rows:
                self.assertEqual(len(r), 5, key)
                self.assertTrue(all(r), (key, r))

    def test_no_serious_hints(self):
        for key, md, target, _, _ in self.each():
            text, opening = self.marked(md)
            bad = [h for h in sc.lint(text, opening, target=target) if h["kind"] in ("開頭畫面", "開頭", "拗口", "書面語", "誇大或法規", "行動")]
            self.assertEqual(bad, [], key)

    def test_marked_text_has_same_words_as_script(self):
        for key, md, _, _, script in self.each():
            text, _ = self.marked(md)
            self.assertEqual(sc.STAGE_RE.sub("", text).split(), script.split(), key)

    def test_all_six_routes_have_an_example(self):
        self.assertEqual({self.marked(md)[1] for _, md, *_ in self.each()}, set(sc.OPENINGS))

    def test_opening_block_complete(self):
        for key, md, *_ in self.each():
            block = md.split("## 開頭")[1].split("## 純口白稿")[0]
            for label in ("第一個畫面", "前 3 秒", "用手機拍"):
                self.assertIn(label, block, key)
            if self.marked(md)[1] == "cliffhanger":
                self.assertIn("後來怎麼了", block, key)

    def test_all_five_lengths_have_an_example(self):
        self.assertEqual({t for _, _, t, _, _ in self.each()}, {15, 30, 45, 60, 90})


class TimingTables(unittest.TestCase):
    def test_structures_md_matches_tool(self):
        md = read("structures.md")
        for key in sc.STRUCTURES:
            section = md.split(f"（`{key}`）")[1].split("\n## ")[0]
            for i, seconds in enumerate((15, 30, 45, 60, 90), 1):
                for r in sc.plan(seconds, key):
                    line = next(ln for ln in section.splitlines() if ln.startswith(f"| {r['segment']} |"))
                    self.assertEqual(line.strip("|").split("|")[i].strip(), f"{r['start']}–{r['end']}", (key, seconds))

    def test_visual_openings_in_timing_md_match_tool(self):
        section = read("timing.md")
        for opening in sc.OPENINGS:
            line = next(ln for ln in section.splitlines() if ln.startswith(f"| {sc.OPENINGS[opening]['name']} |"))
            structure = "skit" if opening == "skit" else None
            for cell, seconds in zip(line.strip("|").split("|")[1:], (15, 30, 45)):
                spans = re.findall(r"\d+–\d+", cell)
                rows = sc.plan(seconds, structure, opening=opening)[:len(spans)]
                self.assertEqual(spans, [f"{r['start']}–{r['end']}" for r in rows], (opening, seconds))

    def test_timing_md_matches_tool(self):
        section = read("timing.md")
        names = {"錯在哪裡": "第一個重點（錯在哪裡）", "正確做法": "解法或最強的重點",
                 "第二次轉折：最容易漏的地方": "第二次轉折"}
        for i, seconds in enumerate((15, 30, 45, 60, 90), 1):
            for r in sc.plan(seconds):
                label = names.get(r["segment"], r["segment"])
                line = next(ln for ln in section.splitlines() if ln.startswith(f"| {label} |"))
                self.assertEqual(line.strip("|").split("|")[i].strip(), f"{r['start']}–{r['end']}", (label, seconds))


if __name__ == "__main__":
    unittest.main(verbosity=1)
