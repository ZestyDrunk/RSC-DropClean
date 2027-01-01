# item_dat_loader.py
# --------------------------------------------------------------------------
# item_dat_loader.cpp の Python 移植。
# item.dat を復号し、ファイル内出現順(ID重複があっても上書きしない)で
# アイテム一覧を取得する。DC.dat のバイト配列インデックスはこの出現順に対応する。
#
# レジストリパスは Red Stone for Community (RSC) 固有のもの:
#   HKEY_CURRENT_USER\Software\L&K Logic Korea\Red Stone for Community
#   値名 "Path" (例: C:\Program Files (x86)\Community\Red Stone)
#   -> <Path>\Data\Scenario\Red Stone\item.dat
# --------------------------------------------------------------------------

import os
import re
import struct
from dataclasses import dataclass
from typing import List, Optional

from packet_crypt import generate_scenario_decode_key, decode_scenario_buffer

# 1アイテムあたりのレコードサイズ(実測値)
ITEM_BASE_INFO_SIZE = 426

# item.dat 内の各フィールドオフセット
_OFF_ID = 0
_OFF_NAME = 4
_NAME_LEN = 0x40  # 64バイト
_OFF_TYPE = 76
_OFF_BASE_PRICE = 96
_OFF_REQUIRED_LEVEL = 120   # WORD
_OFF_DROP_LEVEL = 148       # WORD
_OFF_UNIQUE_DATA = 198      # 6枠×18B。先頭WORD m_wEffect != 0xFFFF でユニークオプションあり
_OFF_EFFECTS = 0x9E         # 4枠×10B。先頭WORDがEffectID（0xFFFFで終端）
_OFF_ATTR = 308             # DWORD: bit24=isDXItem, bit26=isExtraItem
_OFF_FLAGS2 = 340           # DWORD: bit7=m_bf1IsUltimate

# クライアント c_aItemEquipPlace で装備扱いになる種別
# （後発の58:双剣, 59:ほうき, 60:ダークコア、2027/1/1追加の63:銃, 64:魔弾石,
#   65:錬金石, 66:触媒石, 67:アンカー, 68:ラム酒, 69:大砲, 70:エネルギーチャージャーを含む）
EQUIP_TYPE_IDS = frozenset(range(0, 34)) | frozenset({54, 55, 56, 58, 59, 60, 63, 64, 65, 66, 67, 68, 69, 70})

_REG_KEY_PATH = r"Software\L&K Logic Korea\Red Stone for Community"
_REG_VALUE_NAMES = ("Path", "path", "Excute Folder")

_COLOR_TAG_PATTERN = re.compile(r"<c:[^>]+>|<n>")


@dataclass
class ItemInfo:
    id: int
    name: str
    type: int
    base_price: int
    required_level: int = 0
    drop_level: int = 0
    is_unique: bool = False
    is_dx: bool = False
    is_ult: bool = False
    effect_ids: tuple = ()


def strip_color_tags(text: str) -> str:
    """<c:xxx> と <n> タグを除去する。"""
    return _COLOR_TAG_PATTERN.sub("", text)


def read_null_terminated_sjis(buf: bytes) -> str:
    """null終端のShift_JIS(cp932)バイト列を文字列に変換する。"""
    null_idx = buf.find(b"\x00")
    if null_idx >= 0:
        buf = buf[:null_idx]
    if not buf:
        return ""
    return buf.decode("cp932", errors="ignore")


def get_redstone_path_from_registry() -> Optional[str]:
    """RSC(Red Stone for Community)のインストールパスをレジストリから取得する。"""
    try:
        import winreg
    except ImportError:
        # Windows以外の環境(開発・テスト用)ではレジストリを読めないためNoneを返す
        return None

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REG_KEY_PATH) as key:
            for value_name in _REG_VALUE_NAMES:
                try:
                    value, _ = winreg.QueryValueEx(key, value_name)
                    if value:
                        return value
                except FileNotFoundError:
                    continue
    except FileNotFoundError:
        return None
    except OSError:
        return None
    return None


