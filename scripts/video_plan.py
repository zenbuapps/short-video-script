#!/usr/bin/env python3
"""短影片計畫檔的檢查和 prompt 組合。只用 Python 標準函式庫，離線可用，不會生成任何東西。

    python3 video_plan.py gate script plan.json     # 結論確認了嗎？可以寫腳本嗎？
    python3 video_plan.py gate prompts plan.json    # 人物、道具、場景確認了嗎？
    python3 video_plan.py gate generate plan.json   # 報價同意了嗎？可以生成嗎？
    python3 video_plan.py check plan.json           # 檢查每一段 prompt
    python3 video_plan.py images plan.json          # 組出人物、場景、起始畫面的圖片 prompt
    python3 video_plan.py render plan.json          # 組出可以複製的影片 prompt

檔名寫 - 代表從標準輸入讀。欄位說明在 references/video-prompts.md。
結束代碼：0 可以往下，1 被擋下來，2 檔案有問題。
"""
from __future__ import annotations

import argparse
import json
import re
import sys

MAX_SECONDS = 5      # 一個 prompt 最長幾秒。這是硬規則，不管模型能做多長
MIN_SECONDS = 3
CHARS_PER_SECOND = 4  # 中文對白，跟 script_check.py 的 240 字／分鐘一致

CONFIRMED, PROVISIONAL = "confirmed", "provisional"

# 一段只用一種主要運鏡。值是寫進 prompt 的英文
MOVES = {
    "locked": "Locked-off camera, the frame does not move.",
    "push-in": "Slow push in",
    "pull-out": "Slow pull out",
    "pan": "Slow pan",
    "tilt": "Slow tilt",
    "track": "Tracking shot",
    "orbit": "Slow orbit",
    "handheld": "Handheld camera with a very slight, steady sway",
    "crane": "Slow crane move",
}
MOVE_WORDS = {
    "push-in": r"push(?:es|ing)?[ -]in|dolly[ -]in|zoom(?:s|ing)?[ -]in",
    "pull-out": r"pull(?:s|ing)?[ -](?:out|back)|dolly[ -]out|zoom(?:s|ing)?[ -]out",
    "pan": r"\bpan(?:s|ning)?\b",
    "tilt": r"\btilt(?:s|ing)? (?:up|down)\b",
    "track": r"\btrack(?:s|ing)\b|follow shot",
    "orbit": r"\borbit(?:s|ing)?\b",
    "handheld": r"\bhandheld\b",
    "crane": r"\bcrane\b",
}
LENS = re.compile(r"\b\d{2,3} ?mm\b|macro|fisheye|anamorphic|tilt-shift", re.I)
# 看得到的小動作。有人的片段至少要兩種
CUES = {
    "眼睛": r"\beyes?\b|\bgaze\b|\blooks?\b|\bglances?\b|\bblinks?\b|\beyelids?\b",
    "眉": r"\bbrows?\b|\beyebrows?\b|\bforehead\b",
    "嘴": r"\blips?\b|\bmouth\b",
    "下巴": r"\bjaw\b|\bchin\b",
    "呼吸": r"\bbreath(?:s|es|ing)?\b|\bexhales?\b|\binhales?\b|\bswallows?\b",
    "身體": r"\bshoulders?\b|\bhands?\b|\bfingers?\b|\bthumb\b|\bhead\b|\bneck\b",
}
OVERACT = re.compile(
    r"\b(?:big|wide|broad|bright|beaming|huge) (?:smile|grin)|\bgrin(?:s|ning)?\b|\blaugh(?:s|ing)?\b|"
    r"mouth wide open|wide[- ]open mouth|jaw drops?|\bgasps?\b|\bscream(?:s|ing)?\b|\bshout(?:s|ing)?\b|"
    r"\bshocked\b|\becstatic\b|\bfurious\b|\bexaggerated\b|\bdramatic(?:ally)? express", re.I)
SMALL_MOUTH = re.compile(r"(?:lips?|mouth|jaw)[^.]*\b(?:barely|slightly|small|little|narrow)\b|"
                         r"\b(?:barely|slightly|small|little|narrow)\b[^.]*(?:lips?|mouth|jaw)", re.I)
