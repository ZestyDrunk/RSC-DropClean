# paths_common.py
# --------------------------------------------------------------------------
# 全スクリプト共通のベースディレクトリ(このツール一式を置いたフォルダ)を
# 取得するための小さなヘルパー。
# --------------------------------------------------------------------------

import os

import sys

def get_base_dir() -> str:

    """ツール一式が置かれているフォルダを返す。"""

    if getattr(sys, "frozen", False):

        # PyInstaller(EXE化)時

        return os.path.dirname(sys.executable)

    # 通常の .py 実行時

    return os.path.dirname(os.path.abspath(__file__))