def get_item_dat_path_from_registry() -> Optional[str]:
    base = get_redstone_path_from_registry()
    if not base:
        return None
    path = os.path.join(base, "Data", "Scenario", "Red Stone", "item.dat")
    return path if os.path.isfile(path) else None


def resolve_item_dat_path(override: Optional[str] = None) -> Optional[str]:
    """
    item.dat の実パスを解決する。
    override が指定されている場合:
      - item.dat への直接パスならそのまま使う
      - フォルダパスなら <override>\\Data\\Scenario\\Red Stone\\item.dat を試す
    override が無効/未指定ならレジストリから自動検出する。
    """
    if override:
        if os.path.isfile(override) and os.path.basename(override).lower() == "item.dat":
            return override
        if os.path.isdir(override):
            candidate = os.path.join(override, "Data", "Scenario", "Red Stone", "item.dat")
            if os.path.isfile(candidate):
                return candidate

    return get_item_dat_path_from_registry()


def _parse_item_record(dec_items: bytes, index: int) -> Optional[ItemInfo]:
    off = index * ITEM_BASE_INFO_SIZE
    if off + 4 > len(dec_items):
        return None

    item_id = struct.unpack_from("<i", dec_items, off)[0]

    name = f"serial+{index}"
    if off + _OFF_NAME + _NAME_LEN <= len(dec_items):
        raw_name = read_null_terminated_sjis(dec_items[off + _OFF_NAME: off + _OFF_NAME + _NAME_LEN])
        raw_name = strip_color_tags(raw_name)
        if raw_name:
            name = raw_name

    type_val = -1
    if off + _OFF_TYPE + 2 <= len(dec_items):
        type_val = struct.unpack_from("<H", dec_items, off + _OFF_TYPE)[0]

    base_price = 0
    if off + _OFF_BASE_PRICE + 4 <= len(dec_items):
        base_price = struct.unpack_from("<i", dec_items, off + _OFF_BASE_PRICE)[0]

    required_level = 0
    drop_level = 0
    is_unique = False
    is_dx = False
    is_ult = False
    effect_ids = ()
    if off + ITEM_BASE_INFO_SIZE <= len(dec_items):
        required_level = struct.unpack_from("<H", dec_items, off + _OFF_REQUIRED_LEVEL)[0]
        drop_level = struct.unpack_from("<H", dec_items, off + _OFF_DROP_LEVEL)[0]
        attr = struct.unpack_from("<I", dec_items, off + _OFF_ATTR)[0]
        flags2 = struct.unpack_from("<I", dec_items, off + _OFF_FLAGS2)[0]
        unique_effect0 = struct.unpack_from("<H", dec_items, off + _OFF_UNIQUE_DATA)[0]
        is_extra = bool((attr >> 26) & 1)
        is_unique = (type_val in EQUIP_TYPE_IDS and not is_extra and unique_effect0 != 0xFFFF)
        is_dx = bool((attr >> 24) & 1)
        is_ult = bool((flags2 >> 7) & 1)
        effs = []
        for j in range(4):
            eff = struct.unpack_from("<H", dec_items, off + _OFF_EFFECTS + j * 10)[0]
            if eff != 0xFFFF:
                effs.append(eff)
        effect_ids = tuple(effs)

    return ItemInfo(
        id=item_id,
        name=name,
        type=type_val,
        base_price=base_price,
        required_level=required_level,
        drop_level=drop_level,
        is_unique=is_unique,
        is_dx=is_dx,
        is_ult=is_ult,
        effect_ids=effect_ids,
    )