# 單獨拿出來會看不懂的說法
DANGLING = re.compile(
    r"\b(?:previous|prior|preceding|earlier|last|next|following) (?:clip|shot|scene|segment|video|prompt)|"
    r"\bclip \d|\bshot \d|\bas before\b|\bas above\b|\bsame as\b|\bcontinu(?:e|es|ing) from\b|"
    r"上一段|前一段|下一段|同上|如上|跟前面一樣", re.I)
VIOLENCE = re.compile(r"\b(?:slaps?|punch(?:es)?|shoves?|hits?|grabs?|chok(?:es|ing)|throws?|smash(?:es)?|kicks?)\b", re.I)
CJK = re.compile(r"[㐀-䶿一-鿿]")
DIALOGUE = re.compile(r"\{([^}]*)\}")

TEXT_FIELDS = ("start", "action", "expression", "framing", "light", "sound", "end", "keep")
REQUIRED = {
    "start": "起始畫面", "end": "結束畫面", "action": "主要動作", "lens": "鏡頭規格", "framing": "距離和角度",
    "move": "運鏡", "light": "光線", "sound": "聲音或對白", "link": "跟前後段怎麼接", "keep": "要維持和不要出現的東西",
    "zh": "中文對照",
}


def load(path: str) -> dict:
    data = json.load(sys.stdin) if path == "-" else json.load(open(path, encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("計畫檔最外層要是一個物件")
    return data


# ---------------------------------------------------------------- 關卡

def gate_script(p: dict) -> list[str]:
    """沒有跟使用者對過結論，就不能寫完整腳本。"""
    c = p.get("conclusion") or {}
    out = []
    if c.get("status") not in (CONFIRMED, PROVISIONAL):
        out.append("結論還沒跟使用者確認。先給 2 到 3 個不同方向，等他選、改，或說「你決定」")
    if c.get("status") == PROVISIONAL and not c.get("user_said_you_decide"):
        out.append("只有使用者說「你決定」才可以先用暫定的結論")
    for key, name in (("point", "這支要講的觀點"), ("last_line", "最後一句"), ("action", "希望觀眾做什麼")):
        if not str(c.get(key) or "").strip():
            out.append(f"還沒定：{name}")
    return out


def gate_prompts(p: dict) -> list[str]:
    """人物、道具、場景先確認，才寫影片 prompt。preview＝使用者要先看全部文字，可以先寫，但不能生成。"""
    out = []
    elements = p.get("elements") or {}
    if not any(e.get("type") == "scene" for e in elements.values()):
        out.append("還沒有場景")
    for key, e in elements.items():
        name = f"{key}（{e.get('name', '')}）"
        if e.get("type") not in ("person", "prop", "scene"):
            out.append(f"{name}：type 要是 person、prop 或 scene")
        if not str(e.get("desc") or "").strip():
            out.append(f"{name}：沒有固定描述")
        if e.get("real_person") and not e.get("consent"):
            out.append(f"{name}：是真人，要先確認是本人或已經取得同意")
        if e.get("real_product") and not e.get("photo"):
            out.append(f"{name}：是真實產品，要先拿到照片，不能憑空畫")
        if not p.get("preview") and not e.get("confirmed"):
            out.append(f"{name}：使用者還沒確認")
    return out


def gate_generate(p: dict) -> list[str]:
    """生成前：沒有檢查問題、不是預覽、報價列清楚、使用者同意。"""
    out = []
    if p.get("preview"):
        out.append("這是先看文字的預覽版。人物、道具、場景確認後，把 preview 拿掉才能生成")
    out += gate_prompts({**p, "preview": False}) + check(p)
    q = p.get("quote") or {}
    for key, name in (("model", "模型"), ("clips", "片段數"), ("credits_total", "預估點數"), ("checked_at", "查報價的日期")):
        if not q.get(key):
            out.append(f"報價沒有寫：{name}")
    if q.get("clips") and q["clips"] != len(p.get("clips") or []):
        out.append("報價的片段數跟計畫裡的不一樣，要重新報價")
    if q.get("approved") is not True:
        out.append("使用者還沒同意這個報價")
    return out


# ---------------------------------------------------------------- 檢查

def dialogue_chars(text: str) -> int:
    return sum(len(CJK.findall(line)) for line in DIALOGUE.findall(text))


def spoken_chars(text: str) -> int:
    """念出來大約幾個音：中文一字一音，AI 這種縮寫一個字母一音。"""
    return len(CJK.findall(text)) + len(re.findall(r"[A-Z0-9]", text))


def squeeze(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def speaker(p: dict, clip: dict) -> str | None:
    """對嘴的是誰。只有一個人就不用寫 speaker。"""
    people = [u for u in clip.get("uses") or [] if (p.get("elements") or {}).get(u, {}).get("type") == "person"]
    if clip.get("speaker"):
        return clip["speaker"] if clip["speaker"] in people else None
    return people[0] if len(people) == 1 else None


def check_voice(p: dict, clip: dict) -> list[str]:
    """say＝這段蓋到的口白。lips＝畫面上的人對嘴講，沒有就是旁白。"""
    out, say = [], str(clip.get("say") or "")
    spoken = [squeeze(x) for x in DIALOGUE.findall(str(clip.get("sound") or ""))]
    if say:
        use = clip.get("use_seconds") or clip.get("seconds") or 0
        n = spoken_chars(say)
        if n > use * CHARS_PER_SECOND:
            out.append(f"口白 {n} 個音，剪進去只有 {use:g} 秒，講不完，至少要 {n / CHARS_PER_SECOND:g} 秒")
    if clip.get("lips") and spoken != [squeeze(say)]:
        out.append("要對嘴，sound 的 {} 裡要放跟 say 一字不差的一句")
    if say and not clip.get("lips") and spoken:
        out.append("這段是旁白，sound 不要寫對白，不然模型會讓人開口")
    if (clip.get("lips") or clip.get("audio_ref")) and not speaker(p, clip):
        out.append("不知道誰在講，speaker 寫那個人的代號")
    return out


def notes(p: dict) -> list[str]:
    """不一定是錯，請人再看一眼。故意用同角度對比時可以不改。"""
    out, clips = [], p.get("clips") or []
    for a, b in zip(clips, clips[1:]):
        pair = f"{a.get('id')} 和 {b.get('id')}"
        if a.get("shot") and a.get("shot") == b.get("shot"):
            out.append(f"{pair} 構圖一樣（{a['shot']}），連著看像沒有換鏡頭")
        if a.get("move") and a.get("move") == b.get("move"):
            out.append(f"{pair} 運鏡一樣（{a['move']}）")
    if any(c.get("say") for c in clips) and not str(p.get("narration") or "").strip():
        out.append("沒有放確認過的完整口白（narration），所以沒有比對有沒有漏字")
    for c in clips:
        if c.get("say") and not c.get("lips") and speaker(p, c) \
                and not re.search(r"lips?[^.]*(?:closed|together)|mouth[^.]*closed|from behind|back of (?:his|her) head",
                                  f"{c.get('expression', '')} {c.get('framing', '')}", re.I):
            out.append(f"{c.get('id')} 是旁白又看得到臉，寫清楚嘴巴閉著")
    return out


def check_clip(p: dict, clip: dict) -> list[str]:
    out, elements, model = [], p.get("elements") or {}, p.get("model") or {}
    sec = clip.get("seconds")
    if isinstance(sec, bool) or not isinstance(sec, (int, float)):
        out.append("沒有寫秒數")
    else:
        if sec > MAX_SECONDS:
            out.append(f"{sec:g} 秒太長，一個 prompt 最多 {MAX_SECONDS} 秒，拆成兩段")
        elif sec < MIN_SECONDS:
            out.append(f"{sec:g} 秒太短，生成至少 {MIN_SECONDS} 秒，多的剪掉")
        if model.get("min_seconds") and sec < model["min_seconds"]:
            out.append(f"{model.get('name', '這個模型')} 最短要 {model['min_seconds']} 秒")
        if model.get("whole_seconds") and sec != int(sec):
            out.append(f"{model.get('name', '這個模型')} 只能用整數秒")
        if clip.get("use_seconds") and clip["use_seconds"] > sec:
            out.append("剪進去的秒數比生成的還長")
    for key, name in REQUIRED.items():
        if not str(clip.get(key) or "").strip():
            out.append(f"沒有寫：{name}")
    uses = clip.get("uses") or []
    for u in uses:
        if u not in elements:
            out.append(f"用了沒有定義的代號 {u}")
    kinds = [elements[u].get("type") for u in uses if u in elements]
    if kinds.count("scene") != 1:
        out.append("一段要剛好一個場景")
    text = " ".join(str(clip.get(k) or "") for k in TEXT_FIELDS)
    for u in re.findall(r"<([A-Z][A-Z0-9_]*)>", text):
        if u not in uses:
            out.append(f"寫到 <{u}>，但 uses 沒有列，單獨看會不知道是誰或什麼")
    m = DANGLING.search(text)
    if m:
        out.append(f"「{m.group(0)}」單獨拿出來看不懂，把內容直接寫出來")
    if clip.get("lens") and not LENS.search(clip["lens"]):
        out.append("鏡頭規格要寫焦段或鏡頭種類（35mm、85mm、macro…），不要只寫 cinematic")
    if clip.get("move") and clip["move"] not in MOVES:
        out.append(f"運鏡要用這幾種：{'、'.join(MOVES)}")
    extra = [k for k, rx in MOVE_WORDS.items() if k != clip.get("move")
             and re.search(rx, f"{clip.get('framing', '')} {clip.get('move_note', '')}", re.I)]
    if extra:
        out.append(f"一段只用一種主要運鏡，還寫到了 {'、'.join(extra)}")
    if "person" in kinds:
        exp = str(clip.get("expression") or "")
        if not exp.strip():
            out.append("有人的片段要寫表情")
        else:
            if sum(bool(re.search(rx, exp, re.I)) for rx in CUES.values()) < 2:
                out.append("表情至少寫兩個看得到的小動作（眼神、眉、嘴、下巴、呼吸、手），不要只寫 natural")
            m = OVERACT.search(f"{exp} {clip.get('action', '')} {clip.get('start', '')} {clip.get('end', '')}")
            if m:
                out.append(f"「{m.group(0)}」表情太大，改成收著演的小動作")
            if DIALOGUE.search(text) and not SMALL_MOUTH.search(exp):
                out.append("有對白，要寫嘴巴張開的幅度很小")
    n = dialogue_chars(text)
    if n and isinstance(sec, (int, float)) and n > sec * CHARS_PER_SECOND:
        out.append(f"對白 {n} 個字，{sec:g} 秒講不完，最多 {int(sec * CHARS_PER_SECOND)} 個字")
    out += check_voice(p, clip)
    if p.get("opening") == "argument":
        m = VIOLENCE.search(text)
        if m:
            out.append(f"爭吵不能有肢體暴力：「{m.group(0)}」")
    if clip.get("prompt"):  # 手寫或改過的 prompt，固定描述要一字不差
        for u in uses:
            d = (elements.get(u) or {}).get("desc")
            if d and d not in clip["prompt"]:
                out.append(f"{u} 的描述跟設定不一樣，每一段都要一字不差")
        if DANGLING.search(clip["prompt"]):
            out.append("prompt 裡提到別的片段，單獨拿出來看不懂")
    return out


def check(p: dict) -> list[str]:
    clips = p.get("clips") or []
    out = [] if clips else ["還沒有片段"]
    ids = [c.get("id") for c in clips]
    if len(set(ids)) != len(ids):
        out.append("片段代號重複")
    for c in clips:
        out += [f"{c.get('id', '？')}：{x}" for x in check_clip(p, c)]
    if clips and p.get("narration"):
        want, got = squeeze(p["narration"]), squeeze("".join(str(c.get("say") or "") for c in clips))
        if want != got:
            i = next((i for i, (x, y) in enumerate(zip(want, got)) if x != y), min(len(want), len(got)))
            out.append(f"各段的口白接起來跟確認過的不一樣，從「{want[max(0, i - 6):i + 6]}」開始")
    made = {im.get("id") for im in p.get("images") or []}
    for c in clips:
        for key in ("start_image", "end_image"):
            if c.get(key) and c[key] not in made:
                out.append(f"{c.get('id')}：{key} 用了沒有定義的圖 {c[key]}")
    for im in p.get("images") or []:
        for key in ("id", "title", "ratio", "prompt", "zh"):
            if not im.get(key):
                out.append(f"圖 {im.get('id', '？')}：沒有寫 {key}")
        for u in re.findall(r"\[\[([^\]]*)\]\]", im.get("prompt") or ""):
            if u not in (p.get("elements") or {}):
                out.append(f"圖 {im.get('id')}：用了沒有定義的代號 {u}")
    for ch in p.get("charts") or []:
        name = ch.get("title") or "圖表"
        if not ch.get("data"):
            out.append(f"{name}：沒有真實數據就不做圖表")
        if not ch.get("source"):
            out.append(f"{name}：沒有寫數據來源")
        if ch.get("public_ok") is not True:
            out.append(f"{name}：還沒確認這些數據可以公開")
    return out


# ---------------------------------------------------------------- 組 prompt

KIND_USE = {
    "person": "Use only the face, hairstyle, body shape and clothing",
    "prop": "Use only the shape, material and color",
    "scene": "Use only the space, materials and layout, not any people in it. The camera angle and light follow the text below",
}


def compose(p: dict, clip: dict) -> str:
    """每段都把人物、場景、道具的固定描述整段放進去，所以單獨複製也看得懂。"""
    if clip.get("prompt"):
        return clip["prompt"]
    elements, lines, n = p["elements"], [], 0
    if clip.get("start_image"):
        n += 1
        lines.append(f"@Image {n} is the first frame.")
    if clip.get("end_image"):
        n += 1
        lines.append(f"@Image {n} is the last frame.")
    for u in clip["uses"]:
        e = elements[u]
        if e.get("no_image"):
            lines.append(f"<{u}>: {e['desc']}")
            continue
        count = max(1, len(e.get("photos") or []))  # 同一個人或產品有好幾張照片，就連續編號
        tags = [f"@Image {i}" for i in range(n + 1, n + count + 1)]
        n += count
        verb = f"is {tags[0]}" if count == 1 else f"is shown in {', '.join(tags[:-1])} and {tags[-1]}, all the same one"
        lines.append(f"<{u}> {verb}: {e['desc']} {KIND_USE[e['type']]}.")
    if clip.get("audio_ref"):
        lines.append(f"@Audio 1 defines <{speaker(p, clip)}>'s voice, spoken line and speaking pace.")
    note = (clip.get("move_note") or "").strip()
    move = MOVES[clip["move"]].rstrip(".") + (f" {note}" if note and clip["move"] != "locked" else "")
    lines += [
        "",
        f"Vertical 9:16, one continuous {clip['seconds']:g}-second shot, live-action film look.",
        f"First frame: {clip['start']}",
        f"Action: {clip['action']}",
    ]
    if clip.get("expression"):
        lines.append(f"Performance, restrained and lifelike: {clip['expression']}")
    lines += [
        f"Camera: {clip['lens']}. {clip['framing']} {move.rstrip('.')}.",
        f"Light: {clip['light']}",
        f"Sound: {clip['sound']}",
        f"Last frame: {clip['end']}",
        f"Keep: {clip['keep']}",
    ]
    return "\n".join(lines)


def upload_order(p: dict, clip: dict) -> list[str]:
    out = []
    if clip.get("start_image"):
        out.append(f"起始畫面 {clip['start_image']}")
    if clip.get("end_image"):
        out.append(f"結束畫面 {clip['end_image']}")
    for u in clip["uses"]:
        e = p["elements"][u]
        if not e.get("no_image"):
            out += [f"{e.get('name', u)}：{x}" for x in e["photos"]] if e.get("photos") else [f"{u}（{e.get('name', '')}）"]
    return out


def fill(p: dict, text: str) -> str:
    """圖片 prompt 裡的 [[代號]] 換成固定描述。"""
    return re.sub(r"\[\[([A-Z][A-Z0-9_]*)\]\]", lambda m: p["elements"][m.group(1)]["desc"].rstrip("."), text)


def render_images(p: dict) -> str:
    out = []
    for im in p.get("images") or []:
        refs = "、".join(f"{i}. {x}" for i, x in enumerate(im.get("refs") or [], 1)) or "不用"
        out += [f"### {im['id']} {im['title']}（{im['ratio']}）", "", f"參考圖：{refs}", "",
                "```text", fill(p, im["prompt"]), "```", "", f"**中文對照：** {im['zh']}", ""]
    return "\n".join(out)


def render(p: dict) -> str:
    out = []
    for c in p["clips"]:
        use = f"，剪進去 {c['use_seconds']:g} 秒" if c.get("use_seconds") else ""
        out += [f"### {c['id']} {c.get('title', '')}（生成 {c['seconds']:g} 秒{use}）", ""]
        if c.get("alt_for"):
            out += [f"**替代畫面：** 有「{c['alt_for']}」就不用生這段。", ""]
        if c.get("say"):
            out += [f"**口白（{'畫面上的人對嘴講' if c.get('lips') else '旁白，嘴巴不動'}）：** {c['say']}", ""]
        if c.get("audio_ref"):
            out += ["聲音參考：從完整旁白剪出這一句，當第 1 段聲音放進去。", ""]
        out += [
                "參考圖，照這個順序放：" + "、".join(f"{i}. {x}" for i, x in enumerate(upload_order(p, c), 1)), "",
                "```text", compose(p, c), "```", "",
                f"**中文對照：** {c['zh']}", "", f"**怎麼接：** {c['link']}", ""]
        if c.get("caption"):
            out += [f"**字卡（剪的時候打上去）：** {c['caption']}", ""]
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="短影片計畫檔：關卡、檢查、組 prompt（不會生成任何東西）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("gate", help="可不可以進下一步")
    g.add_argument("stage", choices=["script", "prompts", "generate"])
    g.add_argument("file")
    for name, text in (("check", "檢查每一段"), ("images", "組出人物、場景、起始畫面的圖片 prompt"),
                       ("render", "組出可以複製的影片 prompt")):
        sub.add_parser(name, help=text).add_argument("file")
    a = ap.parse_args(argv)
    try:
        p = load(a.file)
    except (OSError, ValueError) as err:
        print(f"計畫檔讀不到或格式不對：{err}", file=sys.stderr)
        return 2
    if a.cmd == "gate":
        problems = {"script": gate_script, "prompts": gate_prompts, "generate": gate_generate}[a.stage](p)
    elif a.cmd == "images":  # 場景圖在確認之前就要給，所以只看描述有沒有寫齊
        problems = gate_prompts({**p, "preview": True}) + [x for x in check({**p, "clips": []}) if x != "還沒有片段"]
    else:
        problems = gate_prompts(p) + check(p)
    err_out = sys.stderr if a.cmd in ("render", "images") else sys.stdout
    if problems:
        print("擋下來，先處理：", file=err_out)
        for x in problems:
            print(f"- {x}", file=err_out)
        return 1
    if a.cmd in ("render", "images"):
        print(render(p) if a.cmd == "render" else render_images(p))
    elif a.cmd == "gate" and a.stage == "generate":
        print("可以生成。" + ("" if p.get("first_clip_ok") else "先只生第一段，使用者確認人物和表情後再做其他段。"))
    elif a.cmd == "gate" and a.stage == "script" and p["conclusion"]["status"] == PROVISIONAL:
        print("可以往下。結論是暫定的，交付時要標明。")
    else:
        print("可以往下。")
    if a.cmd == "check":
        clips = p["clips"]
        print(f"{len(clips)} 段，生成 {sum(c['seconds'] for c in clips):g} 秒，"
              f"剪進去 {sum(c.get('use_seconds') or c['seconds'] for c in clips):g} 秒。")
        for x in notes(p):
            print(f"再看一眼：{x}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
