#!/usr/bin/env python3
"""短影片口播稿小工具：算字數、估秒數、排時間、抓可疑句子。

只用 Python 標準函式庫，離線可用。

    python3 script_check.py count 口白.txt --target 45
    python3 script_check.py plan --seconds 60 --structure steps --opening cliffhanger
    python3 script_check.py calibrate 口白.txt --seconds 52

所有秒數都是估算。每個人講話速度不同，請使用者照稿唸一次，
用 calibrate 算出自己的語速，之後用 --cpm 帶入。
"""
from __future__ import annotations

import argparse
import json
import re
import sys

# 語速：每分鐘幾個「口語字」。220–270 是用一般播報語速推估的範圍，不是定律。
CPM_SLOW, CPM_DEFAULT, CPM_FAST = 220, 240, 270
TOLERANCE = 0.10  # 預估秒數在目標 ±10% 內算合格

# ---------------------------------------------------------------- 數字怎麼唸

DIGITS = "零一二三四五六七八九"
SMALL_UNITS = ["", "十", "百", "千"]
BIG_UNITS = ["", "萬", "億", "兆"]


def _read_group(n: int) -> str:
    """0–9999 的唸法（不含萬、億）。"""
    out, zero_pending = "", False
    for pos in (3, 2, 1, 0):
        d = (n // 10 ** pos) % 10
        if d == 0:
            zero_pending = bool(out)
            continue
        if zero_pending:
            out += "零"
            zero_pending = False
        out += DIGITS[d] + SMALL_UNITS[pos]
    return out


def read_integer(n: int) -> str:
    """整數的中文唸法：1200 → 一千二百、15 → 十五、10050 → 一萬零五十。"""
    if n == 0:
        return "零"
    groups = []
    while n:
        groups.append(n % 10000)
        n //= 10000
    out = ""
    for i in range(len(groups) - 1, -1, -1):
        g = groups[i]
        if g == 0:
            if out and not out.endswith("零") and any(groups[:i]):
                out += "零"
            continue
        if out and g < 1000 and not out.endswith("零"):
            out += "零"
        out += _read_group(g) + BIG_UNITS[i]
    if out.startswith("一十"):
        out = out[1:]
    return out


def read_digits(s: str) -> str:
    """一個一個唸：電話、年份、編號。"""
    return "".join(DIGITS[int(c)] for c in s if c.isdigit())


def read_number(token: str, next_char: str = "") -> str:
    """把一個數字字串換成唸出來的中文。

    規則（估算用，求合理不求完美）：
    - 有千分位逗號先拿掉；小數點唸「點」，小數一位一位唸
    - 0 開頭、或 7 位數以上：一位一位唸（電話、編號）
    - 四位數後面接「年」：一位一位唸（2026 年）
    - 其他照數值唸
    """
    grouped = "," in token  # 有千分位的是金額或數量，不是電話
    token = token.replace(",", "")
    if "." in token:
        whole, frac = token.split(".", 1)
        return read_number(whole or "0") + "點" + read_digits(frac)
    if not token.isdigit():
        return ""
    if (len(token) > 1 and token[0] == "0") or (len(token) >= 7 and not grouped):
        return read_digits(token)
    if len(token) == 4 and next_char == "年":
        return read_digits(token)
    return read_integer(int(token))


# ---------------------------------------------------------------- 英文怎麼算

# 一個字母一個字母唸的縮寫，W 唸起來特別長
LETTER_UNITS = {"W": 3}
# 全大寫但其實當一個詞唸的常見字
SPOKEN_AS_WORD = {"LINE": 1, "APP": 3, "OK": 2, "NG": 2, "PO": 1}


def english_units(word: str) -> int:
    """英文單字換成「口語字」：縮寫照字母數，其他照音節數。"""
    letters = re.sub(r"[^A-Za-z]", "", word)
    if not letters:
        return 0
    if letters.upper() in SPOKEN_AS_WORD and (letters.isupper() or letters.lower() == "app"):
        return SPOKEN_AS_WORD[letters.upper()]
    if letters.isupper() and len(letters) <= 5:
        return sum(LETTER_UNITS.get(c, 1) for c in letters)
    w = letters.lower()
    groups = re.findall(r"[aeiouy]+", w)
    n = len(groups)
    if w.endswith("e") and not w.endswith(("le", "ee")) and n > 1:
        n -= 1
    return max(n, 1)


# ---------------------------------------------------------------- 斷詞與計數

CJK = r"㐀-䶿一-鿿豈-﫿"
BOPOMOFO = r"ㄅ-ㄯ"
TOKEN_RE = re.compile(
    rf"(?P<time>\d{{1,2}}[:：]\d{{2}})"
    rf"|(?P<num>\d[\d,]*(?:\.\d+)?)(?P<pct>\s*[%％])?"
    rf"|(?P<en>[A-Za-z][A-Za-z'’\-]*)"
    rf"|(?P<cjk>[{CJK}{BOPOMOFO}])"
)
# 【請填：…】這種待填欄位不算進口白，但要提醒
PLACEHOLDER_RE = re.compile(r"【[^】]*】")
# 括號裡的舞台指示不唸：（停一拍）(看鏡頭)
STAGE_RE = re.compile(r"[（(][^）)]*[）)]")
# 括號裡寫了秒數的，要把時間加進去：（動作 2 秒）（停 1 秒）
PAUSE_RE = re.compile(r"[（(][^）)\d]*(\d+(?:\.\d+)?)\s*秒[）)]")


# 情境劇的角色名寫成〔老闆〕，不唸、不算字數
SPEAKER_RE = re.compile(r"〔[^〕]*〕")
# 只給工具看的標記：從哪裡接回主題、在哪裡交代開頭畫面的結果
BRIDGE_RE = re.compile(r"[（(][^）)]*接回主題[^）)]*[）)]")
REVEAL_RE = re.compile(r"[（(][^）)]*交代結果[^）)]*[）)]")


def pause_seconds(text: str) -> float:
    """不講話的時間：示範動作或停頓，寫成（動作 2 秒）。"""
    return sum(float(x) for x in PAUSE_RE.findall(text))


def spoken_units(text: str, keep_stage: bool = False) -> dict:
    """回傳口語字數和組成。口語字＝唸出來大約佔一個中文字時間的單位。"""
    if not keep_stage:
        text = STAGE_RE.sub("", text)
    text = SPEAKER_RE.sub("", text)
    placeholders = PLACEHOLDER_RE.findall(text)
    text = PLACEHOLDER_RE.sub("", text)
    cjk = en_words = en_units = numbers = num_units = 0
    number_list = []
    for m in TOKEN_RE.finditer(text):
        if m.group("cjk"):
            cjk += 1
        elif m.group("en"):
            en_words += 1
            en_units += english_units(m.group("en"))
        elif m.group("time"):
            h, mm = re.split("[:：]", m.group("time"))
            reading = read_integer(int(h)) + "點" + ("" if mm == "00" else read_integer(int(mm)) + "分")
            numbers += 1
            num_units += len(reading)
            number_list.append(m.group("time"))
        elif m.group("num"):
            nxt = text[m.end():m.end() + 1]
            reading = read_number(m.group("num"), nxt)
            if m.group("pct"):
                reading = "百分之" + reading
            numbers += 1
            num_units += len(reading)
            number_list.append(m.group(0).strip())
    return {
        "units": cjk + en_units + num_units,
        "cjk": cjk,
        "english_words": en_words,
        "english_units": en_units,
        "numbers": numbers,
        "number_units": num_units,
        "number_list": number_list,
        "placeholders": placeholders,
    }


def seconds_for(units: int, cpm: float) -> float:
    return units * 60.0 / cpm


def time_at(text: str, index: int, cpm: float) -> float:
    """講到第 index 個字元時，影片大約在第幾秒。"""
    before = text[:index]
    return seconds_for(spoken_units(before)["units"], cpm) + pause_seconds(before)


def first_spoken_index(text: str) -> int:
    """第一個要唸的字在哪裡；沒有就回傳 -1。"""
    masked = text
    for rx in (STAGE_RE, SPEAKER_RE, PLACEHOLDER_RE):
        masked = rx.sub(lambda m: " " * len(m.group(0)), masked)
    m = TOKEN_RE.search(masked)
    return m.start() if m else -1


def units_for(seconds: float, cpm: float) -> int:
    return round(seconds * cpm / 60.0)


# ---------------------------------------------------------------- 可疑句子

WRITTEN_WORDS = [
    "此外", "然而", "因此", "綜上所述", "總而言之", "總的來說", "值得一提", "值得注意",
    "不僅如此", "與此同時", "眾所周知", "毋庸置疑", "進行", "透過", "藉由", "以及", "並且",
    "從而", "進而", "亦", "即可", "尚未", "倘若", "若是", "鑒於", "有鑑於", "乃是", "之所以",
    "賦能", "痛點", "抓手", "閉環", "顆粒度", "視頻", "質量", "信息", "屏幕", "軟件", "網絡",
    "用戶", "博主", "點贊", "關注我", "短視頻", "乾貨", "種草", "小伙伴", "親們",
]
OPENING_FLUFF = ["大家好", "哈囉大家", "嗨大家", "哈囉我是", "嗨我是", "今天要來", "今天想跟大家", "歡迎回到", "歡迎來到"]
HYPE_WORDS = [
    "保證", "一定會", "絕對", "百分之百", "100%", "根治", "治好", "治癒", "療效", "永不", "零風險",
    "穩賺", "必賺", "躺著賺", "第一名", "全台第一", "業界第一", "最強", "最有效", "唯一", "立刻見效",
    "馬上見效", "瘦", "減重", "減肥", "排毒", "抗癌", "防癌", "降血壓", "降血糖", "報酬率", "獲利",
    "翻倍", "財富自由", "限量", "最後機會", "最後一天", "只剩", "倒數", "錯過不再",
]
ACTIONS = {
    "留言": ["留言", "底下打", "下面打"],
    "追蹤": ["追蹤", "訂閱"],
    "分享": ["分享", "傳給", "轉給", "標記", "tag"],
    "收藏": ["收藏", "存起來", "存下來", "珍藏"],
    "按讚": ["按讚", "按個讚", "按愛心"],
    "點連結": ["連結", "主頁", "個人檔案", "官網"],
    "私訊": ["私訊", "私我", "敲我"],
    "預約或購買": ["預約", "報名", "下單", "購買", "來店", "加 LINE", "加LINE", "加入 LINE"],
}
SENT_SPLIT = re.compile(r"[。！？!?\n]+")
CLAUSE_SPLIT = re.compile(r"[，、；：,;:]")
LONG_CLAUSE = 22  # 一口氣超過這麼多字，多數人會換不過氣


def lint_opening(text: str, opening: str, cpm: float = CPM_DEFAULT, target: float = 0) -> list[dict]:
    """檢查開頭的時間：安靜多久、第幾秒接回主題、懸著的畫面有沒有交代。"""
    hints = []

    def add(why, where=""):
        hints.append({"kind": "開頭畫面", "text": where or OPENINGS[opening]["name"], "why": why})

    start = first_spoken_index(text)
    if start >= 0:
        silent, limit = time_at(text, start, cpm), OPENINGS[opening]["max_silent"]
        if silent > limit:
            add(f"前 {silent:.1f} 秒沒有人講話，這種開頭最多留 {limit} 秒")
    limit = OPENINGS[opening]["max_bridge"]
    if limit:
        if target:
            limit = min(limit, target * 0.35)
        m = BRIDGE_RE.search(text)
        if not m:
            add("沒有標（接回主題）。在開始講主題的那一句前面加上，工具才能算第幾秒接回來")
        elif time_at(text, m.start(), cpm) > limit:
            add(f"第 {time_at(text, m.start(), cpm):.1f} 秒才接回主題，最晚抓第 {limit:.1f} 秒")
    if opening == "cliffhanger":
        b, r = BRIDGE_RE.search(text), REVEAL_RE.search(text)
        if not r:
            add("畫面停在快要發生，但沒有標（交代結果）。後面一定要讓人看到結果")
        elif b and r.start() < b.start():
            add("還沒接回主題就交代結果了，懸念太早結束")
    return hints


def lint(text: str, opening: str = "why", cpm: float = CPM_DEFAULT, target: float = 0) -> list[dict]:
    """抓可疑的地方。只是提示，要不要改由寫稿的人判斷。"""
    hints = lint_opening(text, opening, cpm, target)
    body = PLACEHOLDER_RE.sub("", SPEAKER_RE.sub("", STAGE_RE.sub("", text)))
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    if lines:
        first = lines[0]
        for w in OPENING_FLUFF:
            if w in first:
                hints.append({"kind": "開頭", "text": first, "why": f"第一句有「{w}」，開頭應該直接講重點"})
                break
        u = spoken_units(first)["units"]
        if u > units_for(3.5, CPM_DEFAULT):
            hints.append({"kind": "開頭", "text": first, "why": f"第一句 {u} 字，超過約 3 秒能講完的量"})
    for sent in SENT_SPLIT.split(body):
        for clause in CLAUSE_SPLIT.split(sent):
            clause = clause.strip()
            u = spoken_units(clause)["units"]
            if u > LONG_CLAUSE:
                hints.append({"kind": "拗口", "text": clause, "why": f"一口氣 {u} 字沒有停頓，唸起來會喘"})
    for w in WRITTEN_WORDS:
        if w in body:
            hints.append({"kind": "書面語", "text": w, "why": "講話不太會這樣說，或不是台灣用語"})
    for w in HYPE_WORDS:
        if w in body:
            hints.append({"kind": "誇大或法規", "text": w, "why": "確認有沒有根據；醫療、投資、減重類用語有法規風險"})
    nums = spoken_units(body)["number_list"]
    if nums:
        hints.append({"kind": "數字", "text": "、".join(nums), "why": "每個數字都要有來源，或是使用者自己提供的"})
    if PLACEHOLDER_RE.search(text):
        hints.append({"kind": "待填", "text": "、".join(PLACEHOLDER_RE.findall(text)),
                      "why": "拍之前要換成真實內容；待填的字沒有算進秒數"})
    tail = "".join(lines[-3:]) if lines else ""
    found = [name for name, keys in ACTIONS.items() if any(k in tail for k in keys)]
    if len(found) > 1:
        hints.append({"kind": "行動", "text": "、".join(found), "why": "結尾要求了不只一個動作，留一個就好"})
    # 「來找我」在故事裡常是敘述，只有出現在最後一行才當成行動
    visit = bool(lines) and any(k in lines[-1] for k in ("來找", "來攤"))
    if not found and not visit and lines:
        hints.append({"kind": "行動", "text": lines[-1], "why": "結尾沒有看到明確要觀眾做的事（如果是刻意不放，可以忽略）"})
    return hints


# ---------------------------------------------------------------- 時間安排

# (段落名稱, 比重, 影片至少幾秒才放這一段)。開頭的長度看 OPENINGS，不照比例放大。
STRUCTURES = {
    "mistake": ("點出錯誤再給解法", [
        ("為什麼跟你有關", 12, 25), ("錯在哪裡", 26, 0), ("轉折", 10, 25),
        ("正確做法", 30, 0), ("第二次轉折：最容易漏的地方", 16, 55), ("收尾和行動", 14, 0)]),
    "steps": ("步驟教學", [
        ("做完會得到什麼", 10, 25), ("步驟一", 20, 0), ("步驟二", 20, 0),
        ("轉折：最多人做錯的一步", 10, 25), ("步驟三", 22, 0),
        ("第二次轉折：成果和提醒", 14, 55), ("收尾和行動", 12, 0)]),
    "contrarian": ("反常識觀點", [
        ("大家原本怎麼想", 12, 25), ("為什麼不是這樣", 28, 0), ("轉折：真正的關鍵", 10, 25),
        ("你可以怎麼做", 28, 0), ("第二次轉折：回應常見的反駁", 16, 55), ("收尾和行動", 14, 0)]),
    "story": ("故事", [
        ("背景", 12, 25), ("遇到的問題", 24, 0), ("轉折點", 12, 0),
        ("後來怎麼了", 24, 25), ("學到的一件事", 16, 40), ("收尾和行動", 12, 0)]),
    "before_after": ("前後對比", [
        ("之前的樣子", 22, 0), ("轉折：只改了一件事", 12, 0), ("怎麼改", 28, 25),
        ("之後的樣子", 18, 25), ("第二次轉折：限制或提醒", 12, 55), ("收尾和行動", 14, 0)]),
    "qa": ("問答破解疑慮", [
        ("為什麼會有這個擔心", 12, 25), ("直接回答", 24, 0), ("轉折：但有一個前提", 10, 25),
        ("例子或證據", 26, 0), ("第二次轉折：第二個常見疑問", 18, 55), ("收尾和行動", 14, 0)]),
    "skit": ("情境劇", [
        ("問題出在哪", 22, 0),
        ("轉折：最容易漏的地方", 9, 40), ("正確做法", 28, 0),
        ("回到劇裡：換一種演法", 12, 25), ("收尾和行動", 12, 0)]),
}
DEFAULT_STRUCTURE = "mistake"

# 六種開頭路線，都是前面約 10 秒的 hook，包含接回主題。
# head：[(段落, 40 秒以上, 21–39 秒, 20 秒以下)]，固定長度，不跟著影片放大；0＝這個長度不放。
# max_silent：最多安靜幾秒；max_bridge：最晚第幾秒接回主題（0＝第一句就是主題）。
# 這些秒數是起點，不是定律；--opening-seconds 可以改接回主題之前的長度。
OPENINGS = {
    "why": {"name": "問一個為什麼", "head": [("開頭：問出來", 3, 3, 2), ("把情況演清楚", 4, 2, 0), ("開始回答", 3, 3, 2)],
            "max_silent": 1, "max_bridge": 0},
    "spectacle": {"name": "誇張的畫面", "head": [("開頭畫面", 3, 3, 2), ("越演越誇張", 4, 2, 0), ("接回主題", 3, 3, 2)],
                  "max_silent": 3, "max_bridge": 11},
    "cliffhanger": {"name": "快要發生的畫面",
                    "head": [("開頭畫面：快要發生", 3, 3, 2), ("把懸念拉長", 4, 2, 0), ("接回主題", 3, 3, 2)],
                    "reveal": ("交代開頭畫面的結果", 3, 3, 2), "max_silent": 3, "max_bridge": 11},
    "contrast": {"name": "強烈的對比", "head": [("開頭畫面：前一秒", 3, 2, 1), ("開頭畫面：下一秒", 4, 3, 1), ("接回主題", 3, 3, 2)],
                 "max_silent": 4, "max_bridge": 11},
    "skit": {"name": "情境劇", "head": [("出事", 3, 3, 2), ("越弄越糟", 4, 2, 0), ("主角跳出來，接回主題", 3, 3, 2)],
             "max_silent": 2, "max_bridge": 11},
    "argument": {"name": "兩人爭吵", "head": [("已經在吵", 3, 3, 2), ("吵到最僵", 4, 2, 0), ("接回主題", 3, 3, 2)],
                 "max_silent": 1, "max_bridge": 11},
}
# 約 10 秒的 hook 已經做了這件事，後面不再排這幾段
CONTEXT_SEGMENTS = {"為什麼跟你有關", "做完會得到什麼", "大家原本怎麼想", "為什麼會有這個擔心"}


def resolve(structure: str | None, opening: str | None) -> tuple[str, str]:
    """情境劇的開頭和結構是一組的，其他路線可以配任何結構。"""
    if structure == "skit" or opening == "skit":
        if structure not in (None, "skit") or opening not in (None, "skit"):
            raise ValueError("情境劇有自己的結構，--structure 和 --opening 要一起用 skit")
        return "skit", "skit"
    return structure or DEFAULT_STRUCTURE, opening or "why"


def plan(seconds: int, structure: str | None = None, cpm: float = CPM_DEFAULT,
         opening: str | None = None, opening_seconds: int = 0) -> list[dict]:
    """照比例排時間。回傳每段的起訖秒數和字數預算。"""
    if seconds < 8:
        raise ValueError("太短了，至少 8 秒")
    structure, opening = resolve(structure, opening)
    name, segs = STRUCTURES[structure]
    tier = 1 if seconds >= 40 else 2 if seconds > 20 else 3
    spec = OPENINGS[opening]
    head = [(seg[0], seg[tier]) for seg in spec["head"] if seg[tier]]
    if opening_seconds:
        pics = list(range(len(head) - 1))  # 最後一段是接回主題，長度不變
        if opening_seconds < len(pics):
            raise ValueError(f"這種開頭至少 {len(pics)} 秒")
        base, extra = divmod(opening_seconds, len(pics))
        for n, i in enumerate(pics):
            head[i] = (head[i][0], base + (1 if n < extra else 0))
    tail = []
    if "reveal" in spec:
        tail = [(spec["reveal"][0], spec["reveal"][tier])]
    active = [(label, weight) for label, weight, min_s in segs if seconds >= min_s
              and label not in CONTEXT_SEGMENTS]
    rest = seconds - sum(n for _, n in head + tail)
    if rest < 2 * len(active):
        raise ValueError("影片太短，放不下這種開頭。加長影片、縮短開頭，或改用問一個為什麼")
    total_w = sum(w for _, w in active)
    raw = [rest * w / total_w for _, w in active]
    lens = [max(1, int(x)) for x in raw]
    # 把四捨五入剩下的秒數，分給小數部分最大的段落
    order = sorted(range(len(raw)), key=lambda i: raw[i] - int(raw[i]), reverse=True)
    i = 0
    while sum(lens) < rest:
        lens[order[i % len(order)]] += 1
        i += 1
    while sum(lens) > rest:
        j = max(range(len(lens)), key=lambda k: lens[k])
        lens[j] -= 1
    body = [(label, ln) for (label, _), ln in zip(active, lens)]
    rows, t = [], 0
    for label, ln in head + body[:-1] + tail + body[-1:]:
        rows.append({"segment": label, "start": t, "end": t + ln, "units": units_for(ln, cpm)})
        t += ln
    return rows


# ---------------------------------------------------------------- 輸出

def verdict(est: float, target: float) -> str:
    if target <= 0:
        return ""
    diff = (est - target) / target
    if abs(diff) <= TOLERANCE:
        return "合格"
    return "太長" if diff > 0 else "太短"


def cmd_count(args) -> int:
    text = sys.stdin.read() if args.file == "-" else open(args.file, encoding="utf-8").read()
    info = spoken_units(text)
    cpm = args.cpm
    pause = pause_seconds(text)
    est = seconds_for(info["units"], cpm) + pause
    result = {
        **info,
        "cpm": cpm,
        "pause_seconds": pause,
        "estimated_seconds": round(est, 1),
        "range_seconds": [round(seconds_for(info["units"], CPM_FAST) + pause, 1),
                          round(seconds_for(info["units"], CPM_SLOW) + pause, 1)],
    }
    if args.target:
        result["target_seconds"] = args.target
        result["target_units"] = units_for(max(args.target - pause, 0), cpm)
        result["verdict"] = verdict(est, args.target)
        result["adjust_units"] = result["target_units"] - info["units"]
    lines = []
    if args.by_line:
        t = 0.0
        for ln in text.splitlines():
            if not ln.strip():
                continue
            u = spoken_units(ln)["units"]
            s = seconds_for(u, cpm) + pause_seconds(ln)
            lines.append({"start": round(t, 1), "end": round(t + s, 1), "units": u, "text": ln.strip()})
            t += s
        result["lines"] = lines
    hints = [] if args.no_lint else lint(text, args.opening, cpm, args.target)
    result["hints"] = hints
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    print(f"口語字數：{info['units']} 字"
          f"（中文 {info['cjk']}、英文 {info['english_words']} 個詞算 {info['english_units']} 字、"
          f"數字 {info['numbers']} 個算 {info['number_units']} 字）")
    print(f"預估秒數：約 {est:.0f} 秒（每分鐘 {cpm:g} 字）；講快到講慢大約 "
          f"{result['range_seconds'][0]:.0f}–{result['range_seconds'][1]:.0f} 秒")
    if pause:
        print(f"其中 {pause:g} 秒是動作或停頓，不講話")
    if args.target:
        adj = result["adjust_units"]
        tip = "" if result["verdict"] == "合格" else (f"，大約要刪 {-adj} 字" if adj < 0 else f"，還可以加 {adj} 字")
        print(f"目標 {args.target:g} 秒（約 {result['target_units']} 字）：{result['verdict']}{tip}")
    if lines:
        print("\n每一行的時間：")
        for r in lines:
            print(f"  {r['start']:>5.1f}–{r['end']:<5.1f} 秒  {r['units']:>3} 字  {r['text']}")
    if hints:
        print("\n要看一下的地方（只是提示）：")
        for h in hints:
            print(f"  [{h['kind']}] {h['text']} → {h['why']}")
    print("\n這是估算。請照稿唸一次計時，再用 calibrate 算出自己的語速。")
    return 0


def cmd_plan(args) -> int:
    try:
        structure, opening = resolve(args.structure, args.opening)
        rows = plan(args.seconds, structure, args.cpm, opening, args.opening_seconds)
    except ValueError as err:
        print(err, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"structure": STRUCTURES[structure][0], "opening": OPENINGS[opening]["name"], "seconds": args.seconds,
                          "cpm": args.cpm, "rows": rows}, ensure_ascii=False, indent=2))
        return 0
    print(f"{STRUCTURES[structure][0]}，開頭用「{OPENINGS[opening]['name']}」，{args.seconds} 秒，每分鐘 {args.cpm:g} 字，"
          f"全片約 {units_for(args.seconds, args.cpm)} 字")
    for r in rows:
        print(f"  {r['start']:>2}–{r['end']:<2} 秒  約 {r['units']:>3} 字  {r['segment']}")
    print("\n字數是上限：讓畫面演、不講話的時候，那幾秒就不放字。")
    print("開頭長度固定，其他段落照比例排。這是整理業界做法的起點，不是定律。")
    return 0