def load_all_blocks_ordered(path: str) -> List[ItemInfo]:
    """
    item.dat を復号し、ファイル内出現順(重複IDも含む)のアイテム一覧を返す。
    C++版 ItemDatLoader::GetAllBlocksOrdered() と同一ロジック。
    """
    with open(path, "rb") as f:
        data = f.read()

    if len(data) < 12:
        return []

    raw_key = struct.unpack_from("<i", data, 0)[0]
    key = generate_scenario_decode_key(raw_key)

    dec_header = decode_scenario_buffer(data[4:12], key)
    lib_item_length = struct.unpack_from("<i", dec_header, 0)[0]

    lib_items_bytes = lib_item_length * ITEM_BASE_INFO_SIZE
    available = len(data) - 12
    read_size = min(lib_items_bytes, max(0, available))
    if read_size <= 0:
        return []

    dec_items = decode_scenario_buffer(data[12:12 + read_size], key)
    rec_count = len(dec_items) // ITEM_BASE_INFO_SIZE

    result: List[ItemInfo] = []
    for i in range(rec_count):
        item = _parse_item_record(dec_items, i)
        if item is None:
            break
        result.append(item)

    return result


class ItemDatLoader:
    """item.datの解決・読み込み・キャッシュを行うクラス。"""

    def __init__(self, path_override: Optional[str] = None):
        self.path_override = path_override
        self._cached_path: Optional[str] = None
        self._cached_items: Optional[List[ItemInfo]] = None

    def resolve_path(self) -> Optional[str]:
        return resolve_item_dat_path(self.path_override)

    def get_all_blocks_ordered(self, force_reload: bool = False) -> List[ItemInfo]:
        path = self.resolve_path()
        if not path or not os.path.isfile(path):
            raise FileNotFoundError(
                "item.dat が見つかりません。RSCのインストールパスを確認するか、"
                "設定で item.dat の場所を指定してください。"
            )

        if not force_reload and self._cached_items is not None and self._cached_path == path:
            return self._cached_items

        items = load_all_blocks_ordered(path)
        self._cached_path = path
        self._cached_items = items
        return items


def resolve_redstone_base_dir(item_loader: "ItemDatLoader") -> Optional[str]:
    """
    item.dat のパスから4階層戻ってRedStoneのインストールベースフォルダを推測する。
    例: C:\\...\\Red Stone\\Data\\Scenario\\Red Stone\\item.dat -> C:\\...\\Red Stone
    取得できなければレジストリから直接取得する。
    """
    item_dat_path = item_loader.resolve_path()
    base_dir = None
    if item_dat_path:
        base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(item_dat_path))))
    if not base_dir:
        base_dir = get_redstone_path_from_registry()
    return base_dir


def load_special_item_names(base_dir: Optional[str], lang: str) -> dict:
    """
    lang/jp または lang/en の special_itemNames.lua から id -> 表示名 の辞書を読み込む。
    ファイルが無い/壊れている場合は空(または読めた分だけ)の辞書を返す。
    """
    names_map: dict = {}
    if not base_dir:
        return names_map

    lang_folder = "en" if lang == "en" else "jp"
    lua_path = os.path.join(base_dir, "lang", lang_folder, "special_itemNames.lua")
    if not os.path.isfile(lua_path):
        return names_map

    try:
        try:
            with open(lua_path, "r", encoding="utf-8") as f:
                content = f.read()
        except UnicodeDecodeError:
            with open(lua_path, "r", encoding="cp932") as f:
                content = f.read()

        pattern = re.compile(r'\[(\d+)\]\s*=\s*"([^"]+)"')
        for match in pattern.finditer(content):
            names_map[int(match.group(1))] = match.group(2)
    except OSError:
        pass

    return names_map


def load_special_prefix_names(base_dir: Optional[str], lang: str) -> dict:
    """
    lang/jp または lang/en の special_prefixNames.lua から
    prefix ID -> 表示名(first) の辞書を読み込む。
    例: [3] = { first = "powerful", second = "power and"}  ->  {3: "powerful"}
    ファイルが無い/壊れている場合は空(または読めた分だけ)の辞書を返す。
    """
    prefix_map: dict = {}
    if not base_dir:
        return prefix_map

    lang_folder = "en" if lang == "en" else "jp"
    lua_path = os.path.join(base_dir, "lang", lang_folder, "special_prefixNames.lua")
    if not os.path.isfile(lua_path):
        return prefix_map

    try:
        raw = open(lua_path, "rb").read()
        try:
            content = raw.decode("utf-8")
        except UnicodeDecodeError:
            content = raw.decode("cp932", errors="ignore")

        pattern = re.compile(r'\[(\d+)\]\s*=\s*\{\s*first\s*=\s*"([^"]*)"')
        for match in pattern.finditer(content):
            prefix_map[int(match.group(1))] = match.group(2)
    except OSError:
        pass

    return prefix_map


