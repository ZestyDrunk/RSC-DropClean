# app_settings.py
# --------------------------------------------------------------------------
# ツール共通の設定(settings.json)の読み書き。
# GUI側で選択中プロファイル名や、item.datの場所の手動指定を保存する。(使わないけど念のため)
# --------------------------------------------------------------------------

import json
import os
from typing import Optional

from paths_common import get_base_dir


class AppSettings:
    def __init__(self, base_dir: str = None):
        self.base_dir = base_dir or get_base_dir()
        self.path = os.path.join(self.base_dir, "settings.json")

        # デフォルト値
        self.dc_profile: str = ""
        self.red_stone_dat_path: str = ""  # 手動指定(フォルダ or item.dat直接パス)。空ならレジストリ自動検出
        self.window_x: Optional[int] = None  # 本体ウィンドウの最後の位置(閉じた時点)
        self.window_y: Optional[int] = None
        self.language: str = ""  # "ja" / "en"。空文字は未選択(初回起動時にダイアログで選ばせる)
        self.theme: str = "light"  # "light" / "dark"

        self.load()

    def load(self) -> None:
        if not os.path.isfile(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.dc_profile = data.get("dc_profile", self.dc_profile)
            self.red_stone_dat_path = data.get("red_stone_dat_path", self.red_stone_dat_path)
            self.window_x = data.get("window_x", self.window_x)
            self.window_y = data.get("window_y", self.window_y)
            self.language = data.get("language", self.language)
            theme = data.get("theme", self.theme)
            self.theme = theme if theme in ("light", "dark") else "light"
        except (OSError, json.JSONDecodeError):
            # 壊れている場合はデフォルト値のまま続行
            pass

    def save(self) -> None:
        data = {
            "dc_profile": self.dc_profile,
            "red_stone_dat_path": self.red_stone_dat_path,
            "window_x": self.window_x,
            "window_y": self.window_y,
            "language": self.language,
            "theme": self.theme,
        }
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except OSError:
            pass
