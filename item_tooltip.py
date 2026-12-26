# item_tooltip.py
# --------------------------------------------------------------------------
# DC設定のアイテム一覧ホバー用アイテム説明カード（追加装飾機能・分離モジュール）。
#
# ゲーム内と同じ入力（item.dat / lang/{jp,en} の説明Lua / Data/Misc/iconItem.smi）を
# 直接読んで、カード型ツールチップを表示する。
# 不要になった場合は、このファイルを削除し dc_setting_gui.py の接続
# （_setup_item_tooltip 呼び出しとメソッド）を消すだけで除去できる。
# --------------------------------------------------------------------------

from __future__ import annotations

import collections
import math
import os
import queue
import re
import struct
import threading
import tkinter as tk
from tkinter import font as tkfont
from dataclasses import dataclass

import i18n
import ui_theme
from item_dat_loader import ItemDatLoader, resolve_redstone_base_dir
from packet_crypt import generate_scenario_decode_key, decode_scenario_buffer


# ── 定数 ──
_ITEM_RECORD_SIZE = 426
_ICON_SIZE = 34
_SMI_BPP_OFFSET = 60
_SMI_COUNT_OFFSET = 64
_SMI_OFFSETS_OFFSET = 68

_HOVER_DELAY_MS = 350
_INIT_POLL_MS = 60
_ICON_CACHE_MAX = 64

_CARD_WIDTH = 380
_CARD_BG = "#0a0d12"
_CARD_BORDER = "#b8963c"
_CARD_DIVIDER = "#7a6728"
_TITLE_FG = "#ffe082"
_SECTION_FG = "#58d8ff"
_BODY_FG = "#ffffff"
_ELLIPSIS_FG = "#c9b26a"
_SCREEN_MARGIN = 40

# Lua説明文内の色タグ <c:NAME> ... <n>
_TAG_SPLIT_PATTERN = re.compile(r"(<c:[^>]+>|<n>)", re.IGNORECASE)
_COLOR_TAG_MAP = {
    "LTGREEN": "#7ee787",
    "LTRED": "#ff6b6b",
    "LTYELLOW": "#ffe082",
    "LTORANGE": "#ffab40",
    "LTCYAN": "#58d8ff",
    "LTBLUE": "#64b5f6",
    "LTPURPLE": "#c792ea",
    "LTMAGENTA": "#ff80ab",
    "LTWHITE": "#ffffff",
}

# 性別・職業制限 (0:男 / 1:女)。日本語名はアイテムサイトのゲーム内準拠テーブル、
# 英語名はゲーム内 lang/en/heroJobName.lua の並びに対応。
_JOBS = (
    ("剣士", "Knight", 0),
    ("戦士", "Warrior", 0),
    ("ウィザード", "Wizard", 0),
    ("ウルフマン", "Werewolf", 0),
    ("ビショップ", "Priest", 0),
    ("天使", "Fallen Angel", 0),
    ("シーフ", "Rogue", 0),
    ("武道家", "Fighter", 0),
    ("ランサー", "Magic Lancer", 1),
    ("アーチャー", "Magic Archer", 1),
    ("ビーストテイマー", "Beast Tamer", 1),
    ("サマナー", "Summoner", 1),
    ("プリンセス", "Princess", 1),
    ("リトルウィッチ", "Magical Girl", 1),
    ("ネクロマンサー", "Necromancer", 1),
    ("悪魔", "Devil", 1),
    ("霊術師", "Soul Bringer", 1),
    ("闘士", "Champion", 1),
    ("光奏師", "Opticalist", 0),
    ("獣人", "Beastman", 0),
    ("メイド", "Maid", 1),
    ("黒魔術師", "Demon Sorceress", 0),
)

# 要求能力値の並び（力, 敏捷, 健康, 知恵, 知識, カリスマ, 幸運）
_STAT_NAMES = {
    "ja": ("力", "敏捷", "健康", "知恵", "知識", "カリスマ", "幸運"),
    "en": ("Strength", "Alacrity", "Fitness", "Wisdom", "Knowledge", "Charisma", "Luck"),
}

_LABELS = {
    "ja": {
        "sec_basic": "基本情報",
        "sec_req": "要求能力値",
        "sec_jobs": "着用可能な職業",
        "sec_drop": "DropLv/係数",
        "attack": "攻撃力",
        "range": "射程",
        "level": "レベル",
        "drop_level": "ドロップレベル",
        "drop_coef": "ドロップ係数",
        "stack": "スタック数",
        "male_only": "男性キャラ専用アイテム",
        "female_only": "女性キャラ専用アイテム",
        "seconds": "秒",
    },
    "en": {
        "sec_basic": "Basic Info",
        "sec_req": "Requirements",
        "sec_jobs": "Usable Classes",
        "sec_drop": "DropLv/Coefficient",
        "attack": "Attack Power",
        "range": "Range",
        "level": "Level",
        "drop_level": "Drop Level",
        "drop_coef": "Drop Coefficient",
        "stack": "Stackable",
        "male_only": "Male character only",
        "female_only": "Female character only",
        "seconds": "sec",
    },
}