def cmd_calibrate(args) -> int:
    text = sys.stdin.read() if args.file == "-" else open(args.file, encoding="utf-8").read()
    units = spoken_units(text)["units"]
    speaking = args.seconds - pause_seconds(text)
    if speaking <= 0 or units == 0:
        print("需要有內容的稿子，秒數要大於 0，也要大於動作和停頓的時間", file=sys.stderr)
        return 2
    cpm = units * 60.0 / speaking
    if args.json:
        print(json.dumps({"units": units, "seconds": args.seconds, "cpm": round(cpm)}, ensure_ascii=False))
        return 0
    print(f"這份稿 {units} 字，你唸了 {args.seconds:g} 秒，語速大約每分鐘 {cpm:.0f} 字。")
    print(f"之後加上 --cpm {cpm:.0f} 來估算。")
    if not CPM_SLOW * 0.8 <= cpm <= CPM_FAST * 1.25:
        print("這個數字離一般範圍（220–270）比較遠，確認一下秒數有沒有量錯，或中間有沒有停很久。")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="短影片口播稿：算字數、估秒數、排時間（都是估算）")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("count", help="算字數、估秒數、抓可疑句子")
    c.add_argument("file", help="純口白稿的檔案，- 代表從標準輸入讀")
    c.add_argument("--target", type=float, default=0, help="目標秒數")
    c.add_argument("--cpm", type=float, default=CPM_DEFAULT, help="語速，每分鐘幾個字（預設 240）")
    c.add_argument("--opening", choices=sorted(OPENINGS), default="why", help="開頭路線，決定怎麼檢查開頭")
    c.add_argument("--by-line", action="store_true", help="列出每一行的起訖秒數")
    c.add_argument("--no-lint", action="store_true", help="不要列提示")
    c.add_argument("--json", action="store_true")
    c.set_defaults(func=cmd_count)
    pl = sub.add_parser("plan", help="照影片長度和結構排時間")
    pl.add_argument("--seconds", type=int, default=45)
    pl.add_argument("--structure", choices=sorted(STRUCTURES), help="預設 mistake")
    pl.add_argument("--opening", choices=sorted(OPENINGS), help="開頭路線（預設 why）")
    pl.add_argument("--opening-seconds", type=int, default=0, help="改接回主題之前的長度，不含接回主題")
    pl.add_argument("--cpm", type=float, default=CPM_DEFAULT)
    pl.add_argument("--json", action="store_true")
    pl.set_defaults(func=cmd_plan)
    ca = sub.add_parser("calibrate", help="用實際唸的秒數算出自己的語速")
    ca.add_argument("file")
    ca.add_argument("--seconds", type=float, required=True, help="實際唸完花了幾秒")
    ca.add_argument("--json", action="store_true")
    ca.set_defaults(func=cmd_calibrate)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
