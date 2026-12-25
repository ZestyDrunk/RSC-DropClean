# drop_clean_engine.py
# --------------------------------------------------------------------------
# ドロップクリーン 書き換え担当本体(GUI版)。
#
# 以前は "Red Stone.exe" を自動探索してPIDを自動確定する常駐方式だったが、
# 複数プロセスが同時に起動しているとき意図しない方を勝手に掴んでしまう
# 危険があるため、GUIでプロセス一覧から手動選択し、「開始」ボタンを押した
# ときだけそのPIDにアタッチする方式に変更した。
#
# 方針:
#   - プロセス一覧は「更新」ボタンを押したときだけ再スキャンする(自動更新しない)
#   - 「開始」で選択中PIDにアタッチし、シグネチャを1回だけスキャンして
#     データ開始アドレスを確定。以降はそのPIDの生存確認のみ行う
#     (PIDが生きている限りシグネチャ再スキャンは不要)
#   - 選択したPIDが終了したら「監視停止」扱いにするだけで、
#     別プロセスへ自動的に乗り換えることは絶対にしない
#     (乗り換えたい場合はユーザーが一覧を更新して再度手動選択する)
#   - アタッチ中は、同階層の DC.dat の更新(mtime変化)を検知して
#     都度「非表示対象アイテムIDセット」を再計算する
#   - 書き換えループはUIをブロックしないよう別スレッドで実行する
#
# シグネチャ・スロット構造はプライベートサーバー固有の値であり、
# 環境が変われば以下の定数を差し替える必要がある。
# --------------------------------------------------------------------------

import sys

# PyInstallerを --windowed(--noconsole)でビルドした場合、コンソールが無いため
# sys.stdout / sys.stderr が None になる。この状態で print() やライブラリ内部の
# トレースバック出力が走ると AttributeError で落ちるため、起動直後に
# 書き込み先をダミー(os.devnull)へ差し替えておく。
if sys.stdout is None or sys.stderr is None:
    import os
    _devnull = open(os.devnull, "w")
    if sys.stdout is None:
        sys.stdout = _devnull
    if sys.stderr is None:
        sys.stderr = _devnull

import ctypes
from ctypes import wintypes
import hashlib
import json
import os
import queue
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox
from typing import List, Optional
import urllib.request

import psutil
import pymem
import pymem.pattern
import pymem.process

import i18n
from app_settings import AppSettings
from item_dat_loader import (
    ItemDatLoader,
    resolve_redstone_base_dir,
    load_special_item_names,
    load_special_prefix_names,
)
from dc_manager import DCManager
from dc_setting_gui import DCSettingApp
from paths_common import get_base_dir

# アプリのバージョン。GitHub Release のタグ(vX.Y.Z)と一致させること。
APP_VERSION = "1.0.4"

# ── アプリ内アップデート (GitHub Releases) ──
# 起動後にバックグラウンドで releases/latest を確認し、新版があれば
# ダイアログで確認 → DropClean.update に直接DL → 検証 → 実行中EXEを
# DropClean.old.exe にrename → .update を DropClean.exe にrename → 新EXE起動。
# 通常のバックアップ名は固定(.update / .old.exe)。.old.exe がロックされている
# 場合のみ DropClean.old.<pid>.exe に退避し、新EXE起動後に自動削除する。
UPDATE_API_URL = "https://api.github.com/repos/ZestyDrunk/RSC-DropClean/releases/latest"
UPDATE_ASSET_NAME = "DropClean.exe"
UPDATE_CHECKSUM_ASSET_NAME = "DropClean.exe.sha256"
UPDATE_FILE_NAME = "DropClean.update"
UPDATE_PART_FILE_NAME = "DropClean.update.part"
UPDATE_OLD_FILE_NAME = "DropClean.old.exe"
UPDATE_HTTP_TIMEOUT = 6
UPDATE_USER_AGENT = f"RSC-DropClean/{APP_VERSION}"

# 更新時に旧プロセスへ引き継ぐ情報（新EXE起動後の後片付け用）
UPDATE_ENV_OLD_PID = "RSC_DROPCLEAN_UPDATE_OLD_PID"
UPDATE_ENV_OLD_BOOTLOADER_PID = "RSC_DROPCLEAN_UPDATE_OLD_BOOTLOADER_PID"
UPDATE_ENV_OLD_MEI = "RSC_DROPCLEAN_UPDATE_OLD_MEI"


class UpdateCancelled(Exception):
    """ダウンロードのキャンセル。"""


def _parse_version(v: str):
    """'v1.2.3' -> (1, 2, 3)。数値として解釈できない場合は None。"""
    if not v:
        return None
    s = v.strip()
    if s[:1] in ("v", "V"):
        s = s[1:]
    try:
        return tuple(int(p) for p in s.split("."))
    except ValueError:
        return None