# ── Luaテンプレート・効果説明 ──
_LUA_TEMPLATE_PATTERN = re.compile(r'\[(\d+)\]\s*=\s*"((?:[^"\\]|\\.)*)"', re.DOTALL)
_PLACEHOLDER_PATTERN = re.compile(r"\[([+-]?)(\d+)\]")


def _read_text_auto(path: str) -> str:
    raw = open(path, "rb").read()
    for enc in ("utf-8", "cp932"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("cp932", errors="ignore")


def _load_lua_templates(path: str) -> dict:
    if not os.path.isfile(path):
        raise FileNotFoundError(f"説明テンプレートが見つかりません: {path}")
    text = _read_text_auto(path)
    result = {}
    for id_str, tmpl in _LUA_TEMPLATE_PATTERN.findall(text):
        result[int(id_str)] = tmpl.replace('\\"', '"').replace("\\n", "\n")
    if not result:
        raise ValueError(f"説明テンプレートを読み取れませんでした: {path}")
    return result


def _replace_placeholders(template: str, values: list) -> str:
    """unique_ops 用の単純置換。"""
    if template is None:
        return ""

    def _repl(m):
        sign = m.group(1)
        idx = int(m.group(2))
        try:
            v = values[idx]
        except Exception:
            return ""
        if isinstance(v, int) and v == 65535:
            return ""
        s = str(v)
        if sign == "+":
            if isinstance(v, (int, float)):
                return f"+{s}" if float(v) >= 0 else s
            return s
        if sign == "-" and isinstance(v, (int, float)):
            return f"-{s}"
        return s

    return _PLACEHOLDER_PATTERN.sub(_repl, template)


def _round_half_away(value: float) -> int:
    return int(math.floor(value + 0.5)) if value >= 0 else int(math.ceil(value - 0.5))


def _adjust_effect_value(effect_id: int, placeholder_occ: int, value: int) -> int:
    """クライアント FUN_0053dfc0 (v608) のEffectID別補正。"""
    vid = int(effect_id)
    idx = int(placeholder_occ)
    v = int(value)
    if vid == 0x150:  # 336
        if idx == 0:
            return _round_half_away(v * 0.5 + 1.0)
        if idx == 1:
            return v + 0x14
        return v
    if vid == 0x151:  # 337
        if idx == 0:
            return _round_half_away(8.0 - v * 0.1)
        if idx == 1:
            return v * 3
        return v
    if vid == 0x152:  # 338
        return v + 5 if idx == 0 else v
    if vid == 0x153:  # 339
        return v * 200 + 100 if idx == 1 else v
    if vid == 0x154:  # 340
        return v * 2 + 10 if idx == 0 else v
    if vid == 0x155:  # 341
        return _round_half_away(v * 0.3 + 3.0) if idx == 0 else v
    if vid == 0x156:  # 342
        if idx == 0:
            return v * 10
        if idx == 1:
            return v + 1
        return v
    if vid == 0x157:  # 343
        return v * 50 + 100 if idx == 0 else v
    if vid == 0x158:  # 344
        if idx == 0:
            return v + 5
        if idx == 1:
            return v * 2 + 10
        return v
    if vid in (0x15D, 0x15E):  # 349, 350
        return v * 100 if idx in (0, 1) else v
    return v


def _render_effect_template_params(template: str, params: list, effect_id: int) -> str:
    """[k] を Params[k] の範囲へ置換し、EffectID別補正を適用。"""
    if template is None:
        return ""
    occ = 0

    def _repl(m):
        nonlocal occ
        sign = m.group(1)
        k = int(m.group(2))
        cur_occ = occ
        occ += 1
        if not isinstance(params, list) or k >= len(params):
            return ""
        p = params[k]
        if not isinstance(p, dict):
            return ""
        lo, hi = p.get("Low"), p.get("High")
        if lo is None or hi is None:
            return ""
        try:
            lo_i, hi_i = int(lo), int(hi)
        except Exception:
            return ""
        if sign == "-":
            lo_i, hi_i = -lo_i, -hi_i
        lo_i = _adjust_effect_value(effect_id, cur_occ, lo_i)
        hi_i = _adjust_effect_value(effect_id, cur_occ, hi_i)
        if lo_i == hi_i:
            if sign == "+" and lo_i > 0:
                return f"+{lo_i}"
            return str(lo_i)
        mn, mx = (lo_i, hi_i) if lo_i <= hi_i else (hi_i, lo_i)
        return f"{mn}~{mx}"

    return _PLACEHOLDER_PATTERN.sub(_repl, template)


def _clean_rendered_text(text: str) -> str:
    # 英語Luaの ## はゲーム内で %% 表示になるパーセント記号
    return (text or "").replace("##", "%")


# ── item.dat フル抽出（ツールチップ用・既存ローダーは変更しない） ──
@dataclass
class _TooltipRecord:
    item_id: int
    type_id: int
    attack_low: int
    attack_high: int
    attack_speed_raw: int
    attack_range: int
    required_level: int
    required_status: tuple
    drop_level: int
    drop_coefficient: int
    stackable: int
    image_shape: int
    effects: tuple          # ((effect_id, params), ...)
    unique_ops: tuple       # ((effect_id, values), ...)
    job_mode: str           # "none" / "male_only" / "female_only" / "jobs"
    job_ids: tuple


def _valid_ap_value(v) -> bool:
    if v is None:
        return False
    try:
        vi = int(v)
    except Exception:
        return True
    return vi not in (0, 65535)


def _resolve_effect_pair(block: bytes, selector: int) -> dict:
    off = 0x96 + selector * 4
    if off + 4 > len(block):
        return {"Low": 0, "High": 0}
    lo, hi = struct.unpack_from("<HH", block, off)
    if hi < lo:
        hi = lo
    return {"Low": lo, "High": hi}


def _extract_tooltip_records(item_dat_path: str) -> dict:
    with open(item_dat_path, "rb") as f:
        whole = f.read()
    if len(whole) < 12:
        raise ValueError(f"item.dat が短すぎます: {item_dat_path}")
    raw_key = struct.unpack_from("<i", whole, 0)[0]
    key = generate_scenario_decode_key(raw_key)
    header = decode_scenario_buffer(whole[4:12], key)
    record_count = struct.unpack_from("<i", header, 0)[0]
    if record_count <= 0:
        raise ValueError(f"item.dat の件数が不正です: {record_count} ({item_dat_path})")
    total = record_count * _ITEM_RECORD_SIZE
    if len(whole) < 12 + total:
        raise ValueError(
            f"item.dat のレコード領域が不足しています: 必要={12 + total}, 実際={len(whole)} ({item_dat_path})"
        )
    dec = decode_scenario_buffer(whole[12:12 + total], key)

    records = {}
    for rec_idx in range(record_count):
        block = dec[rec_idx * _ITEM_RECORD_SIZE:(rec_idx + 1) * _ITEM_RECORD_SIZE]
        if len(block) < _ITEM_RECORD_SIZE:
            break
        item_id = struct.unpack_from("<I", block, 0)[0]
        type_id = struct.unpack_from("<I", block, 76)[0]
        attack_range = struct.unpack_from("<H", block, 102)[0]
        attack_speed_raw = struct.unpack_from("<H", block, 106)[0]
        if type_id == 0:
            attack_low = struct.unpack_from("<H", block, 110)[0]
            attack_high = struct.unpack_from("<H", block, 108)[0]
        else:
            attack_low = struct.unpack_from("<H", block, 108)[0]
            attack_high = struct.unpack_from("<H", block, 110)[0]
        required_level = struct.unpack_from("<H", block, 120)[0]
        required_status = tuple(struct.unpack_from("<7H", block, 122))
        image_shape = struct.unpack_from("<H", block, 138)[0]
        stackable = struct.unpack_from("<H", block, 146)[0]
        drop_level = struct.unpack_from("<H", block, 148)[0]

        effects = []
        for rec_i in range(4):
            rec_off = 0x9E + rec_i * 10
            effect_id, sel0, sel1, sel2, sel3 = struct.unpack_from("<5H", block, rec_off)
            if effect_id == 0xFFFF:
                break
            selectors = (sel0, sel1, sel2, sel3)
            params = [_resolve_effect_pair(block, s) for s in selectors]
            effects.append((effect_id, params))

        unique_ops = []
        for slot in range(6):
            base = 198 + slot * 18
            effect_id = struct.unpack_from("<H", block, base)[0]
            values = tuple(struct.unpack_from("<8H", block, base + 2))
            if effect_id == 0xFFFF:
                continue
            unique_ops.append((effect_id, values))

        drop_coefficient = struct.unpack_from("<H", block, 330)[0]
        gender_byte = block[356]
        is_female_able = bool(gender_byte & 0x20)
        is_male_able = bool(gender_byte & 0x10)
        job_area = block[358:362]
        job_ids = []
        job_bit_count = 0
        for job_i, (_jp, _en, gender) in enumerate(_JOBS):
            byte_idx = job_i // 8
            bit_idx = job_i % 8
            if byte_idx < len(job_area) and (job_area[byte_idx] & (1 << bit_idx)):
                job_bit_count += 1
                if (gender == 0 and is_male_able) or (gender == 1 and is_female_able):
                    job_ids.append(job_i)

        if job_bit_count == len(_JOBS):
            if is_male_able and not is_female_able:
                job_mode = "male_only"
            elif is_female_able and not is_male_able:
                job_mode = "female_only"
            else:
                job_mode = "none"
        elif job_ids:
            job_mode = "jobs"
        else:
            job_mode = "none"

        records[int(item_id)] = _TooltipRecord(
            item_id=int(item_id),
            type_id=int(type_id),
            attack_low=int(attack_low),
            attack_high=int(attack_high),
            attack_speed_raw=int(attack_speed_raw),
            attack_range=int(attack_range),
            required_level=int(required_level),
            required_status=required_status,
            drop_level=int(drop_level),
            drop_coefficient=int(drop_coefficient),
            stackable=int(stackable),
            image_shape=int(image_shape),
            effects=tuple(effects),
            unique_ops=tuple(unique_ops),
            job_mode=job_mode,
            job_ids=tuple(job_ids),
        )
    return records


# ── iconItem.smi 直接読み込み ──
class _SmiIcons:
    """Data/Misc/iconItem.smi（16bpp RGB555・34x34）を必要な分だけ読む。"""

    def __init__(self, path: str):
        self.path = path
        if not os.path.isfile(path):
            raise FileNotFoundError(f"iconItem.smi が見つかりません: {path}")
        with open(path, "rb") as f:
            head = f.read(_SMI_OFFSETS_OFFSET)
            if len(head) < _SMI_OFFSETS_OFFSET:
                raise ValueError(f"iconItem.smi のヘッダが不足しています: {path}")
            self.bpp, self.count = struct.unpack_from("<ii", head, _SMI_BPP_OFFSET)
            if self.bpp != 16:
                raise ValueError(f"iconItem.smi のbppが未対応です: bpp={self.bpp} ({path})")
            if self.count <= 0:
                raise ValueError(f"iconItem.smi の画像数が不正です: count={self.count} ({path})")
            raw_offsets = f.read((self.count + 1) * 4)
            if len(raw_offsets) < (self.count + 1) * 4:
                raise ValueError(
                    f"iconItem.smi のオフセット表が不足しています: count={self.count}, 読取={len(raw_offsets)} ({path})"
                )
            self.offsets = struct.unpack(f"<{self.count + 1}i", raw_offsets)
            self.base = _SMI_OFFSETS_OFFSET + (self.count + 1) * 4
            file_size = os.path.getsize(path)
            if self.offsets[0] < 0 or self.base + self.offsets[-1] * 2 > file_size:
                raise ValueError(
                    f"iconItem.smi のオフセットがファイル範囲外です: base={self.base}, "
                    f"last={self.offsets[-1]}, size={file_size} ({path})"
                )

    def load_photo(self, master, shape_idx: int):
        idx = int(shape_idx)
        if idx == 0xFFFF or idx < 0 or idx >= self.count:
            return None
        so = self.base + self.offsets[idx] * 2
        with open(self.path, "rb") as f:
            f.seek(so)
            raw = f.read(4 + _ICON_SIZE * _ICON_SIZE * 2)
        if len(raw) < 4 + _ICON_SIZE * _ICON_SIZE * 2:
            raise ValueError(f"iconItem.smi のアイコン{idx}が短すぎます: so={so}, read={len(raw)} ({self.path})")
        w, h = struct.unpack_from("<HH", raw, 0)
        if (w, h) != (_ICON_SIZE, _ICON_SIZE):
            raise ValueError(f"iconItem.smi のアイコン{idx}のサイズが想定外です: {w}x{h} ({self.path})")
        words = struct.unpack_from(f"<{w * h}H", raw, 4)
        rows = []
        for y in range(h):
            row = y * w
            colors = []
            for x in range(w):
                v = words[row + x]
                r = ((v >> 10) & 0x1F) << 3
                g = ((v >> 5) & 0x1F) << 3
                b = (v & 0x1F) << 3
                colors.append(f"#{r:02x}{g:02x}{b:02x}")
            rows.append("{" + " ".join(colors) + "}")
        img = tk.PhotoImage(master=master, width=w, height=h)
        img.put(" ".join(rows))
        return img


# ── ツールチップ本文の組み立て ──
def _build_blocks(record: _TooltipRecord, lang: str, item_templates: dict, prefix_templates: dict) -> list:
    labels = _LABELS[lang]
    blocks = []

    def add_section(key: str):
        blocks.append(("section", f"<{labels[key]}>"))

    def add_line(text: str):
        if text:
            blocks.append(("line", text))

    # 基本情報
    add_section("sec_basic")
    add_line("- " + i18n.get_type_name(record.type_id))

    low_ok = _valid_ap_value(record.attack_low)
    high_ok = _valid_ap_value(record.attack_high)
    speed_ok = _valid_ap_value(record.attack_speed_raw)
    range_ok = _valid_ap_value(record.attack_range)
    if low_ok or high_ok or speed_ok or range_ok:
        parts = []
        if low_ok or high_ok:
            if low_ok and high_ok:
                li, hi = int(record.attack_low), int(record.attack_high)
                parts.append(str(li) if li == hi else f"{min(li, hi)}~{max(li, hi)}")
            else:
                parts.append(str(int(record.attack_low if low_ok else record.attack_high)))
        speed_sec = (record.attack_speed_raw / 100.0) if speed_ok else None
        if parts:
            atk = parts[0]
            if speed_sec is not None:
                atk += f" ({speed_sec:.2f} {labels['seconds']})"
            add_line(f"- {labels['attack']} {atk}")
        elif speed_sec is not None:
            add_line(f"- {labels['attack']} ({speed_sec:.2f} {labels['seconds']})")
        if range_ok:
            add_line(f"- {labels['range']} {int(record.attack_range)}")

    # ユニーク効果（itemExplain → prefixExplain）
    for effect_id, params in record.effects:
        if effect_id == 0xFFFF:
            continue
        tmpl = item_templates.get(effect_id) or prefix_templates.get(effect_id)
        if not tmpl:
            continue
        text = _clean_rendered_text(_render_effect_template_params(tmpl, params, effect_id))
        if not text:
            continue
        if not text.startswith("- "):
            text = "- " + text
        add_line(text)

    # ユニークオプション（prefixExplainのみ）
    for effect_id, values in record.unique_ops:
        if effect_id == 0xFFFF:
            continue
        tmpl = prefix_templates.get(effect_id)
        if not tmpl:
            continue
        text = _clean_rendered_text(_replace_placeholders(tmpl, list(values)))
        if not text:
            continue
        if not text.startswith("- "):
            text = "- " + text
        add_line(text)

    # 要求能力値
    req_lines = []
    if record.required_level != 0:
        req_lines.append(f"- {labels['level']} {record.required_level}")
    for stat_label, val in zip(_STAT_NAMES[lang], record.required_status):
        if val:
            req_lines.append(f"- {stat_label} {val}")
    if req_lines:
        add_section("sec_req")
        for line in req_lines:
            add_line(line)

    # 着用可能な職業
    job_lines = []
    if record.job_mode == "male_only":
        job_lines.append(f"- {labels['male_only']}")
    elif record.job_mode == "female_only":
        job_lines.append(f"- {labels['female_only']}")
    elif record.job_mode == "jobs":
        for job_id in record.job_ids:
            name = _JOBS[job_id][0 if lang == "ja" else 1]
            job_lines.append(f"- {name}")
    if job_lines:
        add_section("sec_jobs")
        for line in job_lines:
            add_line(line)

    # DropLv/係数
    add_section("sec_drop")
    add_line(f"- {labels['drop_level']} {record.drop_level}")
    coef = record.drop_coefficient if record.drop_coefficient else 1000
    add_line(f"- {labels['drop_coef']} {coef}")
    add_line(f"- {labels['stack']} {record.stackable}")

    return blocks


# ── コントローラ（ホバー制御・カード描画） ──
class ItemTooltipController:
    def __init__(self, root, tree, *, settings, block_items, names_map, on_error=None):
        self._root = root
        self._tree = tree
        self._settings = settings
        self._block_items = list(block_items)
        self._names_map = dict(names_map or {})
        self._on_error = on_error
        self._destroyed = False
        self._ready = False

        self._init_queue: "queue.Queue[tuple]" = queue.Queue()
        self._poll_after_id = None
        self._hover_after_id = None
        self._pending_row = None
        self._shown_row = None
        self._cursor_xy = (0, 0)
        self._tooltip_win = None
        self._icon_cache: "collections.OrderedDict[int, tk.PhotoImage]" = collections.OrderedDict()
        self._content_cache: dict = {}

        # 読み込み後の状態
        self._lang = "ja"
        self._records = {}
        self._item_templates = {}
        self._prefix_templates = {}
        self._smi = None
        self._title_font = None
        self._body_font = None
        self._section_font = None

        try:
            root.bind("<Destroy>", self._on_root_destroy, add="+")
        except tk.TclError:
            pass
        threading.Thread(target=self._load_worker, daemon=True).start()
        self._schedule_poll()

    # ── バックグラウンド読み込み ──
    def _load_worker(self):
        try:
            settings = self._settings
            loader = ItemDatLoader(getattr(settings, "red_stone_dat_path", "") or None)
            item_dat_path = loader.resolve_path()
            if not item_dat_path or not os.path.isfile(item_dat_path):
                raise FileNotFoundError(
                    f"item.dat が見つかりません: {item_dat_path or '(未解決)'}"
                )
            base_dir = resolve_redstone_base_dir(loader)
            if not base_dir or not os.path.isdir(base_dir):
                raise FileNotFoundError(f"Red Stone ベースフォルダが見つかりません: {base_dir!r}")
            lang = i18n.get_language()
            lang = "en" if lang == "en" else "ja"
            lang_folder = "en" if lang == "en" else "jp"
            lua_dir = os.path.join(base_dir, "lang", lang_folder)
            item_templates = _load_lua_templates(os.path.join(lua_dir, "special_itemExplain.lua"))
            prefix_templates = _load_lua_templates(os.path.join(lua_dir, "special_prefixExplain.lua"))
            smi_path = os.path.join(base_dir, "Data", "Misc", "iconItem.smi")
            icons = _SmiIcons(smi_path)
            records = _extract_tooltip_records(item_dat_path)
            self._init_queue.put(("ok", {
                "lang": lang,
                "item_templates": item_templates,
                "prefix_templates": prefix_templates,
                "smi": icons,
                "records": records,
            }))
        except Exception as e:
            self._init_queue.put(("err", f"{type(e).__name__}: {e}"))

    def _schedule_poll(self):
        if self._destroyed:
            return
        try:
            self._poll_after_id = self._root.after(_INIT_POLL_MS, self._poll_init)
        except tk.TclError:
            self._poll_after_id = None

    def _poll_init(self):
        self._poll_after_id = None
        if self._destroyed:
            return
        try:
            kind, payload = self._init_queue.get_nowait()
        except queue.Empty:
            self._schedule_poll()
            return
        if kind == "ok":
            try:
                self._activate(payload)
            except Exception as e:
                self._report_error(f"ツールチップ初期化エラー: {type(e).__name__}: {e}")
        else:
            self._report_error(f"ツールチップ読み込みエラー: {payload}")

    def _activate(self, payload: dict):
        self._lang = payload["lang"]
        self._item_templates = payload["item_templates"]
        self._prefix_templates = payload["prefix_templates"]
        self._smi = payload["smi"]
        self._records = payload["records"]
        fonts = ui_theme.fonts(self._root)
        family = fonts["base"].actual("family")
        self._title_font = tkfont.Font(root=self._root, family=family, size=10, weight="bold")
        self._body_font = fonts["small"]
        self._section_font = fonts["small_bold"]

        tree = self._tree
        tree.bind("<Motion>", self._on_motion, add="+")
        tree.bind("<Leave>", self._on_leave, add="+")
        tree.bind("<ButtonPress-1>", self._on_hide_event, add="+")
        tree.bind("<B1-Motion>", self._on_hide_event, add="+")
        tree.bind("<MouseWheel>", self._on_hide_event, add="+")
        tree.bind("<Configure>", self._on_hide_event, add="+")
        self._ready = True

    def _report_error(self, message: str):
        if self._on_error is not None:
            try:
                self._on_error(message)
            except Exception:
                pass

    # ── ホバー制御 ──
    def _cancel_hover(self):
        if self._hover_after_id is not None:
            try:
                self._root.after_cancel(self._hover_after_id)
            except tk.TclError:
                pass
            self._hover_after_id = None

    def hide(self):
        self._cancel_hover()
        self._pending_row = None
        win = self._tooltip_win
        self._tooltip_win = None
        self._shown_row = None
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass

    def _on_hide_event(self, _event=None):
        self.hide()

    def _on_leave(self, _event=None):
        self.hide()

    def _on_motion(self, event):
        if not self._ready or self._destroyed:
            return
        row_id = self._tree.identify_row(event.y)
        if not row_id or not row_id.isdigit():
            self.hide()
            return
        if row_id == self._pending_row or row_id == self._shown_row:
            self._cursor_xy = (event.x_root, event.y_root)
            return
        self.hide()
        self._pending_row = row_id
        self._cursor_xy = (event.x_root, event.y_root)
        try:
            self._hover_after_id = self._root.after(_HOVER_DELAY_MS, self._show_pending)
        except tk.TclError:
            self._hover_after_id = None

    def _show_pending(self):
        self._hover_after_id = None
        row_id = self._pending_row
        if not row_id or self._destroyed:
            return
        try:
            if not self._tree.exists(row_id):
                self._pending_row = None
                return
            real_idx = int(row_id)
            if real_idx < 0 or real_idx >= len(self._block_items):
                self._pending_row = None
                return
            item = self._block_items[real_idx]
            record = self._records.get(int(item.id))
            if record is None:
                self._pending_row = None
                self._report_error(
                    f"ツールチップ生成エラー: item.dat に ID {item.id} のレコードが見つかりません"
                )
                return
            blocks = self._content_cache.get(record.item_id)
            if blocks is None:
                blocks = _build_blocks(record, self._lang, self._item_templates, self._prefix_templates)
                self._content_cache[record.item_id] = blocks
            display_name = self._names_map.get(item.id) or item.name or f"ID:{item.id}"
            self._pending_row = None
            self._show_card(record, display_name, blocks)
            self._shown_row = row_id
        except Exception as e:
            self._pending_row = None
            self.hide()
            self._report_error(f"ツールチップ表示エラー: {type(e).__name__}: {e}")

    # ── カード描画 ──
    def _get_icon(self, shape_idx: int):
        cached = self._icon_cache.get(shape_idx)
        if cached is not None:
            self._icon_cache.move_to_end(shape_idx)
            return cached
        if self._smi is None:
            return None
        try:
            img = self._smi.load_photo(self._root, shape_idx)
        except Exception as e:
            self._report_error(f"アイコン読み込みエラー (index={shape_idx}): {type(e).__name__}: {e}")
            return None
        if img is not None:
            self._icon_cache[shape_idx] = img
            if len(self._icon_cache) > _ICON_CACHE_MAX:
                self._icon_cache.popitem(last=False)
        return img

    def _configure_text_tags(self, txt: tk.Text):
        for tag_name, color in _COLOR_TAG_MAP.items():
            txt.tag_configure(f"fg_{tag_name}", foreground=color)

    def _insert_styled(self, txt: tk.Text, text: str, base_tags=()):
        color = None
        for part in _TAG_SPLIT_PATTERN.split(text):
            if not part:
                continue
            low = part.lower()
            if low.startswith("<c:") and low.endswith(">"):
                color = part[3:-1].upper()
                continue
            if low == "<n>":
                color = None
                continue
            tags = tuple(base_tags)
            if color in _COLOR_TAG_MAP:
                tags = tags + (f"fg_{color}",)
            if tags:
                txt.insert("end", part, tags)
            else:
                txt.insert("end", part)

    def _show_card(self, record: _TooltipRecord, display_name: str, blocks: list):
        self.hide()
        root = self._root
        screen_w = root.winfo_screenwidth()
        screen_h = root.winfo_screenheight()
        card_w = min(_CARD_WIDTH, max(240, screen_w - 24))
        inner_w = card_w - 2 - 24  # 外枠1px*2 + 左右パディング12px*2

        win = tk.Toplevel(root)
        win.withdraw()
        # 本体ウィンドウと同名にすると単一インスタンスの前面化が誤検出するため別名にする
        win.title("RSC_ItemTooltip")
        win.overrideredirect(True)
        win.configure(bg=_CARD_BORDER)
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass

        outer = tk.Frame(win, bg=_CARD_BORDER, padx=1, pady=1)
        outer.pack(fill="both", expand=True)
        inner = tk.Frame(outer, bg=_CARD_BG, padx=12, pady=10)
        inner.pack(fill="both", expand=True)

        header = tk.Frame(inner, bg=_CARD_BG)
        header.pack(fill="x")
        icon = self._get_icon(record.image_shape)
        if icon is not None:
            icon_label = tk.Label(header, image=icon, bg=_CARD_BG, bd=0, highlightthickness=0)
            icon_label.image = icon
            icon_label.pack(side="left", anchor="n", padx=(0, 8))
            title_wrap = inner_w - _ICON_SIZE - 8
        else:
            title_wrap = inner_w
        title_label = tk.Label(
            header, text=display_name, bg=_CARD_BG, fg=_TITLE_FG,
            font=self._title_font, anchor="w", justify="left",
            wraplength=max(80, title_wrap), bd=0, highlightthickness=0,
        )
        title_label.pack(side="left", anchor="w", fill="x", expand=True)

        divider = tk.Frame(inner, bg=_CARD_DIVIDER, height=1)
        divider.pack(fill="x", pady=(7, 6))

        holder = tk.Frame(inner, bg=_CARD_BG, width=inner_w, height=10)
        holder.pack_propagate(False)
        holder.pack(fill="x")

        line_h = int(self._body_font.metrics("linespace"))
        txt = tk.Text(
            holder, wrap="word", bd=0, highlightthickness=0, padx=0, pady=0,
            bg=_CARD_BG, fg=_BODY_FG, font=self._body_font, cursor="arrow",
            insertwidth=0, spacing1=0, spacing2=0, spacing3=0, undo=False,
            selectbackground=_CARD_BG, selectforeground=_BODY_FG, exportselection=False,
        )
        txt.place(x=0, y=0, width=inner_w, height=10)
        txt.tag_configure("body", foreground=_BODY_FG, font=self._body_font)
        txt.tag_configure("section", foreground=_SECTION_FG, font=self._section_font)
        txt.tag_configure("ellipsis", foreground=_ELLIPSIS_FG, font=self._body_font)
        self._configure_text_tags(txt)

        # 本文を挿入し、ブロックの文字範囲を記録する（打ち切り時に末尾から削るため）
        txt.configure(state="normal")
        spans = []
        for i, (kind, text) in enumerate(blocks):
            if i > 0:
                txt.insert("end", "\n")
                if kind == "section":
                    txt.insert("end", "\n")
            start = txt.index("end-1c")
            if kind == "section":
                txt.insert("end", text, ("section",))
            else:
                self._insert_styled(txt, text, ("body",))
            end = txt.index("end-1c")
            spans.append((start, end, kind, i))
        txt.configure(state="disabled")
        win.update_idletasks()

        def display_lines() -> int:
            try:
                # end-1c は最終表示行を含まないため end まで数える
                val = txt.count("1.0", "end", "displaylines")
                if isinstance(val, (tuple, list)):
                    val = val[0] if val else 1
                return max(1, int(val or 1))
            except tk.TclError:
                return 1

        header_h = max(_ICON_SIZE if icon is not None else 0, header.winfo_reqheight())
        fixed_h = 2 + 20 + header_h + 14  # 外枠 + inner上下パディング + ヘッダ + 区切り線と余白
        max_card_h = max(220, screen_h - 2 * _SCREEN_MARGIN)
        max_lines = max(3, (max_card_h - fixed_h - 4) // line_h)

        dl = display_lines()
        if dl > max_lines:
            # 末尾のブロックから削り、セクション見出しだけが残らないようにする
            txt.configure(state="normal")
            while spans and dl > max_lines - 1:
                start, end, kind, idx = spans.pop()
                prev_end = spans[-1][1] if spans else "1.0"
                txt.delete(prev_end, end)
                if spans and spans[-1][2] == "section":
                    _s, _e, _k, _i = spans.pop()
                    prev_end2 = spans[-1][1] if spans else "1.0"
                    txt.delete(prev_end2, _e)
                txt.configure(state="disabled")
                txt.update_idletasks()
                dl = display_lines()
                txt.configure(state="normal")
            txt.insert("end", "\n…", ("ellipsis",))
            txt.configure(state="disabled")
            txt.update_idletasks()
            dl = display_lines()
            while dl > max_lines and spans:
                txt.configure(state="normal")
                _start, _end, _kind, _idx = spans.pop()
                prev_end = spans[-1][1] if spans else "1.0"
                # 末尾の省略記号行も入れ直す
                txt.delete(prev_end, "end-1c")
                if spans and spans[-1][2] == "section":
                    _s, _e, _k, _i = spans.pop()
                    prev_end2 = spans[-1][1] if spans else "1.0"
                    txt.delete(prev_end2, "end-1c")
                txt.insert("end", "\n…", ("ellipsis",))
                txt.configure(state="disabled")
                txt.update_idletasks()
                dl = display_lines()

        lines_count = max(1, dl)
        body_h = lines_count * line_h + 2
        holder.configure(height=body_h)
        try:
            txt.place_configure(x=0, y=0, width=inner_w, height=body_h)
        except tk.TclError:
            pass
        win.update_idletasks()
        total_h = fixed_h + body_h

        cursor_x, cursor_y = self._cursor_xy
        x = cursor_x + 18
        if x + card_w > screen_w - 8:
            x = cursor_x - card_w - 18
        x = max(8, min(x, screen_w - card_w - 8))
        y = cursor_y + 18
        if y + total_h > screen_h - 48:
            y = screen_h - 48 - total_h
        y = max(8, y)
        win.geometry(f"{card_w}x{total_h}+{x}+{y}")
        self._tooltip_win = win
        try:
            win.deiconify()
            win.lift()
        except tk.TclError:
            self._tooltip_win = None
            try:
                win.destroy()
            except tk.TclError:
                pass

    # ── 破棄 ──
    def _on_root_destroy(self, event):
        if event.widget is self._root:
            self._destroyed = True
            self._ready = False
            if self._poll_after_id is not None:
                try:
                    self._root.after_cancel(self._poll_after_id)
                except Exception:
                    pass
                self._poll_after_id = None
            self._hover_after_id = None
            self._tooltip_win = None


def attach_item_tooltip(root, tree, *, settings, block_items, names_map, on_error=None):
    """DC設定一覧へホバー説明カードを取り付ける（バックグラウンドで読み込み開始）。"""
    return ItemTooltipController(
        root, tree, settings=settings, block_items=block_items,
        names_map=names_map, on_error=on_error,
    )