# item.dat の prefix(オプション)定義セクションのレイアウト。
# バージョン3(RSC現行): itemレコード426B、prefixレコード160B、first名は+16から20B(CP932)
# バージョン5(UTF-8移行版): itemレコード550B、prefixレコード160B、first名は+16から28B(UTF-8)
# それ以外のバージョン/壊れたファイルでは空辞書を返す。
_ITEM_PREFIX_RECORD_SIZE = 160
_ITEM_PREFIX_NAME_OFFSET = 16
_ITEM_PREFIX_LAYOUTS = {
    3: (426, 20, "cp932"),
    4: (550, 28, "utf-8"),
    5: (550, 28, "utf-8"),
}
_ITEM_TRAILER_MAGIC = 0x12345678


def load_item_prefix_names(item_dat_path: Optional[str]) -> dict:
    """
    item.dat の prefixセクションから serial(prefix ID) -> first名 の辞書を読み込む。

    special_prefixNames.lua に無いID(例: 639以降の新規オプション)のフォールバック用。
    luaが更新されていない場合でも、item.dat本体には全prefixの英語名が入っている。
    読み込めない/レイアウト不一致の場合は空辞書を返す。
    """
    prefix_map: dict = {}
    if not item_dat_path or not os.path.isfile(item_dat_path):
        return prefix_map

    try:
        with open(item_dat_path, "rb") as f:
            data = f.read()
    except OSError:
        return prefix_map

    if len(data) < 20:
        return prefix_map

    try:
        trailer_magic = struct.unpack_from("<I", data, len(data) - 8)[0]
        version = struct.unpack_from("<i", data, len(data) - 4)[0]
        if trailer_magic != _ITEM_TRAILER_MAGIC:
            return prefix_map
        layout = _ITEM_PREFIX_LAYOUTS.get(version)
        if layout is None:
            return prefix_map
        item_record_size, prefix_name_size, name_encoding = layout

        nation = struct.unpack_from("<i", data, 0)[0]
        key = generate_scenario_decode_key(nation)
        item_count = struct.unpack_from("<i", decode_scenario_buffer(data[4:8], key), 0)[0]
        if item_count < 0:
            return prefix_map

        pos = 12 + item_count * item_record_size
        if pos + 4 > len(data) - 8:
            return prefix_map
        prefix_count = struct.unpack_from("<i", decode_scenario_buffer(data[pos:pos + 4], key), 0)[0]
        pos += 4
        if prefix_count <= 0 or pos + prefix_count * _ITEM_PREFIX_RECORD_SIZE > len(data) - 8:
            return prefix_map

        for _ in range(prefix_count):
            # prefixレコードは1件ごとにXOR位相が先頭へ戻る(160Bは71の倍数ではない)ため
            # 1件ずつ個別に復号する。
            rec = decode_scenario_buffer(data[pos:pos + _ITEM_PREFIX_RECORD_SIZE], key)
            pos += _ITEM_PREFIX_RECORD_SIZE
            serial = struct.unpack_from("<H", rec, 0)[0]
            raw_name = rec[_ITEM_PREFIX_NAME_OFFSET:_ITEM_PREFIX_NAME_OFFSET + prefix_name_size]
            null_idx = raw_name.find(b"\x00")
            if null_idx >= 0:
                raw_name = raw_name[:null_idx]
            if not raw_name:
                continue
            name = strip_color_tags(raw_name.decode(name_encoding, errors="ignore")).strip()
            if name:
                prefix_map[serial] = name
    except (struct.error, ValueError):
        return {}

    return prefix_map
