# dc_manager.py
# --------------------------------------------------------------------------
# dc_manager.cpp の Python 移植。
#
# 元のC++版は「ゲームクライアントと同じフォルダのDC.dat」を対象にしていたが、
# 今回は外部ツールとして完結させるため、以下の2階層で管理する:
#
#   DropCleanTool/
#   ├── DC.dat                 <- エンジン(常駐本体)が読む「現在有効」なDC.dat
#   └── DC/
#       └── <プロファイル名>/
#           └── DC.dat         <- プロファイルごとの保存用
#
# プロファイルに書き込むたびに、同じ内容を同階層のDC.dat(現在有効ファイル)にも
# 同時書き込みして同期する。時間もないので元と同じ構造を維持。
# --------------------------------------------------------------------------

import os
import shutil
from typing import List, Optional

from paths_common import get_base_dir

MAX_PROFILES = 10
# プロファイルフォルダ名は言語設定に依存させない（日本語/英語どちらの環境でも同じ名前にする）
DEFAULT_PROFILE_NAME = "Default"


class DCManager:
    def __init__(self, base_dir: Optional[str] = None):
        self.base_dir = base_dir or get_base_dir()
        self.dc_root = os.path.join(self.base_dir, "DC")
        # エンジンが読む「現在有効」なDC.dat (このツール一式と同階層)
        self.active_dc_path = os.path.join(self.base_dir, "DC.dat")

    def ensure_dc_root_exists(self) -> None:
        os.makedirs(self.dc_root, exist_ok=True)

    def get_profiles(self) -> List[str]:
        """DC.datを持つプロファイルフォルダ名の一覧を返す。"""
        result: List[str] = []
        if not os.path.isdir(self.dc_root):
            return result
        for entry in sorted(os.listdir(self.dc_root)):
            profile_dir = os.path.join(self.dc_root, entry)
            if os.path.isdir(profile_dir) and os.path.isfile(os.path.join(profile_dir, "DC.dat")):
                result.append(entry)
        return result

    def get_profile_dat_path(self, profile_name: str) -> str:
        return os.path.join(self.dc_root, profile_name, "DC.dat")

    def resolve_profile(self, preferred: Optional[str] = None) -> Optional[str]:
        """
        「現在有効とみなすべきプロファイル名」を1つ決定する。
        - preferred (settings.json の dc_profile 等) が実在すればそれを返す
        - 実在しない/未指定ならプロファイル一覧の先頭を返す
        - プロファイルが1つも無ければ None を返す
        本体側(EngineCore)と設定画面側(DCSettingApp)の両方で選択ロジックが
        ズレないよう、この判定はここに一本化する。
        """
        profiles = self.get_profiles()
        if not profiles:
            return None
        if preferred and preferred in profiles:
            return preferred
        return profiles[0]

    def read_dc_bytes(self, profile_name: str) -> bytes:
        path = self.get_profile_dat_path(profile_name)
        if not os.path.isfile(path):
            return b""
        with open(path, "rb") as f:
            return f.read()

    def write_dc_bytes(self, profile_name: str, data: bytes) -> None:
        """
        プロファイルフォルダに書き込むと同時に、同階層の「現在有効」DC.datにも
        同じ内容を書き込んで同期する。
        """
        profile_dir = os.path.join(self.dc_root, profile_name)
        os.makedirs(profile_dir, exist_ok=True)
        profile_path = os.path.join(profile_dir, "DC.dat")

        with open(profile_path, "wb") as f:
            f.write(data)

        # 同階層(エンジンが読む場所)へも同期書き込み
        with open(self.active_dc_path, "wb") as f:
            f.write(data)

    def sync_active_from_profile(self, profile_name: str) -> None:
        """既存プロファイルの内容をそのまま「現在有効」DC.datへコピーする(切替時用)。"""
        data = self.read_dc_bytes(profile_name)
        with open(self.active_dc_path, "wb") as f:
            f.write(data)

    def create_profile_from_existing(self, new_profile_name: str, source_profile_name: Optional[str],
                                      default_size: int = 0) -> bool:
        """
        既存プロファイルから複製して新規プロファイルを作成する。
        source_profile_name が None、または該当ファイルが無い場合は
        default_size バイトのゼロ埋めデータで新規作成する。
        """
        profiles = self.get_profiles()
        if len(profiles) >= MAX_PROFILES:
            return False

        dst_dir = os.path.join(self.dc_root, new_profile_name)
        os.makedirs(dst_dir, exist_ok=True)
        dst_path = os.path.join(dst_dir, "DC.dat")

        src_path = self.get_profile_dat_path(source_profile_name) if source_profile_name else None
        try:
            if src_path and os.path.isfile(src_path):
                shutil.copyfile(src_path, dst_path)
            else:
                with open(dst_path, "wb") as f:
                    f.write(bytes(default_size))
            return True
        except OSError:
            return False

    def load_or_create_default(self, item_count: int) -> str:
        """
        プロファイルが1つも無い場合、常に DEFAULT_PROFILE_NAME ("Default") で
        ゼロ埋めの DC.dat(item_count バイト)を作成して返す。
        既にあれば先頭のものを返す。
        """
        self.ensure_dc_root_exists()
        profiles = self.get_profiles()
        if profiles:
            return profiles[0]

        default_name = DEFAULT_PROFILE_NAME
        original_dir = os.path.join(self.dc_root, default_name)
        os.makedirs(original_dir, exist_ok=True)
        original_path = os.path.join(original_dir, "DC.dat")
        with open(original_path, "wb") as f:
            f.write(bytes(item_count))

        self.sync_active_from_profile(default_name)
        return default_name