def fetch_latest_update(timeout: int = UPDATE_HTTP_TIMEOUT):
    """
    GitHub Releases の latest を確認し、現在の APP_VERSION より新しければ
    更新情報の dict を返す。同じ以下・取得失敗・アセットなしは None。
    """
    cur = _parse_version(APP_VERSION)
    if cur is None:
        return None
    req = urllib.request.Request(
        UPDATE_API_URL,
        headers={"User-Agent": UPDATE_USER_AGENT, "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if data.get("draft") or data.get("prerelease"):
        return None
    tag = data.get("tag_name") or ""
    new = _parse_version(tag)
    if new is None or new <= cur:
        return None
    assets = data.get("assets") or []
    exe_asset = next((a for a in assets if a.get("name") == UPDATE_ASSET_NAME), None)
    if not exe_asset or not exe_asset.get("browser_download_url"):
        return None
    sum_asset = next((a for a in assets if a.get("name") == UPDATE_CHECKSUM_ASSET_NAME), None)
    digest = exe_asset.get("digest")
    sha256 = None
    if isinstance(digest, str) and digest.lower().startswith("sha256:"):
        sha256 = digest.split(":", 1)[1].strip().lower()
    return {
        "version": tag,
        "notes": data.get("body") or "",
        "asset_url": exe_asset["browser_download_url"],
        "size": int(exe_asset.get("size") or 0),
        "sha256": sha256,
        "checksum_url": sum_asset.get("browser_download_url") if sum_asset else None,
    }


def _rename_with_retry(src: str, dst: str, attempts: int = 10, delay: float = 0.2) -> bool:
    """実行中EXEのrename等、AV/同期による一時ロックに備えてリトライする。"""
    for _ in range(attempts):
        try:
            os.replace(src, dst)
            return True
        except OSError:
            time.sleep(delay)
    return False


def _clean_release_notes(notes: str) -> str:
    """
    更新ダイアログ用にGitHub Release本文を整形する。
    - Markdownの ** を除去
    - GitHub自動生成の "Full Changelog: ..." 行（および次行のURL）を除外
    """
    lines = []
    skip_url_line = False
    for line in (notes or "").replace("**", "").splitlines():
        text = line.rstrip()
        low = text.lower()
        if "full changelog" in low:
            skip_url_line = "http" not in low
            continue
        if skip_url_line:
            skip_url_line = False
            if low.strip().startswith("http"):
                continue
        lines.append(text)
    out = "\n".join(lines).strip()
    return re.sub(r"\n{3,}", "\n\n", out)


def _old_backup_files(base_dir: str):
    """アプリフォルダ内の更新バックアップ(.old.exe / .old.<pid>.exe)一覧。"""
    try:
        names = os.listdir(base_dir)
    except OSError:
        return []
    result = []
    for name in names:
        low = name.lower()
        if low == UPDATE_OLD_FILE_NAME.lower() or (
            low.startswith("dropclean.old.") and low.endswith(".exe")
        ):
            p = os.path.join(base_dir, name)
            if os.path.isfile(p):
                result.append(p)
    result.sort(key=lambda p: (
        os.path.basename(p).lower() != UPDATE_OLD_FILE_NAME.lower(),
        p.lower(),
    ))
    return result


def _remove_old_backup_files(base_dir: str):
    """削除できたバックアップを消し、ロック等で残ったファイル一覧を返す。"""
    remaining = []
    for p in _old_backup_files(base_dir):
        try:
            os.remove(p)
        except OSError:
            remaining.append(p)
    return remaining


def _consume_update_handoff_env() -> dict:
    """旧EXEから引き継いだ更新後片付け用の環境変数を取り出して削除する。"""
    handoff = {}
    for key in (UPDATE_ENV_OLD_PID, UPDATE_ENV_OLD_BOOTLOADER_PID, UPDATE_ENV_OLD_MEI):
        val = os.environ.pop(key, None)
        if val:
            handoff[key] = val
    return handoff


def _norm_path(path: str) -> str:
    try:
        return os.path.normcase(os.path.abspath(path))
    except Exception:
        return ""


def _terminate_process(proc, timeout: float = 2.0) -> bool:
    try:
        proc.terminate()
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        return False
    try:
        proc.wait(timeout=timeout)
        return True
    except psutil.TimeoutExpired:
        try:
            proc.kill()
            proc.wait(timeout=timeout)
            return True
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.TimeoutExpired):
            return False
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False


def _find_lingering_bootloader_pids(exe_path: str):
    """
    更新後に残ったPyInstaller onefileの親ブートローダー（一時フォルダ削除警告等で
    待機し続け、.old.exeをロックしているプロセス）を探す。
    通常の実行中インスタンス（子プロセスがいる親、または親が同じEXEの子）は除外する。
    """
    target = _norm_path(exe_path)
    skip = {os.getpid()}
    try:
        skip.add(os.getppid())
    except Exception:
        pass
    found = []
    try:
        iterator = psutil.process_iter(["pid"])
    except Exception:
        return found
    for proc in iterator:
        try:
            pid = proc.pid
            if not pid or pid in skip:
                continue
            try:
                p_exe = proc.exe()
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
                continue
            if not p_exe or _norm_path(p_exe) != target:
                continue
            # 親も同じEXE = ブートローダーの子(Python本体)なので除外
            try:
                parent = proc.parent()
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                parent = None
            if parent is not None:
                try:
                    if _norm_path(parent.exe()) == target:
                        continue
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
                    pass
            # 子が生きている = 現役のブートローダーなので除外
            try:
                if proc.children(recursive=False):
                    continue
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
            found.append(pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return found


def _kill_old_update_processes(base_dir: str, handoff: dict = None):
    """
    旧EXEの残存プロセスを終了する。
    1) 更新時に引き継いだ旧Python/旧ブートローダーPID（実行ファイルパス一致時のみ）
    2) 引き継ぎ情報が無い場合のフォールバックとして、残存ブートローダーを検出
    """
    exe_path = os.path.join(base_dir, UPDATE_ASSET_NAME)
    target = _norm_path(exe_path)
    handoff = handoff or {}
    killed = []
    seen = set()
    for key in (UPDATE_ENV_OLD_PID, UPDATE_ENV_OLD_BOOTLOADER_PID):
        try:
            pid = int(handoff.get(key) or 0)
        except (TypeError, ValueError):
            continue
        if pid <= 0 or pid in seen or pid == os.getpid():
            continue
        seen.add(pid)
        try:
            proc = psutil.Process(pid)
            try:
                if _norm_path(proc.exe()) != target:
                    continue
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
                continue
            if _terminate_process(proc):
                killed.append(pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    for pid in _find_lingering_bootloader_pids(exe_path):
        if pid in seen or pid == os.getpid():
            continue
        seen.add(pid)
        try:
            if _terminate_process(psutil.Process(pid)):
                killed.append(pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return killed


def _cleanup_old_mei(mei_path: str):
    """更新前に使っていたPyInstaller一時フォルダ(_MEI*)を安全な範囲で削除する。"""
    try:
        if not mei_path:
            return
        p = os.path.abspath(mei_path)
        temp = os.path.abspath(tempfile.gettempdir())
        if os.path.dirname(p) != temp or not os.path.basename(p).startswith("_MEI"):
            return
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
    except Exception:
        pass


def _cleanup_stale_update_files(base_dir: str, handoff: dict = None,
                                attempts: int = 5, delay: float = 0.8):
    """
    更新後の後片付け。旧バックアップ(.old*.exe)が残っていれば削除を試み、
    ロックされていれば旧プロセスを終了して再試行する。
    最後まで残った場合はそのパス一覧を返す（次回起動時に再試行される）。
    """
    handoff = dict(handoff or {})
    old_mei = handoff.get(UPDATE_ENV_OLD_MEI)
    remaining = _remove_old_backup_files(base_dir)
    for _ in range(max(1, attempts)):
        if not remaining:
            break
        _kill_old_update_processes(base_dir, handoff)
        handoff = {}
        time.sleep(delay)
        remaining = _remove_old_backup_files(base_dir)
    _cleanup_old_mei(old_mei)
    return remaining

# ════════════════════════════════════════════════════════════════════
# ドロップテーブル 1枠(52バイト)の構造
# 【2026/12/24 アプデ後時点の調査結果】
#   540版 cDroppedItem(36バイト) + RSC独自拡張16バイト = 52バイト × 1024枠
#   Ghidra解析: C:\ghidra_analysis\rsc_drop_20261224
#   ドロップパケット SG_DROPPING_ITEMS ハンドラ FUN_005b95e0 等で確認
#
#   オフセット  型     内容
#   +0x00       u16    m_wSerial      枠index (空き枠は 0xFFFF)
#   +0x02       u16    m_wBaseItem    アイテムID (空き枠は 0xFFFF)
#   +0x04       u16    m_wType        0=NORMAL,1=RARE,2=UNIQUE,3=LITTLE_GOOD,4=SUPER_UNIQUE,5=PRINCESS_WEAPON
#   +0x06       u32    m_dwCount      個数 (gold=10000, iron bullet=75 等)
#   +0x0A       i32    m_pos.x        ワールド座標 (ログ表示は /64)
#   +0x0E       i32    m_pos.y        ワールド座標 (ログ表示は /32)
#   +0x12       i32    m_rect.x1      ラベル矩形
#   +0x16       i32    m_rect.y1
#   +0x1A       i32    m_rect.x2
#   +0x1E       i32    m_rect.y2
#   +0x22       u16    m_wPixelWidth  ラベル幅 (x2-x1)
#   +0x24       u16    prefix ID 0    オプション(接頭辞)ID。0xFFFF=なし
#   +0x26       u16    prefix ID 1
#   +0x28       u16    prefix ID 2
#   +0x2A       i32    ドロップイベント該当フラグ (通常0)
#   +0x2E       u16    ドロップイベント用 (通常0)
#   +0x30       u32    ドロップイベント用 (通常0)
#   (0x34 = 52バイトで1枠終端)
#
#   空き枠52バイト: FF FF FF FF + 00*32 + FF FF FF FF FF FF + 00*10
# ════════════════════════════════════════════════════════════════════

# ── ドロップテーブル先頭の特定方法(2026/12/24 アプデ後・同日追加アプデでも確認) ──
#
# [方針] ヒープ上のデータ列(以前の SIGNATURE_HEX + 固定オフセット方式)は使わない。
#   ・起動ごとにヒープ配置やポインタ値が変わる
#   ・12/24の追加アプデではデータシグネチャのヒット位置からテーブルまでの
#     オフセットが +0x345EC → +0x346EC に変わり、検証に失敗した
#   そのため、EXE のコード(.text)内の命令パターンを走査し、命令が参照している
#   静的グローバル m_lpList(= ドロップテーブル先頭ポインタ)のアドレスを
#   実行時に読み取って逆参照する方式に変更した。
#   コードは540版由来の関数構造を元にしており、アプデで多少アドレスが動いても
#   パターン(?? ワイルドカード)で吸収できる。同日の追加アプデ後EXEでも
#   A/B/C すべてがそのままヒットし、テーブル先頭を特定できた。
#
# [グローバル変数の配置] (540版 cDen<cDroppedItem> のレイアウト)
#   [global - 0x04] = m_pList           (new で確保した配列の先頭)
#   [global + 0x00] = m_lpList          (現在の配列先頭。m_pList と同値)
#   [global + 0x04] = m_pOrderingBuffer
#   [global + 0x08] = m_iLimitCount     (1024)
#   [global + 0x0C] = m_iCount
#   [global + 0x10] = m_iRookie
#   ※ パターン内の ?? は、ASLR で変化する絶対アドレス即値(imm32)と、
#     命令配置で変化する相対ジャンプ/変位を吸収するワイルドカード。
#     ヒットした命令から imm32 を読み出し、その値を global として逆参照する。
#
# [3つのコードアンカー] どれも同じ m_lpList グローバルを参照している別関数を狙う。
#   通常は A がヒットすれば十分。A が消えても B → C の順で探す予備関係。
#   A: 複数アイテムドロップ処理 (SG_DROPPING_ITEMS 0x1137 ハンドラ)
#      cDen の空き枠へ cDroppedItem を書き込む直前の
#      `mov eax,[m_lpList]; imul ecx,ecx,0x34; add eax,ecx; cmp word [eax],-1`
#      imm32 の位置はヒット+1。Ghidra: FUN_005b95e0 付近 (旧VA 0x5B96D8)
#   B: 単体アイテムドロップ処理 (SG_DROPPING_ITEM 0x1133 ハンドラ)
#      同じ処理のレジスタ違い版 `mov eax,[m_lpList]; imul edx,edx,0x34 ...`
#      imm32 の位置はヒット+1。Ghidra: FUN_005bb2f0 内 (旧VA 0x5BB383)
#   C: cFieldItem のリセット/初期化ループ (Ghidra: FUN_0052bb10 内, 2箇所)
#      52バイト枠を 0xFFFF/0 で初期化するループの
#      `mov edx,[m_lpList]; add edx,esi; ... add esi,0x34`
#      imm32 の位置はヒット+2。旧VA 0x52BB90 / 0x52BC50
#
# 走査範囲は EXE モジュールの .text セクション内のみ(データ領域の偶然の一致で
# 誤ヒットするのを防ぐ)。ヒット時は即値→グローバル整合性(m_pList==m_lpList,
# limit==SLOT_COUNT, count<=limit)→_validate_table() の順で検証し、
# 通ったものだけを採用する。
CODE_ANCHORS = [
    # (説明, バイトパターン(. は任意1バイト), imm32 の相対位置)
    ("A: 複数ドロップ処理ハンドラ",
     "A1 ?? ?? ?? ?? 89 CA 6B C9 34 01 C8 66 83 38 FF 0F 85 ?? ?? ?? ??", 1),
    ("B: 単体ドロップ処理ハンドラ",
     "A1 ?? ?? ?? ?? 89 D1 6B D2 34 01 D0 66 83 38 FF 74 0B", 1),
    ("C: cFieldItem リセットループ",
     "8B 15 ?? ?? ?? ?? 01 F2 83 C3 01 83 C6 34 8D 7A 08 8D 4A 04", 2),
]


def _anchor_pattern_to_regex(pattern_str: str) -> "re.Pattern":
    """?? を任意1バイト、それ以外をリテラルバイトとして正規表現をコンパイルする。"""
    parts = []
    for token in pattern_str.split():
        if token == "??":
            parts.append(b"[\\x00-\\xff]")
        else:
            parts.append(re.escape(bytes.fromhex(token)))
    return re.compile(b"".join(parts), re.DOTALL)

# ドロップテーブル: 1024枠 × 52バイト(2026/12/24 アプデ後)
SLOT_SIZE = 52
SLOT_COUNT = 1024

# スロット内オフセット
OFF_SERIAL = 0      # 2バイト: 枠index(空き枠は 0xFFFF)
OFF_ITEM_ID = 2     # 2バイト: アイテムID(空き枠は 0xFFFF)
OFF_COORDS = 0x0A   # 6 x int32: 座標3組 (x1,y1, x2,y2, x3,y3)
COORD_DWORDS = 6
OFF_OPTIONS = 0x24  # WORD x3: prefix(オプション)ID。0xFFFF=なし
OPTION_COUNT = 3
OFF_X = 0x0A        # 4バイト(int32): m_pos.x (ワールド座標、タイル64px相当)
OFF_Y = 0x0E        # 4バイト(int32): m_pos.y (ワールド座標、タイル32px相当)
# ログ表示用の実座標換算。540版ソースで確認:
# サーバは posMap.x*64+32 / posMap.y*32+16 を送る(タイル64×32)。
# 旧版と同じく X/64, Y/32 でタイル座標相当になる。
DISPLAY_X_DIV = 64
DISPLAY_Y_DIV = 32

# 空き枠の52バイトテンプレート(テーブル検証用)
EMPTY_SLOT = (
    b"\xff\xff\xff\xff"
    + b"\x00" * 32
    + b"\xff\xff\xff\xff\xff\xff"
    + b"\x00" * 10
)
assert len(EMPTY_SLOT) == SLOT_SIZE

# 非表示化用の書き込み座標(画面外に飛ばす)
HIDE_COORD = 200000

# スロットが空(未使用)であることを示すセンチネル値。
# 空き枠は OFF_ITEM_ID の位置が 0xFFFF になる。
EMPTY_ITEM_ID = 0xFFFF

PROCESS_NAME_FILTER = "Red Stone.exe"

POLL_INTERVAL_ATTACHED = 0.05  # アタッチ中、全スロット走査後の待機時間(秒)

VK_LBUTTON = 0x01
PID_PICKER_POLL_MS = 50  # settings_dialog.cpp の PollMouseClick と同じ間隔


class WindowPicker:
    """
    settings_dialog.cpp の StartPidPicker / PollMouseClick / OnPidPicked 相当。
    「ゲーム画面をクリック」→クリックした位置のウィンドウのPIDを取得する。
    ctypesでuser32.dllを直接呼ぶため、実行にはWindows環境が必要。
    """

    def __init__(self):
        self._user32 = None

    def _get_user32(self):
        if self._user32 is None:
            # windll は Windows でのみ存在するため、実際に使う瞬間まで遅延評価する
            self._user32 = ctypes.windll.user32
        return self._user32

    def is_left_button_down(self) -> bool:
        """GetAsyncKeyState(VK_LBUTTON) 相当。左クリックが押されているか。"""
        user32 = self._get_user32()
        state = user32.GetAsyncKeyState(VK_LBUTTON)
        return bool(state & 0x8000)

    def get_hwnd_at_cursor(self):
        """GetCursorPos → WindowFromPoint 相当。現在のマウスカーソル位置に
        あるウィンドウのHWNDを返す。取得できなければNone。"""
        user32 = self._get_user32()
        pt = wintypes.POINT()
        if not user32.GetCursorPos(ctypes.byref(pt)):
            return None
        hwnd = user32.WindowFromPoint(pt)
        return hwnd if hwnd else None

    def get_pid_at_cursor(self):
        """
        GetCursorPos → WindowFromPoint → GetWindowThreadProcessId 相当。
        現在のマウスカーソル位置にあるウィンドウのPIDを返す。取得できなければNone。
        """
        user32 = self._get_user32()
        hwnd = self.get_hwnd_at_cursor()
        if not hwnd:
            return None
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value if pid.value else None


# ══════════════════════════════════════════════════════════════════════════
# コア処理(GUIに依存しない部分)
# ══════════════════════════════════════════════════════════════════════════
class EngineCore:
    def __init__(self):
        self.base_dir = get_base_dir()
        self.dc_path = os.path.join(self.base_dir, "DC.dat")

        self.settings = AppSettings(self.base_dir)
        self.item_loader = ItemDatLoader(self.settings.red_stone_dat_path or None)

        self.ordered_items = []   # item.dat 出現順リスト(インデックス <-> DC.datバイト位置)
        self.hide_ids = set()     # 非表示対象アイテムIDの集合
        self._dc_mtime = None
        self.dc_manager = DCManager(self.base_dir)

        # アイテムID -> 表示名(special_itemNames.lua由来、言語別)。
        # luaに無いIDは item.dat の生名(raw_item_names)→それも無ければ ID:xxxx にフォールバック。
        self.names_map: dict = {}
        self.raw_item_names: dict = {}
        # prefix ID -> 表示名(special_prefixNames.lua由来、言語別)。
        # ドロップスロット +0x24/+0x26/+0x28 のオプションIDをログ表示するために使う。
        self.prefix_names_map: dict = {}

        # スロットごとの「前回検知したアイテムID」。表示中(非表示対象でない)ドロップの
        # 新規出現を1回だけログ通知するための差分検知に使う。None = 空/未検知。
        self.slot_last_item_id: List[Optional[int]] = [None] * SLOT_COUNT

        self.current_profile: Optional[str] = None
        # GUI構築より前に発生するログをここに貯めておき、ログウィジェット
        # 作成後にまとめて出力してもらう(EngineCoreはGUIを直接知らないため)。
        self.pending_log_messages: List[str] = []

        count, err = self.load_item_list()
        if err is None:
            self.dc_manager.ensure_dc_root_exists()
            profiles = self.dc_manager.get_profiles()
            if not profiles:
                # プロファイルが1つも無い(完全な初回起動) → デフォルト作成
                resolved_profile = self.dc_manager.load_or_create_default(count)
            else:
                # settings.json の dc_profile を優先し、無効なら先頭を採用
                resolved_profile = self.dc_manager.resolve_profile(self.settings.dc_profile)

            # ここで確定したプロファイルを settings.dc_profile にも必ず同期・保存する。
            # (settings.json の値が空/無効でフォールバックが発生した場合、フォールバック
            #  結果を保存し忘れると、後で設定画面が別のAppSettingsインスタンスで
            #  settings.jsonを読み直した際に本体側と表示が食い違う原因になるため)
            self.set_current_profile(resolved_profile)

            # 同階層(エンジンが実際に読む)DC.dat が無い場合の復元。
            # DC/<プロファイル名>/DC.dat 自体は存在するのに、同階層側だけ
            # 誤って削除された等のケースをここで拾う。
            if self.current_profile and not os.path.isfile(self.dc_path):
                self.dc_manager.sync_active_from_profile(self.current_profile)
                self.pending_log_messages.append(
                    i18n.t("dc_restored_from_profile", profile=self.current_profile)
                )

        # コードアンカー(CODE_ANCHORS)の正規表現を事前コンパイルしておく
        self._compiled_anchors = [
            (name, _anchor_pattern_to_regex(pattern), imm_offset)
            for name, pattern, imm_offset in CODE_ANCHORS
        ]

    def set_current_profile(self, profile_name: Optional[str]):
        """
        現在のプロファイルを確定する唯一の入口。current_profile と
        settings.dc_profile(→settings.json)を必ず同時に更新・保存する。
        これを介さず current_profile だけ書き換えると、設定画面が別途
        読み込むAppSettingsインスタンスとの間で表示が食い違う原因になる。
        """
        self.current_profile = profile_name
        if self.settings.dc_profile != profile_name:
            self.settings.dc_profile = profile_name or ""
            self.settings.save()

    def load_item_list(self):
        """item.dat を読み込む。成功時は (件数, None)、失敗時は (0, エラーメッセージ)。
        あわせて、ログ表示用の表示名マップ(special_itemNames.lua由来)も再読込する。"""
        try:
            self.ordered_items = self.item_loader.get_all_blocks_ordered(force_reload=True)
            self.raw_item_names = {it.id: it.name for it in self.ordered_items}
            base_dir = resolve_redstone_base_dir(self.item_loader)
            self.names_map = load_special_item_names(base_dir, i18n.get_language())
            self.prefix_names_map = load_special_prefix_names(base_dir, i18n.get_language())
            return len(self.ordered_items), None
        except FileNotFoundError:
            self.ordered_items = []
            self.raw_item_names = {}
            return 0, i18n.t("item_dat_not_found")

    def reload_dc_if_changed(self, force: bool = False):
        """
        DC.dat が更新されていれば非表示対象IDセットを再計算する。
        戻り値: 更新があった場合は非表示対象件数(int)、無かった場合はNone。
        """
        try:
            mtime = os.path.getmtime(self.dc_path)
        except OSError:
            return None

        if not force and mtime == self._dc_mtime:
            return None

        self._dc_mtime = mtime
        try:
            with open(self.dc_path, "rb") as f:
                dc_bytes = f.read()
        except OSError:
            return None

        hide_ids = set()
        for idx, val in enumerate(dc_bytes):
            if val == 1 and idx < len(self.ordered_items):
                hide_ids.add(self.ordered_items[idx].id)

        self.hide_ids = hide_ids
        return len(hide_ids)

    @staticmethod
    def list_target_processes():
        """PROCESS_NAME_FILTER を含むプロセスの (pid, name) 一覧を返す。"""
        result = []
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                name = proc.info.get("name") or ""
                if PROCESS_NAME_FILTER in name:
                    result.append((proc.info["pid"], name))
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        return result

    def attach(self, pid: int):
        """
        指定PIDにアタッチし、コードアンカー走査でドロップテーブル先頭アドレスを返す。
        仕組み・各アンカーの違いは冒頭 CODE_ANCHORS のコメントを参照。
        """
        pm = pymem.Pymem(pid)
        table_addr = self._find_table_address(pm)
        if table_addr is None:
            return pm, None
        return pm, table_addr

    @staticmethod
    def _get_text_section_range(pm: "pymem.Pymem"):
        """モジュールのPEヘッダを読み、.text セクションの (開始VA, サイズ) を返す。"""
        mi = pymem.process.base_module(pm.process_handle)
        if mi is None or not mi.lpBaseOfDll:
            raise ValueError("base module not found")
        base = int(mi.lpBaseOfDll)
        hdr = pm.read_bytes(base, 0x1000)
        if hdr[:2] != b"MZ":
            raise ValueError("not MZ")
        e_lfanew = struct.unpack_from("<I", hdr, 0x3C)[0]
        if hdr[e_lfanew:e_lfanew + 4] != b"PE\x00\x00":
            raise ValueError("not PE")
        nsec = struct.unpack_from("<H", hdr, e_lfanew + 6)[0]
        opt_size = struct.unpack_from("<H", hdr, e_lfanew + 20)[0]
        sec_off = e_lfanew + 24 + opt_size
        for i in range(nsec):
            o = sec_off + i * 40
            name = hdr[o:o + 8].rstrip(b"\x00")
            vsize, vaddr, rsize = struct.unpack_from("<III", hdr, o + 8)
            if name == b".text":
                return base + vaddr, max(vsize, rsize)
        raise ValueError(".text section not found")

    def _find_table_address(self, pm: "pymem.Pymem") -> Optional[int]:
        """
        .text 内を CODE_ANCHORS で走査し、ヒットした命令の imm32 から
        m_lpList グローバルのアドレスを読み取ってテーブル先頭を逆参照する。
        見つからない/検証に失敗した場合は None。
        """
        try:
            text_start, text_size = self._get_text_section_range(pm)
            code = pm.read_bytes(text_start, text_size)
        except Exception:
            return None
        for _name, regex, imm_offset in self._compiled_anchors:
            for m in regex.finditer(code):
                try:
                    instr_addr = text_start + m.start()
                    global_addr = struct.unpack("<I", pm.read_bytes(instr_addr + imm_offset, 4))[0]
                    table_addr = self._resolve_and_validate_global(pm, global_addr)
                    if table_addr is not None:
                        return table_addr
                except Exception:
                    continue
        return None

    @classmethod
    def _resolve_and_validate_global(cls, pm: "pymem.Pymem", global_addr: int) -> Optional[int]:
        """
        命令から読み取った global_addr(= m_lpList のアドレス)を検証し、
        妥当ならテーブル先頭(m_lpList の値)を返す。違えば None。
        検証: m_pList==m_lpList、limit==SLOT_COUNT(1024)、count<=limit、
              および _validate_table() のテーブル内容検証。
        """
        try:
            m_pList, m_lpList, _ordering, limit, count = struct.unpack(
                "<5I", pm.read_bytes(global_addr - 4, 20)
            )
        except Exception:
            return None
        if not m_lpList or m_pList != m_lpList:
            return None
        if limit != SLOT_COUNT or count > limit:
            return None
        if not cls._validate_table(pm, m_lpList):
            return None
        return m_lpList

    @staticmethod
    def _validate_table(pm: "pymem.Pymem", table_addr: int) -> bool:
        """
        m_lpList が指す先が本当にドロップテーブルか内容で検証する。
        別データを書き換えて壊す事故を防ぐための最終チェック。
        空き枠テンプレート(52バイト)が複数見つかればドロップテーブルと判断する。
        """
        try:
            buf = pm.read_bytes(table_addr, SLOT_COUNT * SLOT_SIZE)
        except Exception:
            return False
        empty_count = 0
        for slot in range(SLOT_COUNT):
            base = slot * SLOT_SIZE
            if buf[base:base + SLOT_SIZE] == EMPTY_SLOT:
                empty_count += 1
        # ドロップは約30秒で消えるため通常は空き枠が大半。8枠以上あれば十分。
        return empty_count >= 8

    def scan_and_hide(self, pm: "pymem.Pymem", data_start: int):
        """
        全スロットを走査し、非表示対象アイテムのスロット座標を書き換える。
        あわせて、非表示対象「ではない」= 画面に表示されるドロップについても
        スロット単位で前回値と比較し、新規に出現したものだけを検知する
        (同じドロップが居座っている間は毎回検知しない。拾われて別のドロップに
        入れ替わったり、新しく湧いた場合にだけ1回検知する)。

        戻り値: (今回のループで書き換えたスロット数,
                 新規に出現した表示中アイテムの (id, 実X座標, 実Y座標, slot, アドレス, オプションIDリスト) リスト)

        読み取りは全スロット分(SLOT_COUNT * SLOT_SIZE)を1回の
        ReadProcessMemory呼び出しでまとめて取得し、Python側でパースする。
        書き込みは該当スロットの座標6フィールド(+0x0A〜+0x21の24バイト)のみへ
        ピンポイントで行う(読んだバッファをまとめて書き戻すと、read〜write間に
        ゲーム側が更新した他スロットのデータを古い値で潰してしまう恐れがあるため)。
        """
        buf = pm.read_bytes(data_start, SLOT_COUNT * SLOT_SIZE)
        hide_bytes = struct.pack(f"<{COORD_DWORDS}i", *([HIDE_COORD] * COORD_DWORDS))

        hidden_count = 0
        new_visible: List[tuple] = []

        for slot in range(SLOT_COUNT):
            base = slot * SLOT_SIZE
            item_id = struct.unpack_from("<H", buf, base + OFF_ITEM_ID)[0]

            if item_id == EMPTY_ITEM_ID:
                self.slot_last_item_id[slot] = None
                continue

            if item_id in self.hide_ids:
                coords = struct.unpack_from(f"<{COORD_DWORDS}i", buf, base + OFF_COORDS)
                if not all(c == HIDE_COORD for c in coords):
                    addr = data_start + base + OFF_COORDS
                    pm.write_bytes(addr, hide_bytes, len(hide_bytes))
                    hidden_count += 1
                # 非表示化した後も「検知済み」として記録し、後で表示対象から
                # 外れた場合(プロファイル変更等)に重複通知しないようにする。
                self.slot_last_item_id[slot] = item_id
                continue

            # ここまで来たものは非表示対象ではない = 画面に表示されるドロップ
            if self.slot_last_item_id[slot] != item_id:
                x_raw = struct.unpack_from("<i", buf, base + OFF_X)[0]
                y_raw = struct.unpack_from("<i", buf, base + OFF_Y)[0]
                # prefix(オプション)ID x3 (0xFFFFは未使用)
                options = []
                for i in range(OPTION_COUNT):
                    opt_id = struct.unpack_from("<H", buf, base + OFF_OPTIONS + i * 2)[0]
                    if opt_id != 0xFFFF:
                        options.append(opt_id)
                # slot番号・実アドレスも一緒に返す(検証用)。
                new_visible.append((item_id, x_raw // DISPLAY_X_DIV, y_raw // DISPLAY_Y_DIV, slot, data_start + base, options))
            self.slot_last_item_id[slot] = item_id

        return hidden_count, new_visible


# ══════════════════════════════════════════════════════════════════════════
# GUI
# ══════════════════════════════════════════════════════════════════════════
class DropCleanEngineGUI:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(f"{i18n.t('engine_title')} V{APP_VERSION}")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.core = EngineCore()
        self.log_queue: "queue.Queue[str]" = queue.Queue()
        self.stop_event = threading.Event()
        self.worker_thread: threading.Thread = None
        self.attached_pid = None

        self.window_picker = WindowPicker()
        self._pid_picker_active = False
        self._pid_picker_last_state = False
        self._pid_picker_after_id = None

        self._settings_win = None  # 設定画面(Toplevel)。同時に複数開かないよう保持しておく
        self._modal_click_last_state = False  # 本体クリック検知(エッジ判定)用

        # ── アプリ内アップデート用状態 ──
        self.update_queue: "queue.Queue[tuple]" = queue.Queue()
        self._update_check_started = False
        self._update_in_progress = False
        self._update_cancel_event: Optional[threading.Event] = None
        self._update_progress_win: Optional[tk.Toplevel] = None
        self._update_progress_bar: Optional[ttk.Progressbar] = None
        self._update_progress_label: Optional[ttk.Label] = None
        self._update_poll_active = False
        self._update_handoff = _consume_update_handoff_env()

        # 前回終了時の位置を復元し、以後は画面上端より上に消えないよう常時制限する
        self._restore_window_position()
        self.root.bind("<Configure>", lambda e: self._clamp_to_screen(self.root))

        # 設定画面(モーダル)が開いている間に本体をクリックしても何も起きず
        # 分かりにくいため、本体が前面(フォアグラウンド)を奪った瞬間を検知して
        # 設定画面を揺らして知らせる。
        # (grab_set()によるTkinterのグラブは他のトップレベルウィンドウへの
        #  イベント配送自体を止めてしまい、<FocusIn>等のTkinterイベントに頼る
        #  方式では検知できなかったため、Win32 APIで直接ポーリングする)
        self._poll_root_click_while_modal()

        self._build_ui()

        # EngineCore初期化中(GUI構築前)に発生したログ(DC.dat自動復元など)をまとめて出力
        for msg in self.core.pending_log_messages:
            self._log(msg)
        self.core.pending_log_messages.clear()

        self._update_profile_label()

        self._log(i18n.t("loading_item_dat"))
        count, err = self.core.load_item_list()
        if err:
            self._log(i18n.t("item_dat_load_failed", err=err))
        else:
            self._log(i18n.t("item_dat_load_success", count=count))
        hidden = self.core.reload_dc_if_changed(force=True)
        if hidden is not None:
            self._log(i18n.t("dc_applied", hidden=hidden))
        self._update_hide_count_label()

        self._refresh_processes()
        self._poll_log_queue()

        # 起動直後はGUI表示を優先し、少し遅らせてからバックグラウンドで更新確認する
        if self._updater_enabled():
            self._cleanup_update_leftovers()
            if self._update_handoff or _old_backup_files(self.core.base_dir):
                # 更新直後は旧プロセス終了待ちがあるため、少し待ってから
                # バックアップ削除・旧プロセス終了・旧一時フォルダ削除を行う
                self.root.after(1500, self._start_post_update_cleanup)
            self.root.after(800, self._start_update_check)
        self.root.after(100, self._poll_update_queue)

    # ── UI構築 ──
    def _build_ui(self):
        pad = 8
        self._pad = pad

        frame_proc = ttk.LabelFrame(self.root, text=i18n.t("target_process_frame"))
        frame_proc.pack(fill="x", padx=pad, pady=(pad, 4))

        row = ttk.Frame(frame_proc)
        row.pack(fill="x", padx=8, pady=8)

        self.process_var = tk.StringVar()
        self.process_combo = ttk.Combobox(row, textvariable=self.process_var, state="readonly", width=20)
        self.process_combo.pack(side="left", fill="x", expand=True)

        ttk.Button(row, text=i18n.t("refresh_btn"), command=self._refresh_processes).pack(side="left", padx=(4, 0))
        self.pick_pid_btn = ttk.Button(row, text=i18n.t("pick_pid_btn"), command=self._on_pick_pid_click)
        self.pick_pid_btn.pack(side="left", padx=(4, 0))

        frame_ctrl = ttk.Frame(self.root)
        frame_ctrl.pack(fill="x", padx=pad, pady=4)

        self.start_btn = ttk.Button(frame_ctrl, text=i18n.t("start_btn"), command=self._on_start)
        self.start_btn.pack(side="left", padx=4)
        self.stop_btn = ttk.Button(frame_ctrl, text=i18n.t("stop_btn"), command=self._on_stop, state="disabled")
        self.stop_btn.pack(side="left", padx=4)

        self.status_var = tk.StringVar(value=i18n.t("not_attached"))
        self.status_label = ttk.Label(frame_ctrl, textvariable=self.status_var, foreground="#333")
        self.status_label.pack(side="left", padx=16)

        frame_info = ttk.Frame(self.root)
        frame_info.pack(fill="x", padx=pad, pady=(0, 4))
        self.profile_var = tk.StringVar(value=i18n.t("profile_label_dash"))
        ttk.Label(frame_info, textvariable=self.profile_var, foreground="#333").pack(side="left", padx=(0, 16))
        self.hide_count_var = tk.StringVar(value=i18n.t("hide_count_dash"))
        ttk.Label(frame_info, textvariable=self.hide_count_var, foreground="#555").pack(side="left")
#        ttk.Button(frame_info, text="DC.dat再読込", command=self._on_reload_dc).pack(side="right")
#        ttk.Button(frame_info, text="item.dat再読込", command=self._on_reload_itemdat).pack(side="right", padx=(0, 8))
        ttk.Button(frame_info, text=i18n.t("open_dc_settings_btn"), command=self._open_settings).pack(side="right", padx=(0, 8))

        # ── ログ(初期状態は折りたたみ。ボタンで開閉する) ──
        self._log_expanded = False
        self._expanded_height = None  # ユーザーが手動でウィンドウを広げていた場合、その高さを覚えておく

        frame_log_header = ttk.Frame(self.root)
        self.frame_log_header = frame_log_header
        frame_log_header.pack(fill="x", padx=pad, pady=(0, pad))
        self.log_toggle_btn = ttk.Button(frame_log_header, text=self._log_toggle_text(), command=self._toggle_log)
        self.log_toggle_btn.pack(side="left")

        self.frame_log_body = ttk.Frame(self.root)
        # 初期状態では pack しない(折りたたみ = 非表示)。中身のText自体は
        # 常に作っておき、非表示中もログ内容はバッファに溜め続ける。

        self.log_text = tk.Text(self.frame_log_body, height=16, width=1, state="disabled", wrap="word")
        vsb = ttk.Scrollbar(self.frame_log_body, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=vsb.set)
        self.log_text.pack(side="left", fill="both", expand=True, padx=(4, 0), pady=4)
        vsb.pack(side="right", fill="y", pady=4)

    def _log_toggle_text(self) -> str:
        arrow = "▼" if self._log_expanded else "▶"
        return f"{arrow} {i18n.t('log_frame')}"

    def _toggle_log(self):
        self._log_expanded = not self._log_expanded
        if self._log_expanded:
            self.frame_log_body.pack(fill="both", expand=True, padx=self._pad, pady=(0, self._pad))
            if self._expanded_height:
                # 以前ユーザーが手動で広げていた高さがあれば復元する
                self.root.update_idletasks()
                w = self.root.winfo_width()
                self.root.geometry(f"{w}x{self._expanded_height}")
        else:
            # 折りたたむ前に、今の高さ(手動で広げていたかもしれない値)を覚えておく
            self.root.update_idletasks()
            self._expanded_height = self.root.winfo_height()
            self.frame_log_body.pack_forget()
            # 明示サイズ指定を解除し、中身(ログ非表示分)に合わせて自動フィットさせる。
            # 手動リサイズ後は自動フィットが効かなくなるTkinterの仕様への対策。
            self.root.update_idletasks()
            self.root.geometry("")
        self.log_toggle_btn.config(text=self._log_toggle_text())

    # ── プロセス一覧 ──
    def _refresh_processes(self):
        procs = self.core.list_target_processes()
        values = [f"{pid} - {name}" for pid, name in procs]
        self.process_combo["values"] = values
        if values:
            self.process_combo.current(0)
        else:
            self.process_var.set("")
        self._log(i18n.t("process_list_updated", count=len(values)))

    def _get_selected_pid(self):
        sel = self.process_var.get()
        if not sel:
            return None
        try:
            return int(sel.split(" - ")[0])
        except (ValueError, IndexError):
            return None

    # ── PIDピッカー(ゲーム画面クリックでPID取得) ──
    # settings_dialog.cpp の StartPidPicker / PollMouseClick / OnPidPicked と同じロジック。
    def _on_pick_pid_click(self):
        if self._pid_picker_active:
            self._stop_pid_picker()
            self._log(i18n.t("pid_pick_cancelled"))
            return

        if self.worker_thread is not None and self.worker_thread.is_alive():
            self._log(i18n.t("cannot_pick_while_monitoring"))
            return

        self._pid_picker_active = True
        self._pid_picker_last_state = False
        self.pick_pid_btn.config(text=i18n.t("click_prompt"))
        self.process_combo.config(state="disabled")
        self._set_status(i18n.t("waiting_for_click"), self.COLOR_BUSY)
        self.root.bind("<Escape>", self._on_pid_picker_escape)
        self._poll_pid_picker()

    def _poll_pid_picker(self):
        if not self._pid_picker_active:
            return

        try:
            pressed = self.window_picker.is_left_button_down()
        except Exception as e:
            self._log(i18n.t("mouse_state_failed", err=e))
            self._stop_pid_picker()
            return

        if pressed and not self._pid_picker_last_state:
            pid = None
            try:
                pid = self.window_picker.get_pid_at_cursor()
            except Exception as e:
                self._log(i18n.t("window_info_failed", err=e))
            self._stop_pid_picker()
            if pid:
                self._apply_picked_pid(pid)
            else:
                self._log(i18n.t("window_info_not_obtained"))
            return

        self._pid_picker_last_state = pressed
        self._pid_picker_after_id = self.root.after(PID_PICKER_POLL_MS, self._poll_pid_picker)

    def _stop_pid_picker(self):
        self._pid_picker_active = False
        if self._pid_picker_after_id is not None:
            self.root.after_cancel(self._pid_picker_after_id)
            self._pid_picker_after_id = None
        self.root.unbind("<Escape>")
        self.pick_pid_btn.config(text=i18n.t("pick_pid_btn"))
        self.process_combo.config(state="readonly")
        if self.status_var.get() == i18n.t("waiting_for_click"):
            self._set_status(i18n.t("not_attached"), self.COLOR_IDLE)

    def _on_pid_picker_escape(self, _event=None):
        if self._pid_picker_active:
            self._stop_pid_picker()
            self._log(i18n.t("pid_pick_cancelled"))

    def _apply_picked_pid(self, pid: int):
        try:
            name = psutil.Process(pid).name()
        except Exception:
            name = i18n.t("unknown_process")

        entry = f"{pid} - {name}"
        values = list(self.process_combo["values"])
        if entry not in values:
            values = values + [entry]
            self.process_combo["values"] = values
        self.process_var.set(entry)

        if PROCESS_NAME_FILTER not in name:
            self._log(i18n.t("process_name_warning", name=name, filter=PROCESS_NAME_FILTER))
        self._log(i18n.t("pid_selected", pid=pid, name=name))

    # ── 開始/停止 ──
    def _on_start(self):
        if self.worker_thread is not None and self.worker_thread.is_alive():
            return
        if self._pid_picker_active:
            self._log(i18n.t("cannot_start_while_picking"))
            return

        pid = self._get_selected_pid()
        if pid is None:
            self._log(i18n.t("no_process_selected"))
            return

        self.stop_event.clear()
        self.attached_pid = pid
        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.process_combo.config(state="disabled")
        self._set_status(i18n.t("attaching", pid=pid), self.COLOR_BUSY)

        self.worker_thread = threading.Thread(target=self._worker_loop, args=(pid,), daemon=True)
        self.worker_thread.start()

    def _on_stop(self):
        self.stop_event.set()
        self.stop_btn.config(state="disabled")
        self._set_status(i18n.t("stopping"), self.COLOR_BUSY)

    def _open_settings(self):
        """
        設定画面を同一プロセス内のToplevelとして開く(別EXE/別プロセスは起動しない)。
        py実行時・EXE化時のどちらでも同じコードパスで動くため、
        DC設定.exe / dc_setting_gui.py を探しに行く必要が無くなり、
        単一EXEへまとめる際の障害にならない。
        """
        if self._settings_win is not None and self._settings_win.winfo_exists():
            self._activate_settings_window()
            return

        self._settings_win = tk.Toplevel(self.root)
        self._settings_win.protocol("WM_DELETE_WINDOW", self._settings_win.destroy)
        self._settings_win.transient(self.root)  # 親(本体)ウィンドウの子として扱う(タスクバー分離やZオーダーの問題を防ぐ)
        self._settings_win.bind("<Configure>", lambda e: self._clamp_to_screen(self._settings_win))
        try:
            DCSettingApp(
                self._settings_win,
                on_profile_changed=self._on_profile_changed_from_settings,
                on_dc_saved=self._on_dc_saved_from_settings,
            )
        except Exception as e:
            self._settings_win.destroy()
            self._settings_win = None
            messagebox.showerror(i18n.t("error_title"), i18n.t("settings_open_failed", err=e))
            return

        self._center_settings_window(self._settings_win)

        self._activate_settings_window()

    def _activate_settings_window(self):
        """
        設定ウィンドウ(Toplevel)を前面化・アクティブ化する。

        【原因と対策】
        当初、Toplevel生成直後に -topmost 属性を先に立ててから focus_force()
        や SetForegroundWindow を呼んでいたところ、Zオーダーだけ前面に出るが
        実際のOSフォーカス(キーボード入力の受け取り先)は本体ウィンドウの
        ままになる不具合が発生していた(タイトルバーの色も非アクティブのまま)。

        切り分けの結果、-topmost / grab_set() 自体は原因ではなく、
        「-topmost を先に設定してしまうと、その後の focus_force() /
        SetForegroundWindow によるアクティブ化が効かなくなる」という
        呼び出し順序の問題であることを確認した。

        そのため、必ず以下の順序を守ること:
          1. deiconify() / update() でウィンドウを実体化
          2. lift() / focus_force() / SetForegroundWindow でアクティブ化を先に済ませる
          3. その後で -topmost / grab_set() を設定する
        """
        win = self._settings_win
        if win is None or not win.winfo_exists():
            return

        # 1. ウィンドウを実体化
        win.deiconify()
        win.update()  # ネイティブウィンドウ(HWND)の生成を確定させる

        # 2. アクティブ化を先に済ませる
        win.lift()
        win.focus_force()
        try:
            ctypes.windll.user32.SetForegroundWindow(self._get_top_hwnd(win))
        except Exception:
            pass  # Win32呼び出しに失敗しても、上のTkinter側の処理は既に試みているので致命的ではない

        # 3. アクティブ化が済んでから topmost / grab を設定する
        win.attributes("-topmost", True)
        win.after(150, lambda: win.attributes("-topmost", False) if win.winfo_exists() else None)
        win.grab_set()

    def _get_top_hwnd(self, win: tk.Misc) -> int:
        """指定ウィジェットが属する本当のトップレベルHWNDを取得する
        (winfo_id()が返すのは描画領域のHWNDのことがあるため)。"""
        user32 = ctypes.windll.user32
        GA_ROOT = 2
        child_hwnd = win.winfo_id()
        return user32.GetAncestor(child_hwnd, GA_ROOT) or child_hwnd

    def _poll_root_click_while_modal(self):
        """
        設定画面(モーダル)が開いている間、左クリックが押された瞬間(エッジ)を
        検知し、その時カーソルが本体ウィンドウ上(タイトルバー/クライアント
        領域どちらでも)にあれば設定画面を揺らし、前面・キーボードフォーカスの
        両方を設定画面へ強制的に戻す。

        Windowsのフォアグラウンド乗っ取り制限により GetForegroundWindow() の
        変化を見る方式では、クライアント領域クリックは全く反応せず、タイトル
        バーも長押ししないと拾えなかった。その代わりに「クリックされた瞬間、
        カーソルはどのウィンドウの上にあったか」をPID選択機能(WindowPicker)と
        同じ仕組みで直接調べることで、押した瞬間・場所を問わず確実に検知する。
        """
        win = self._settings_win
        if win is not None and win.winfo_exists():
            try:
                pressed = self.window_picker.is_left_button_down()
                if pressed and not self._modal_click_last_state:
                    hwnd = self.window_picker.get_hwnd_at_cursor()
                    if hwnd is not None:
                        user32 = ctypes.windll.user32
                        GA_ROOT = 2
                        clicked_top_hwnd = user32.GetAncestor(hwnd, GA_ROOT) or hwnd
                        if clicked_top_hwnd == self._get_top_hwnd(self.root):
                            self._shake_window(win)
                            win.focus_force()
                            user32.SetForegroundWindow(self._get_top_hwnd(win))
                self._modal_click_last_state = pressed
            except Exception:
                pass
        self.root.after(PID_PICKER_POLL_MS, self._poll_root_click_while_modal)

    def _shake_window(self, win: tk.Misc, cycles: int = 6, distance: int = 8, delay_ms: int = 25):
        """指定ウィンドウを左右に小刻みに揺らしてから元の位置へ戻す。"""
        try:
            x0, y0 = win.winfo_x(), win.winfo_y()
        except tk.TclError:
            return

        offsets = [distance if i % 2 == 0 else -distance for i in range(cycles)] + [0]

        def step(i: int = 0):
            if not win.winfo_exists():
                return
            try:
                win.geometry(f"+{x0 + offsets[i]}+{y0}")
            except tk.TclError:
                return
            if i + 1 < len(offsets):
                win.after(delay_ms, lambda: step(i + 1))

        step()

    # ── ウィンドウ位置の保存/復元 ──
    def _restore_window_position(self):
        """前回終了時のウィンドウ位置(settings.json)があれば復元する。"""
        x = self.core.settings.window_x
        y = self.core.settings.window_y
        if x is None or y is None:
            return
        try:
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
        except tk.TclError:
            return
        # モニタ構成が変わった等で完全に画面外になるのを避ける最低限のガード
        margin = 80
        x = min(x, sw - margin)
        y = max(0, min(y, sh - margin))
        self.root.geometry(f"+{x}+{y}")

    def _clamp_to_screen(self, win: tk.Misc):
        """ウィンドウのタイトルバーが画面外(上下左右)にはみ出して掴めなくなるのを防ぐ。"""
        try:
            sw = win.winfo_screenwidth()
            sh = win.winfo_screenheight()
            x = win.winfo_x()
            y = win.winfo_y()
            w = win.winfo_width()
            h = win.winfo_height()

            new_x = min(max(x, 0), max(0, sw - w))
            new_y = min(max(y, 0), max(0, sh - h))

            if new_x != x or new_y != y:
                win.geometry(f"+{new_x}+{new_y}")
        except tk.TclError:
            pass

    def _center_settings_window(self, win: tk.Toplevel, default_size=(470, 640)):
        """設定ウィンドウを本体ウィンドウの中央に配置する(画面外はみ出し制限も適用)。"""
        try:
            self.root.update_idletasks()
            win.update_idletasks()

            w, h = win.winfo_width(), win.winfo_height()
            if w <= 1 or h <= 1:
                w, h = default_size

            rx, ry = self.root.winfo_x(), self.root.winfo_y()
            rw, rh = self.root.winfo_width(), self.root.winfo_height()

            x = rx + (rw - w) // 2
            y = ry + (rh - h) // 2
            win.geometry(f"{w}x{h}+{x}+{y}")
            self._clamp_to_screen(win)
        except tk.TclError:
            pass

    def _on_close(self):
        # 現在位置をsettings.jsonへ保存してから終了する
        try:
            self.core.settings.window_x = self.root.winfo_x()
            self.core.settings.window_y = self.root.winfo_y()
            self.core.settings.save()
        except tk.TclError:
            pass

        self._stop_pid_picker()
        self.stop_event.set()
        self.root.after(200, self.root.destroy)

    def _on_reload_dc(self):
        hidden = self.core.reload_dc_if_changed(force=True)
        if hidden is not None:
            self._log(i18n.t("dc_manual_reload", hidden=hidden))
        self._update_hide_count_label()

    def _on_reload_itemdat(self):
        count, err = self.core.load_item_list()
        if err:
            self._log(i18n.t("item_dat_load_failed", err=err))
        else:
            self._log(i18n.t("item_dat_reloaded", count=count))
        hidden = self.core.reload_dc_if_changed(force=True)
        if hidden is not None:
            self._log(i18n.t("dc_reapplied", hidden=hidden))
        self._update_hide_count_label()

    def _update_hide_count_label(self):
        self.hide_count_var.set(i18n.t("hide_count_value", count=len(self.core.hide_ids)))

    def _update_profile_label(self):
        name = self.core.current_profile or "-"
        self.profile_var.set(i18n.t("profile_label_value", name=name))

    # ── 設定画面(内部Toplevel)からのプロファイル変更通知 ──
    def _on_profile_changed_from_settings(self, profile_name: str):
        """
        設定画面側でプロファイルの選択/新規作成が行われるたびに呼ばれる。
        設定画面は選択したプロファイルの内容を同階層DC.datへ即時同期するため、
        ここではそれを踏まえて本体側の表示(プロファイル名・非表示件数)を
        即座に更新する。GUIスレッドから呼ばれる想定(同一プロセス内Toplevelのため)。
        プロファイルの切替自体は頻発するものではないため、ログ欄に出す。
        """
        self.core.set_current_profile(profile_name)
        self._update_profile_label()
        hidden = self.core.reload_dc_if_changed(force=True)
        if hidden is not None:
            self._log(i18n.t("profile_changed_from_settings", profile=profile_name, hidden=hidden))
        self._update_hide_count_label()

    def _on_dc_saved_from_settings(self, profile_name: str):
        """
        設定画面でチェックボックスの個別/一括変更等、DC.datへの書き込みが
        実際に発生するたびに呼ばれる。「開始」を押しているかどうかに関わらず
        即座に発生する。チェックボックスを連続でポチポチ変更すると頻発しうる
        ため、通知は出さず「非表示対象: N件」のカウンター更新のみ行う。
        """
        self.core.reload_dc_if_changed(force=True)
        self._update_hide_count_label()

    # ── ワーカースレッド(別プロセスへの自動乗り換えは一切行わない) ──
    def _worker_loop(self, pid: int):
        try:
            pm, data_start = self.core.attach(pid)
        except Exception as e:
            self.log_queue.put(f"__LOG__{i18n.t('attach_failed', err=e)}")
            self.log_queue.put("__STOPPED__")
            return

        if pm is None or data_start is None:
            if pm is None:
                self.log_queue.put(f"__LOG__{i18n.t('signature_not_found')}")
            else:
                self.log_queue.put(f"__LOG__{i18n.t('table_not_found')}")
            self.log_queue.put("__STOPPED__")
            return

        self.log_queue.put(f"__LOG__{i18n.t('attach_success', pid=pid, addr=hex(data_start))}")
        self.log_queue.put(f"__STATUS__{i18n.t('monitoring', pid=pid)}")

        while not self.stop_event.is_set():
            if not psutil.pid_exists(pid):
                self.log_queue.put(f"__LOG__{i18n.t('process_terminated', pid=pid)}")
                break

            hidden = self.core.reload_dc_if_changed()
            if hidden is not None:
                self.log_queue.put(f"__DCSTATUS__{hidden}")

            try:
                _, new_visible = self.core.scan_and_hide(pm, data_start)
                for item_id, x, y, slot, addr, options in new_visible:
                    # lua翻訳名 → item.datの生名 → ID:xxxx の順でフォールバック
                    name = (self.core.names_map.get(item_id)
                            or self.core.raw_item_names.get(item_id)
                            or f"ID:{item_id}")
                    msg = f"[{x},{y}][{name}]"
                    for opt_id in options:
                        opt_name = self.core.prefix_names_map.get(opt_id)
                        if opt_name:
                            opt_name = opt_name.strip()
                            if opt_name.startswith("[") and opt_name.endswith("]"):
                                opt_name = opt_name[1:-1]
                            msg += f"[{opt_name}]"
                        else:
                            msg += f"[#{opt_id}]"
                    self.log_queue.put(f"__LOG__{msg}")
            except Exception as e:
                self.log_queue.put(f"__LOG__{i18n.t('memory_access_failed', err=e)}")
                break

            time.sleep(POLL_INTERVAL_ATTACHED)

        self.log_queue.put("__STOPPED__")

    # ── ログキュー処理(UIスレッド側) ──
    def _poll_log_queue(self):
        while not self.log_queue.empty():
            msg = self.log_queue.get_nowait()
            if msg == "__STOPPED__":
                self._on_worker_stopped()
            elif msg.startswith("__STATUS__"):
                self._set_status(msg[len("__STATUS__"):], self.COLOR_RUNNING, bold=True)
            elif msg.startswith("__HIDECOUNT__"):
                self._update_hide_count_label()
            elif msg.startswith("__DCSTATUS__"):
                self._update_hide_count_label()
            elif msg.startswith("__LOG__"):
                self._log(msg[len("__LOG__"):])
            else:
                self._log(msg)
        self.root.after(100, self._poll_log_queue)

    # ── アプリ内アップデート(GitHub Releases) ──
    @staticmethod
    def _updater_enabled() -> bool:
        """
        自動アップデートは配布用EXE(DropClean.exe)として実行している時のみ有効。
        ソース実行(python drop_clean_engine.py)や別名EXEでは無効にする。
        """
        return (bool(getattr(sys, "frozen", False))
                and os.path.basename(sys.executable).lower() == "dropclean.exe")

    def _cleanup_update_leftovers(self):
        """
        起動時の更新残骸処理:
          - 本体が無くバックアップ(.old*.exe)があれば復元
          - DL途中の .part / 未適用の .update は削除
          - 前回更新のバックアップは、新EXEの起動が通ったこの時点で削除を試みる
            （ロックされていれば遅延クリーンアップで旧プロセス終了後に削除）
        """
        base = self.core.base_dir
        exe = os.path.join(base, UPDATE_ASSET_NAME)
        upd = os.path.join(base, UPDATE_FILE_NAME)
        part = os.path.join(base, UPDATE_PART_FILE_NAME)
        backups = _old_backup_files(base)
        if not os.path.isfile(exe) and backups:
            if _rename_with_retry(backups[0], exe):
                backups = _old_backup_files(base)
        for p in (part, upd):
            if os.path.isfile(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
        if os.path.isfile(exe):
            _remove_old_backup_files(base)

    def _start_post_update_cleanup(self):
        """バックグラウンドで更新後の旧バックアップ・旧プロセスを片付ける。"""
        base = self.core.base_dir
        handoff = dict(self._update_handoff)
        self._update_handoff = {}
        threading.Thread(
            target=_cleanup_stale_update_files,
            args=(base, handoff),
            daemon=True,
        ).start()

    def _start_update_check(self):
        if self._update_check_started or self._update_in_progress:
            return
        self._update_check_started = True
        threading.Thread(target=self._update_check_worker, daemon=True).start()

    def _update_check_worker(self):
        try:
            info = fetch_latest_update()
        except Exception:
            info = None  # オフライン・レート制限・404等は黙ってスキップ
        self.update_queue.put(("available" if info else "none", info))

    def _poll_update_queue(self):
        # モーダルダイアログの wait_window() 中はイベントループが入れ子になるため、
        # 再入してポーリングループが二重に増えないようガードする。
        if self._update_poll_active:
            return
        self._update_poll_active = True
        try:
            while True:
                kind, payload = self.update_queue.get_nowait()
                if kind == "available":
                    if not self._update_in_progress:
                        self._on_update_available(payload)
                elif kind == "progress":
                    self._on_update_progress(*payload)
                elif kind == "download_ok":
                    self._close_update_progress()
                    self._apply_update()
                elif kind == "download_cancelled":
                    self._close_update_progress()
                    self._update_in_progress = False
                    self._log(i18n.t("update_cancelled"))
                elif kind == "download_failed":
                    self._close_update_progress()
                    self._update_in_progress = False
                    messagebox.showerror(
                        i18n.t("update_error_title"),
                        i18n.t("update_download_failed", err=payload),
                        parent=self.root,
                    )
        except queue.Empty:
            pass
        finally:
            self._update_poll_active = False
            try:
                self.root.after(100, self._poll_update_queue)
            except tk.TclError:
                pass

    def _on_update_available(self, info: dict):
        if self._update_in_progress:
            return
        self._update_in_progress = True
        if not self._ask_update_dialog(info):
            self._update_in_progress = False
            self._log(i18n.t("update_cancelled"))
            return
        self._start_update_download(info)

    def _center_update_window(self, win: tk.Toplevel):
        # 重要通知なのでメインUIに重ねず、デスクトップ(プライマリモニタ)中央に表示する
        try:
            win.update_idletasks()
            w, h = win.winfo_width(), win.winfo_height()
            if w <= 1 or h <= 1:
                w, h = 420, 140
            sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
            x = max(0, (sw - w) // 2)
            y = max(0, (sh - h) // 2)
            win.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass

    def _ask_update_dialog(self, info: dict) -> bool:
        """更新確認のモーダルダイアログ(アップデート/後で)。アップデートなら True。"""
        win = tk.Toplevel(self.root)
        win.title(i18n.t("update_title"))
        win.transient(self.root)
        win.resizable(False, False)
        frame = ttk.Frame(win, padding=16)
        frame.pack(fill="both", expand=True)
        msg = i18n.t("update_available_message", new=info["version"], current=f"v{APP_VERSION}")
        notes = _clean_release_notes(info.get("notes") or "")
        if notes:
            msg += "\n\n" + notes
        # 更新内容が長くても見切れないよう、読み取り専用テキストを内容に合わせて
        # 自動拡張する（一定行数を超えた分はスクロールバーで閲覧）。
        text_row = ttk.Frame(frame)
        text_row.pack(fill="both", expand=True)
        bg = ttk.Style(win).lookup("TFrame", "background") or win.cget("background")
        txt = tk.Text(
            text_row,
            wrap="word",
            width=62,
            height=1,
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            padx=0,
            pady=0,
            background=bg,
            font="TkDefaultFont",
            cursor="arrow",
        )
        txt.insert("1.0", msg)
        txt.configure(state="disabled")
        txt.pack(side="left", fill="both", expand=True)
        vsb = ttk.Scrollbar(text_row, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=vsb.set)
        # update_idletasks だけでは幅が確定せず折り返し行数が誤るため update を使う
        win.update()
        try:
            cnt = txt.count("1.0", "end-1c", "displaylines")
            if isinstance(cnt, (tuple, list)):
                cnt = cnt[0] if cnt else 1
            display_lines = int(cnt or 1)
        except (tk.TclError, TypeError, ValueError):
            display_lines = max(1, len(msg.splitlines()))
        max_lines = 20
        txt.configure(height=min(max(display_lines, 1), max_lines))
        if display_lines > max_lines:
            vsb.pack(side="right", fill="y")
        btn_row = ttk.Frame(frame)
        btn_row.pack(pady=(14, 0))
        result = {"ok": False}

        def on_ok():
            result["ok"] = True
            win.destroy()

        def on_cancel():
            win.destroy()

        ttk.Button(btn_row, text=i18n.t("update_cancel_btn"), command=on_cancel).pack(side="left", padx=4)
        ttk.Button(btn_row, text=i18n.t("update_ok_btn"), command=on_ok).pack(side="left", padx=4)
        win.protocol("WM_DELETE_WINDOW", on_cancel)
        win.bind("<Escape>", lambda _e: on_cancel())
        self._center_update_window(win)
        win.lift()
        win.focus_force()
        try:
            win.grab_set()
        except tk.TclError:
            pass
        win.wait_window()
        return result["ok"]

    def _start_update_download(self, info: dict):
        self._update_cancel_event = threading.Event()
        self._show_update_progress(info)
        threading.Thread(
            target=self._update_download_worker,
            args=(info, self._update_cancel_event),
            daemon=True,
        ).start()

    def _show_update_progress(self, info: dict):
        win = tk.Toplevel(self.root)
        win.title(i18n.t("update_download_title"))
        win.transient(self.root)
        win.resizable(False, False)
        frame = ttk.Frame(win, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(
            frame,
            text=i18n.t("update_downloading_label", version=info["version"]),
        ).pack(anchor="w")
        self._update_progress_label = ttk.Label(frame, text=i18n.t("update_progress_start"))
        self._update_progress_label.pack(anchor="w", pady=(8, 4))
        bar = ttk.Progressbar(frame, length=400, maximum=100, mode="determinate")
        bar.pack(fill="x")
        self._update_progress_bar = bar
        btn_row = ttk.Frame(frame)
        btn_row.pack(pady=(12, 0))

        def cancel():
            if self._update_cancel_event is not None:
                self._update_cancel_event.set()

        ttk.Button(btn_row, text=i18n.t("update_progress_cancel_btn"), command=cancel).pack()
        win.protocol("WM_DELETE_WINDOW", cancel)
        self._update_progress_win = win
        self._center_update_window(win)
        win.lift()
        try:
            win.grab_set()
        except tk.TclError:
            pass

    def _update_download_worker(self, info: dict, cancel_event: threading.Event):
        base = self.core.base_dir
        part = os.path.join(base, UPDATE_PART_FILE_NAME)
        upd = os.path.join(base, UPDATE_FILE_NAME)

        def cleanup_part():
            # 失敗・キャンセル時は途中ファイルに加え、古い .update も残さない
            for p in (part, upd):
                try:
                    if os.path.exists(p):
                        os.remove(p)
                except OSError:
                    pass

        try:
            cleanup_part()
            total = int(info.get("size") or 0)
            req = urllib.request.Request(
                info["asset_url"],
                headers={"User-Agent": UPDATE_USER_AGENT},
            )
            done = 0
            with urllib.request.urlopen(req, timeout=30) as resp, open(part, "wb") as f:
                if not total:
                    try:
                        total = int(resp.headers.get("Content-Length") or 0)
                    except (TypeError, ValueError):
                        total = 0
                while True:
                    if cancel_event.is_set():
                        raise UpdateCancelled()
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    self.update_queue.put(("progress", (done, total)))
            if cancel_event.is_set():
                raise UpdateCancelled()
            if total and done != total:
                raise RuntimeError(i18n.t("update_verify_size_mismatch", done=done, total=total))
            expected = info.get("sha256")
            if not expected and info.get("checksum_url"):
                try:
                    creq = urllib.request.Request(
                        info["checksum_url"],
                        headers={"User-Agent": UPDATE_USER_AGENT},
                    )
                    with urllib.request.urlopen(creq, timeout=UPDATE_HTTP_TIMEOUT) as cr:
                        text = cr.read().decode("utf-8", errors="ignore").strip()
                    token = text.split()[0] if text else ""
                    if len(token) == 64:
                        expected = token.lower()
                except Exception:
                    expected = None
            if expected:
                h = hashlib.sha256()
                with open(part, "rb") as f:
                    for chunk in iter(lambda: f.read(1048576), b""):
                        h.update(chunk)
                if h.hexdigest().lower() != expected.lower():
                    raise RuntimeError(i18n.t("update_verify_hash_mismatch"))
            with open(part, "rb") as f:
                if f.read(2) != b"MZ":
                    raise RuntimeError(i18n.t("update_verify_not_exe"))
            if cancel_event.is_set():
                raise UpdateCancelled()
            os.replace(part, upd)
            self.update_queue.put(("download_ok", None))
        except UpdateCancelled:
            cleanup_part()
            self.update_queue.put(("download_cancelled", None))
        except Exception as e:
            cleanup_part()
            self.update_queue.put(("download_failed", str(e)))

    def _on_update_progress(self, done: int, total: int):
        if self._update_progress_bar is None or self._update_progress_win is None:
            return
        try:
            if not self._update_progress_win.winfo_exists():
                return
            if total and total > 0:
                percent = min(100, int(done * 100 / total))
                self._update_progress_bar.config(mode="determinate", maximum=100, value=percent)
                self._update_progress_label.config(
                    text=i18n.t("update_progress_text", percent=percent, done=done, total=total)
                )
            else:
                self._update_progress_label.config(text=i18n.t("update_progress_bytes", done=done))
        except tk.TclError:
            pass

    def _close_update_progress(self):
        win = self._update_progress_win
        self._update_progress_win = None
        self._update_progress_bar = None
        self._update_progress_label = None
        if win is not None:
            try:
                win.grab_release()
            except tk.TclError:
                pass
            try:
                win.destroy()
            except tk.TclError:
                pass

    def _save_window_position_for_exit(self):
        try:
            self.core.settings.window_x = self.root.winfo_x()
            self.core.settings.window_y = self.root.winfo_y()
            self.core.settings.save()
        except tk.TclError:
            pass

    def _apply_update(self):
        """
        ダウンロード済みの DropClean.update を適用する:
          DropClean.exe -> DropClean.old.exe (ロック時は .old.<pid>.exe) にrename
          DropClean.update -> DropClean.exe にrename
          新DropClean.exeを起動してこのプロセスは終了
        途中失敗時はバックアップを元に戻す。
        """
        base = self.core.base_dir
        exe = os.path.join(base, UPDATE_ASSET_NAME)
        upd = os.path.join(base, UPDATE_FILE_NAME)
        old = os.path.join(base, UPDATE_OLD_FILE_NAME)

        self.stop_event.set()
        if self.worker_thread is not None and self.worker_thread.is_alive():
            self.worker_thread.join(timeout=2.0)
        self._save_window_position_for_exit()

        # 前回更新のバックアップが残っていれば片付ける。ロックされていても
        # 更新自体は止めず、別名のバックアップへ退避して新EXE起動後に削除する。
        if _old_backup_files(base):
            _remove_old_backup_files(base)
            if _old_backup_files(base):
                _kill_old_update_processes(base)
                _remove_old_backup_files(base)
        backup = old
        if os.path.exists(old):
            backup = os.path.join(base, f"DropClean.old.{os.getpid()}.exe")
            try:
                if os.path.exists(backup):
                    os.remove(backup)
            except OSError:
                pass

        if not _rename_with_retry(exe, backup):
            self._update_apply_failed(i18n.t("update_apply_failed_rename_old"))
            return
        if not _rename_with_retry(upd, exe):
            _rename_with_retry(backup, exe)
            self._update_apply_failed(i18n.t("update_apply_failed_rename_new"))
            return

        # 新EXE起動後の後片付け用に、旧プロセス情報と旧一時フォルダを引き継ぐ
        env = os.environ.copy()
        for key in (UPDATE_ENV_OLD_PID, UPDATE_ENV_OLD_BOOTLOADER_PID, UPDATE_ENV_OLD_MEI):
            env.pop(key, None)
        env[UPDATE_ENV_OLD_PID] = str(os.getpid())
        env[UPDATE_ENV_OLD_BOOTLOADER_PID] = str(os.getppid())
        mei = getattr(sys, "_MEIPASS", "")
        if mei:
            env[UPDATE_ENV_OLD_MEI] = str(mei)

        try:
            # windowed EXE(コンソール無し)からの起動でも標準ハンドル不足で失敗しないよう明示的にNULへ
            subprocess.Popen(
                [exe],
                cwd=base,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception as e:
            try:
                if os.path.isfile(exe):
                    os.remove(exe)
            except OSError:
                pass
            _rename_with_retry(backup, exe)
            self._update_apply_failed(i18n.t("update_apply_failed_launch", err=e))
            return
        self.stop_event.set()
        self.root.after(200, self.root.destroy)

    def _update_apply_failed(self, msg: str):
        # 失敗時は未適用の .update / .part を残さない
        base = self.core.base_dir
        for name in (UPDATE_FILE_NAME, UPDATE_PART_FILE_NAME):
            try:
                p = os.path.join(base, name)
                if os.path.isfile(p):
                    os.remove(p)
            except OSError:
                pass
        self._update_in_progress = False
        messagebox.showerror(i18n.t("update_error_title"), msg, parent=self.root)

    def _on_worker_stopped(self):
        self.start_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self.process_combo.config(state="readonly")
        self._set_status(i18n.t("not_attached"), self.COLOR_IDLE)
        self.attached_pid = None

    # ── ログ出力 ──
    def _log(self, msg: str):
        self.log_text.config(state="normal")
        self.log_text.insert("end", f"{time.strftime('%H:%M:%S')}  {msg}\n")
        self.log_text.see("end")
        self.log_text.config(state="disabled")

    # ── ステータス表示(状態が一目で分かるよう色/太字を切り替える) ──
    COLOR_IDLE = "#333333"     # 未アタッチ等、平常時
    COLOR_BUSY = "#b8860b"     # アタッチ中/停止中など、処理中の一時状態
    COLOR_RUNNING = "#0057d8"  # 実行中(監視中)。ここが一番分かってほしい状態なので目立たせる

    def _set_status(self, text: str, color: str = COLOR_IDLE, bold: bool = False):
        self.status_var.set(text)
        self.status_label.config(
            foreground=color,
            font=("TkDefaultFont", 9, "bold" if bold else "normal"),
        )


def main():
    # 初回起動時のみ、日本語/Englishの選択ダイアログを表示する。
    # 選択結果は settings.json に保存し、次回以降はそれを読み込んで起動する。
    # この選択ダイアログは本体ウィンドウとは独立した単発のTkウィンドウとして
    # 完結させてから閉じる(隠した本体ウィンドウの子として出すと、Windows環境で
    # ウィンドウごと非表示のまま固まることがあるため)。
    settings = AppSettings(get_base_dir())
    if settings.language not in i18n.SUPPORTED_LANGUAGES:
        lang = i18n.prompt_language_selection()
        settings.language = lang
        settings.save()
    i18n.set_language(settings.language)

    root = tk.Tk()
    DropCleanEngineGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
