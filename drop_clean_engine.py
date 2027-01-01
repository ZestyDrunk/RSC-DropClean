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
import traceback
from tkinter import ttk, messagebox
from typing import List, Optional
import urllib.request

import psutil
import pymem
import pymem.pattern
import pymem.process

import i18n
import ui_theme
from app_settings import AppSettings
from item_dat_loader import (
    ItemDatLoader,
    resolve_redstone_base_dir,
    load_special_item_names,
    load_special_prefix_names,
    load_item_prefix_names,
)
from dc_manager import DCManager
from dc_setting_gui import DCSettingApp
from paths_common import get_base_dir

# アプリのバージョン。GitHub Release のタグ(vX.Y.Z)と一致させること。
APP_VERSION = "1.0.32"

# ── アプリ内アップデート (GitHub Releases) ──
# 流れ:
#   1. 新EXEを DropClean.update にDL・検証
#   2. DropClean.new.exe へ退避（実行中の DropClean.exe には触れない）
#   3. 新EXEを起動し、新EXEから「初期化完了」イベントを待つ
#   4. 旧EXEは確認後に終了（PyInstaller親ブートローダーは先に終了させ、
#      一時フォルダ削除警告を出さない）
#   5. 新EXEは旧EXEの終了をOSで確認してから、実行中の自分自身を
#      DropClean.exe へ原子的に置換し、旧一時フォルダを削除する
# 旧方式(v1.0.3以前)が残した .old.exe 等は起動時に後方互換で掃除する。
UPDATE_API_URL = "https://api.github.com/repos/ZestyDrunk/RSC-DropClean/releases/latest"
UPDATE_ASSET_NAME = "DropClean.exe"
UPDATE_CHECKSUM_ASSET_NAME = "DropClean.exe.sha256"
UPDATE_FILE_NAME = "DropClean.update"
UPDATE_PART_FILE_NAME = "DropClean.update.part"
UPDATE_STAGING_NAME = "DropClean.new.exe"
UPDATE_OLD_FILE_NAME = "DropClean.old.exe"  # 旧方式の後方互換掃除用
UPDATE_HTTP_TIMEOUT = 6
UPDATE_USER_AGENT = f"RSC-DropClean/{APP_VERSION}"
UPDATE_READY_TIMEOUT = 30.0
UPDATE_FINALIZE_TIMEOUT = 30.0
UPDATE_CLEANUP_TIMEOUT = 20.0

# 起動モードはコマンドライン引数だけで決める（ファイル名や環境変数でモードを変えない）
UPDATE_ARG_APPLY = "--apply-update"          # 更新適用: --apply-update old_pid old_bootloader_pid old_mei ready_event
UPDATE_ARG_ALLOW_MULTIPLE = "--allow-multiple"  # テスト用: 単一インスタンスガードをスキップ
SINGLE_INSTANCE_MUTEX_NAME = "Local\\RSC_DropClean_SingleInstance"

# 更新ハンドオフ（--apply-update のCLI引数から組み立てる辞書のキー）
HANDOFF_OLD_PID = "old_pid"
HANDOFF_OLD_BOOTLOADER_PID = "old_bootloader_pid"
HANDOFF_OLD_MEI = "old_mei"
HANDOFF_READY_EVENT = "ready_event"

# 旧版(v1.0.5〜v1.0.29)からの更新時のみ、旧EXEが環境変数で渡してくるハンドオフを互換受理する
_LEGACY_HANDOFF_ENV = {
    "RSC_DROPCLEAN_UPDATE_OLD_PID": HANDOFF_OLD_PID,
    "RSC_DROPCLEAN_UPDATE_OLD_BOOTLOADER_PID": HANDOFF_OLD_BOOTLOADER_PID,
    "RSC_DROPCLEAN_UPDATE_OLD_MEI": HANDOFF_OLD_MEI,
    "RSC_DROPCLEAN_UPDATE_READY_EVENT": HANDOFF_READY_EVENT,
}
# 旧版からの移行リランチの再帰防止フラグ（モード判定には使わない）
UPDATE_ENV_RELAUNCHED = "RSC_DROPCLEAN_UPDATE_RELAUNCHED"
# 子プロセスへ引き継いではいけないPyInstaller内部環境変数
_PYI_INTERNAL_ENV_KEYS = ("_PYI_APPLICATION_HOME_DIR", "_PYI_ARCHIVE_FILE", "_PYI_PARENT_PROCESS_LEVEL", "_PYI_SPLASH_IPC", "_MEIPASS2")

# Win32 名前付きイベント（旧EXE⇔新EXEの起動確認ハンドシェイク）
_WAIT_OBJECT_0 = 0x00000000
_EVENT_MODIFY_STATE = 0x0002
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateEventW.restype = wintypes.HANDLE
_kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.OpenEventW.restype = wintypes.HANDLE
_kernel32.SetEvent.argtypes = [wintypes.HANDLE]
_kernel32.SetEvent.restype = wintypes.BOOL
_kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel32.WaitForSingleObject.restype = wintypes.DWORD
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL
_kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateMutexW.restype = wintypes.HANDLE

_ERROR_ALREADY_EXISTS = 183
_single_instance_handle = None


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


def _staging_files(base_dir: str, exclude_path: str = None):
    """アプリフォルダ内の更新ステージングEXE(DropClean.new*.exe)一覧。"""
    exclude = _norm_path(exclude_path) if exclude_path else ""
    try:
        names = os.listdir(base_dir)
    except OSError:
        return []
    result = []
    for name in names:
        low = name.lower()
        if low == "dropclean.new.exe" or (low.startswith("dropclean.new.") and low.endswith(".exe")):
            p = os.path.join(base_dir, name)
            if not os.path.isfile(p):
                continue
            if exclude and _norm_path(p) == exclude:
                continue
            result.append(p)
    result.sort(key=lambda p: p.lower())
    return result


def _remove_staging_files(base_dir: str, exclude_path: str = None):
    remaining = []
    for p in _staging_files(base_dir, exclude_path):
        try:
            os.remove(p)
        except OSError:
            remaining.append(p)
    return remaining


# ── 名前付きイベントによる起動確認ハンドシェイク ──
def _create_named_event(name: str):
    handle = _kernel32.CreateEventW(None, True, False, name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    return handle


def _open_and_signal_event(name: str) -> bool:
    handle = _kernel32.OpenEventW(_EVENT_MODIFY_STATE, False, name)
    if not handle:
        return False
    try:
        return bool(_kernel32.SetEvent(handle))
    finally:
        _kernel32.CloseHandle(handle)


def _wait_named_event(handle, timeout_ms: int) -> bool:
    if not handle:
        return False
    return _kernel32.WaitForSingleObject(handle, max(0, int(timeout_ms))) == _WAIT_OBJECT_0


def _close_named_event(handle):
    if handle:
        try:
            _kernel32.CloseHandle(handle)
        except Exception:
            pass


def _show_native_message(text: str, title: str = "", error: bool = False, warning: bool = False):
    try:
        flags = 0
        if warning:
            icon = 0x30  # MB_ICONWARNING
            flags = 0x00040000 | 0x00010000  # MB_TOPMOST | MB_SETFOREGROUND
        elif error:
            icon = 0x10  # MB_ICONERROR
        else:
            icon = 0x40  # MB_ICONINFORMATION
        # オーナーなし(0)で表示するため、既存ウィンドウの子にならずデスクトップ中央に出る
        ctypes.windll.user32.MessageBoxW(0, str(text), str(title or "RSC Drop Clean"), icon | flags)
    except Exception:
        pass


def _acquire_single_instance() -> bool:
    """通常起動時の単一インスタンス排他。既に起動中ならFalseを返す。"""
    global _single_instance_handle
    if _single_instance_handle:
        return True
    handle = _kernel32.CreateMutexW(None, False, SINGLE_INSTANCE_MUTEX_NAME)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == _ERROR_ALREADY_EXISTS:
        _kernel32.CloseHandle(handle)
        return False
    _single_instance_handle = handle
    return True


def _acquire_single_instance_after_update(base_dir: str) -> bool:
    """更新完了後の新EXEが通常起動用の単一インスタンスを引き継ぐ。"""
    for _ in range(25):
        try:
            if _acquire_single_instance():
                return True
        except OSError:
            return False
        _terminate_other_instances(base_dir)
        time.sleep(0.2)
    return False


def _parse_cli_args(argv):
    """起動引数を解析し (allow_multiple, update_handoff) を返す。"""
    allow_multiple = False
    handoff = None
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == UPDATE_ARG_ALLOW_MULTIPLE:
            allow_multiple = True
            i += 1
        elif arg == UPDATE_ARG_APPLY:
            if i + 4 >= len(argv):
                raise ValueError(
                    f"{UPDATE_ARG_APPLY} には old_pid, old_bootloader_pid, old_mei, ready_event の4つの値が必要です"
                )
            old_pid, old_boot, old_mei, event_name = argv[i + 1:i + 5]
            if not old_pid.isdigit() or not old_boot.isdigit() or int(old_pid) <= 0 or not event_name:
                raise ValueError(
                    f"{UPDATE_ARG_APPLY} の引数が不正です: {argv[i + 1:i + 5]!r}"
                )
            handoff = {
                HANDOFF_OLD_PID: str(int(old_pid)),
                HANDOFF_OLD_BOOTLOADER_PID: str(int(old_boot)),
                HANDOFF_OLD_MEI: "" if old_mei == "-" else old_mei,
                HANDOFF_READY_EVENT: event_name,
            }
            i += 5
        else:
            raise ValueError(f"不明な起動引数です: {arg!r}")
    return allow_multiple, handoff


def _clean_pyinstaller_env(env: dict) -> dict:
    """PyInstaller onefileの内部環境変数を取り除き、子EXEを新規展開で起動させる。"""
    out = dict(env)
    for key in list(out.keys()):
        if key in _PYI_INTERNAL_ENV_KEYS or key.startswith("_PYI_"):
            out.pop(key, None)
    return out


def _rebind_pyinstaller_archive(new_exe_path: str):
    """
    実行中EXEをリネームした後、PyInstallerの埋め込みPYZアーカイブの参照先を
    新しいパスへ付け替える。これを行わないと、以降の遅延importが
    「EXEが移動/削除された」としてSystemExitで失敗する。
    """
    try:
        import pyimod02_importers
        arch = getattr(pyimod02_importers, "pyz_archive", None)
        if arch is not None and hasattr(arch, "_filename"):
            arch._filename = new_exe_path
    except Exception:
        pass
    try:
        if os.environ.get("_PYI_ARCHIVE_FILE"):
            os.environ["_PYI_ARCHIVE_FILE"] = new_exe_path
    except Exception:
        pass


def _is_fresh_self_extraction() -> bool:
    """
    現在のPyInstaller onefileプロセスが、自分専用の一時フォルダ(_MEI<親ブートローダーPID>...)で
    動作しているかを確認する。旧版の更新処理から起動された場合、PyInstallerの内部環境変数が
    引き継がれて旧プロセスの一時フォルダを再利用することがあるため、それを検出する。
    """
    if not getattr(sys, "frozen", False):
        return True
    mei = getattr(sys, "_MEIPASS", "") or ""
    base = os.path.basename(mei)
    if not base.startswith("_MEI"):
        return True  # onedir等、onefile以外は対象外
    try:
        ppid = os.getppid()
    except Exception:
        return False
    return re.match(rf"^_MEI{ppid}\d*$", base) is not None


def _relaunch_fresh_self(timeout: float = UPDATE_READY_TIMEOUT) -> bool:
    """
    PyInstallerの一時フォルダを再利用して起動してしまった旧版からの移行用。
    内部環境変数を消した新プロセスを --apply-update 引数付きで起動し、その起動確認
    イベントを待ってから現在のプロセスを終了する。新プロセス側が旧プロセス終了後に
    旧一時フォルダと旧バックアップを削除する。
    """
    base = os.path.dirname(sys.executable)
    old_mei = getattr(sys, "_MEIPASS", "") or ""
    event_name = f"RSC_DropClean_UpdateReady_{os.getpid()}_{time.time_ns()}"
    try:
        ev_handle = _create_named_event(event_name)
    except Exception:
        return False
    env = _clean_pyinstaller_env(os.environ.copy())
    for key in (*_LEGACY_HANDOFF_ENV, UPDATE_ENV_RELAUNCHED):
        env.pop(key, None)
    env[UPDATE_ENV_RELAUNCHED] = "1"
    cmd = [
        sys.executable,
        UPDATE_ARG_APPLY,
        str(os.getpid()),
        "0",
        old_mei if old_mei else "-",
        event_name,
    ]
    proc = None
    signaled = False
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=base,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + max(0.1, timeout)
        while True:
            if proc.poll() is not None:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            wait_ms = int(min(0.1, remaining) * 1000)
            if _wait_named_event(ev_handle, max(1, wait_ms)):
                signaled = proc.poll() is None
                break
    except Exception:
        signaled = False
    finally:
        _close_named_event(ev_handle)
    if signaled:
        # 現在のプロセスは直ちに終了（新プロセスが旧PID終了を確認して後片付けする）
        os._exit(0)
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            pass
    return False


def _parse_pid(raw) -> int:
    try:
        pid = int(raw)
        return pid if pid > 0 else 0
    except (TypeError, ValueError):
        return 0


def _wait_process_exit(pid: int, timeout: float) -> bool:
    """指定PIDのプロセス終了をOS待機で確認する。既に終了していればTrue。"""
    try:
        proc = psutil.Process(pid)
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        return True
    try:
        proc.wait(timeout=max(0.1, timeout))
        return True
    except psutil.TimeoutExpired:
        return False
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        return True


def _terminate_pid_in_base(pid: int, base_dir: str, timeout: float = 3.0) -> bool:
    """
    指定PIDがアプリフォルダ内のDropClean系EXEであれば終了し、終了を確認する。
    別アプリのPIDを誤って終了しないためのパス検証付き。
    """
    if not pid or pid == os.getpid():
        return False
    base_norm = _norm_path(base_dir)
    try:
        proc = psutil.Process(pid)
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        return True
    try:
        exe = proc.exe()
    except psutil.NoSuchProcess:
        return True
    except (psutil.AccessDenied, psutil.ZombieProcess, OSError):
        return False
    if not exe:
        return False
    exe_norm = _norm_path(exe)
    if _norm_path(os.path.dirname(exe_norm)) != base_norm:
        return False
    low = os.path.basename(exe_norm).lower()
    if not (low.startswith("dropclean") and low.endswith(".exe")):
        return False
    try:
        _terminate_process(proc, timeout=timeout)
    except Exception:
        return False
    try:
        proc.wait(timeout=1.0)
    except (psutil.NoSuchProcess, psutil.ZombieProcess):
        return True
    except psutil.TimeoutExpired:
        return False
    except psutil.AccessDenied:
        return False
    try:
        return not proc.is_running()
    except Exception:
        return True


def _self_and_bootloader_pids():
    pids = {os.getpid()}
    try:
        pids.add(os.getppid())
    except Exception:
        pass
    return pids


def _terminate_other_instances(base_dir: str, exclude_pids=None) -> list:
    """同じフォルダで動いている他のDropClean*.exeプロセスを終了する（自分と自ブートローダーは除外）。"""
    base_norm = _norm_path(base_dir)
    skip = set(exclude_pids or ()) | _self_and_bootloader_pids()
    killed = []
    try:
        iterator = psutil.process_iter(["pid"])
    except Exception:
        return killed
    for proc in iterator:
        try:
            pid = proc.pid
            if not pid or pid in skip:
                continue
            try:
                exe = proc.exe()
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
                continue
            if not exe:
                continue
            exe_norm = _norm_path(exe)
            if _norm_path(os.path.dirname(exe_norm)) != base_norm:
                continue
            low = os.path.basename(exe_norm).lower()
            if not (low.startswith("dropclean") and low.endswith(".exe")):
                continue
            if _terminate_process(proc, timeout=2.0):
                killed.append(pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return killed


def _terminate_bootloader_parent_for_self() -> bool:
    """
    PyInstaller onefileの親ブートローダーを終了する。
    親が残ると終了時に一時フォルダ削除警告を出して `.old.exe` 等をロックするため、
    更新成功時に旧EXE側から明示的に終了する（一時フォルダは新EXEが削除する）。
    """
    if not getattr(sys, "frozen", False):
        return False
    try:
        pid = os.getppid()
        base = os.path.dirname(sys.executable)
    except Exception:
        return False
    return _terminate_pid_in_base(pid, base, timeout=3.0)


def _replace_running_staging_with_target(staging_path: str, target_path: str,
                                         timeout: float = UPDATE_FINALIZE_TIMEOUT) -> bool:
    """
    実行中のステージングEXE(DropClean.new.exe)を DropClean.exe へ原子的に置換する。
    Windowsでは実行中EXEのrenameが可能。ロック等があれば期限まで条件確認を繰り返す。
    """
    staging = os.path.abspath(staging_path)
    target = os.path.abspath(target_path)
    if _norm_path(staging) == _norm_path(target):
        return True
    try:
        expected_size = os.path.getsize(staging)
    except OSError:
        return False
    deadline = time.monotonic() + max(0.1, timeout)
    while True:
        try:
            os.replace(staging, target)
        except OSError:
            pass
        else:
            try:
                if os.path.isfile(target) and os.path.getsize(target) == expected_size:
                    return True
            except OSError:
                pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.2)


def _finalize_new_update(base_dir: str, handoff: dict, current_exe: str, target_exe: str,
                         wait_old_timeout: float = 15.0,
                         replace_timeout: float = UPDATE_FINALIZE_TIMEOUT,
                         cleanup_timeout: float = 10.0) -> dict:
    """
    新EXE側の更新確定処理:
      1. 旧Pythonプロセスの終了をOS待機で確認（タイムアウト時のみパス検証付きで終了）
      2. 旧親ブートローダーが残っていれば終了
      3. 実行中の自分自身(ステージングEXE)を DropClean.exe に原子的置換し確認
      4. 旧一時フォルダ(_MEI*)を削除し確認
    """
    handoff = handoff or {}
    old_pid = _parse_pid(handoff.get(HANDOFF_OLD_PID))
    boot_pid = _parse_pid(handoff.get(HANDOFF_OLD_BOOTLOADER_PID))
    old_mei = handoff.get(HANDOFF_OLD_MEI)
    if old_pid and old_pid != os.getpid():
        if not _wait_process_exit(old_pid, wait_old_timeout):
            _terminate_pid_in_base(old_pid, base_dir, timeout=3.0)
    if boot_pid and boot_pid != os.getpid():
        _terminate_pid_in_base(boot_pid, base_dir, timeout=3.0)
    # 別インスタンスが同フォルダのEXEをロックしている場合に備えて終了させる
    _terminate_other_instances(base_dir)
    replace_ok = _replace_running_staging_with_target(current_exe, target_exe, replace_timeout)
    current_mei = getattr(sys, "_MEIPASS", "") or ""
    old_mei_is_self = bool(old_mei) and _norm_path(old_mei) == _norm_path(current_mei)
    cleanup_ok = True
    if not old_mei_is_self:
        cleanup_ok = _cleanup_old_mei(old_mei, timeout=cleanup_timeout)
    remaining_backups = _remove_old_backup_files(base_dir)
    if not cleanup_ok or remaining_backups:
        deadline = time.monotonic() + max(0.5, cleanup_timeout)
        while (not cleanup_ok or remaining_backups) and time.monotonic() < deadline:
            _kill_old_update_processes(base_dir, handoff)
            time.sleep(0.2)
            if not old_mei_is_self:
                cleanup_ok = _cleanup_old_mei(old_mei, timeout=1.0)
            remaining_backups = _remove_old_backup_files(base_dir)
    if old_mei_is_self:
        cleanup_ok = True
    return {"replace_ok": replace_ok, "cleanup_ok": bool(cleanup_ok and not remaining_backups)}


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
    """旧版(v1.0.5〜v1.0.29)が環境変数で渡す更新ハンドオフを互換用に取り出す。"""
    handoff = {}
    for env_key, handoff_key in _LEGACY_HANDOFF_ENV.items():
        val = os.environ.pop(env_key, None)
        if val:
            handoff[handoff_key] = val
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
    for key in (HANDOFF_OLD_PID, HANDOFF_OLD_BOOTLOADER_PID):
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


def _cleanup_old_mei(mei_path: str, timeout: float = 5.0) -> bool:
    """
    更新前に使っていたPyInstaller一時フォルダ(_MEI*)を安全な範囲で削除し、
    実際に消えたことを確認する。ロック等で残る場合は期限まで再確認する。
    """
    try:
        if not mei_path:
            return True
        p = os.path.abspath(mei_path)
        temp = os.path.abspath(tempfile.gettempdir())
        if os.path.dirname(p) != temp or not os.path.basename(p).startswith("_MEI"):
            return True
        deadline = time.monotonic() + max(0.1, timeout)
        while os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
            if not os.path.exists(p):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.2)
        return True
    except Exception:
        return False


def _cleanup_stale_update_files(base_dir: str, handoff: dict = None,
                                timeout: float = UPDATE_CLEANUP_TIMEOUT):
    """
    【旧方式からの移行用】更新後の後片付け。
    旧バックアップ(.old*.exe)の削除を、単純な固定回数待ちではなく
    「削除できたか」「ロックしている旧プロセスが残っているか」を確認しながら
    期限まで処理する。最後まで残った場合はそのパス一覧を返す。
    """
    handoff = dict(handoff or {})
    old_mei = handoff.get(HANDOFF_OLD_MEI)
    # 現在実行中の自分自身の一時フォルダは削除対象にしない
    current_mei = getattr(sys, "_MEIPASS", "") or ""
    if old_mei and _norm_path(old_mei) == _norm_path(current_mei):
        old_mei = None
    deadline = time.monotonic() + max(0.1, timeout)
    remaining = _remove_old_backup_files(base_dir)
    while (remaining or (old_mei and os.path.isdir(old_mei))) and time.monotonic() < deadline:
        _kill_old_update_processes(base_dir, handoff)
        handoff = {}
        time.sleep(0.2)
        remaining = _remove_old_backup_files(base_dir)
        if old_mei and os.path.isdir(old_mei):
            _cleanup_old_mei(old_mei, timeout=0.5)
    if old_mei:
        _cleanup_old_mei(old_mei, timeout=min(5.0, max(0.1, timeout)))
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
OFF_TYPE = 0x04     # 2バイト: ドロップ種別(0=NORMAL,1=RARE,2=UNIQUE,3=LITTLE_GOOD,4=SUPER_UNIQUE,5=PRINCESS_WEAPON)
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
PID_PINNED_NOTICE_MS = 3000  # 画面クリックでPID固定した時のメッセージ表示時間(ミリ秒)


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


def _canvas_round_rect(canvas: tk.Canvas, x1, y1, x2, y2, r, **kwargs):
    r = max(0, min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    pts = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, splinesteps=10, **kwargs)


class SlimScrollbar(tk.Canvas):
    """テーマに馴染む細いスクロールバー。"""

    def __init__(self, parent, command, surface: str = "panel", width: int = 6):
        self._command = command
        self._surface = surface
        self._first = 0.0
        self._last = 1.0
        self._drag = None
        c = ui_theme.colors()
        super().__init__(parent, width=width, height=1, highlightthickness=0, bd=0, bg=c[surface], cursor="arrow")
        self._width = width
        self.bind("<Configure>", lambda _e: self._redraw())
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", lambda _e: setattr(self, "_drag", None))
        ui_theme.subscribe(self._on_theme)
        self._redraw()

    def _on_theme(self):
        try:
            self.configure(bg=ui_theme.colors()[self._surface])
            self._redraw()
        except tk.TclError:
            pass

    def set(self, first, last):
        try:
            self._first = max(0.0, min(1.0, float(first)))
            self._last = max(0.0, min(1.0, float(last)))
            self._redraw()
        except (tk.TclError, ValueError):
            pass

    def _thumb_coords(self):
        h = max(1, self.winfo_height())
        if self._last - self._first >= 0.999:
            return None
        y1 = self._first * h + 2
        y2 = self._last * h - 2
        if y2 - y1 < 16:
            mid = (y1 + y2) / 2.0
            y1, y2 = mid - 8, mid + 8
        return max(1, y1), min(h - 1, y2)

    def _redraw(self):
        try:
            self.delete("all")
            coords = self._thumb_coords()
            if coords is None:
                return
            c = ui_theme.colors()
            x = self._width / 2.0
            self.create_line(x, coords[0], x, coords[1], fill=c["scroll_thumb"], width=max(3, self._width - 2), capstyle="round")
        except tk.TclError:
            pass

    def _on_press(self, event):
        coords = self._thumb_coords()
        if coords is None:
            return
        if coords[0] <= event.y <= coords[1]:
            self._drag = (event.y, self._first)
        else:
            h = max(1, self.winfo_height())
            try:
                self._command("moveto", max(0.0, min(1.0, event.y / h - (self._last - self._first) / 2)))
            except tk.TclError:
                pass

    def _on_drag(self, event):
        if self._drag is None:
            return
        y0, first0 = self._drag
        h = max(1, self.winfo_height())
        try:
            self._command("moveto", max(0.0, min(1.0, first0 + (event.y - y0) / h)))
        except tk.TclError:
            pass


class DropListView(tk.Frame):
    """コンパクトなドロップリスト(Canvas描画・角丸行・レア色アクセント・オプションチップ)。"""

    ROW_H = 26
    ROW_GAP = 2
    OPT_LINE_H = 16
    OPT_MAX_CHARS = 8
    MAX_ROWS = 500

    def __init__(self, parent, height: int = 148):
        c = ui_theme.colors()
        super().__init__(parent, bg=c["panel"])
        self._height = height
        self.rows = []
        self.hover_index = None
        self.selected_index = None
        self._row_bounds = []
        self._cfg_after = None
        self._configured_once = False
        self.canvas = tk.Canvas(self, width=1, height=height, bg=c["panel"], highlightthickness=0, bd=0)
        self.vsb = SlimScrollbar(self, self.canvas.yview, surface="panel", width=6)
        self.canvas.configure(yscrollcommand=self.vsb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.vsb.pack(side="right", fill="y", padx=(3, 0))
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self._apply_theme()
        ui_theme.subscribe(self._apply_theme)

    def _on_canvas_configure(self, _e=None):
        if not self._configured_once:
            self._configured_once = True
            self._redraw()
            return
        # リサイズ中は行レイアウト再計算が重いので、落ち着いてから1回だけ再描画する
        if self._cfg_after is not None:
            try:
                self.after_cancel(self._cfg_after)
            except tk.TclError:
                pass
        try:
            self._cfg_after = self.after(60, self._flush_canvas_configure)
        except tk.TclError:
            self._cfg_after = None

    def _flush_canvas_configure(self):
        self._cfg_after = None
        try:
            self._redraw()
        except tk.TclError:
            pass

    def _apply_theme(self):
        try:
            c = ui_theme.colors()
            self.configure(bg=c["panel"])
            self.canvas.configure(bg=c["panel"])
            self._redraw()
        except tk.TclError:
            pass

    def set_rows(self, rows):
        self.rows = list(rows[-self.MAX_ROWS:])
        self._redraw()
        try:
            self.canvas.yview_moveto(1.0)
        except tk.TclError:
            pass

    def add_drop(self, row: dict):
        self.rows.append(row)
        if len(self.rows) > self.MAX_ROWS:
            self.rows = self.rows[-self.MAX_ROWS:]
            if self.selected_index is not None:
                self.selected_index = max(0, self.selected_index - 1)
        self._redraw()
        try:
            self.canvas.yview_moveto(1.0)
        except tk.TclError:
            pass

    def _on_wheel(self, event):
        try:
            self.canvas.yview_scroll(int(-event.delta / 120), "units")
        except tk.TclError:
            pass

    def _row_at(self, y):
        try:
            cy = self.canvas.canvasy(y)
        except tk.TclError:
            cy = y
        for y1, y2, idx in self._row_bounds:
            if y1 <= cy < y2:
                return idx
        return None

    def _on_motion(self, event):
        idx = self._row_at(event.y)
        if idx != self.hover_index:
            self.hover_index = idx
            self.canvas.configure(cursor="hand2" if idx is not None else "")
            self._redraw()

    def _on_leave(self, _e=None):
        if self.hover_index is not None:
            self.hover_index = None
            self.canvas.configure(cursor="")
            self._redraw()

    def _on_click(self, event):
        idx = self._row_at(event.y)
        if idx is not None:
            self.selected_index = idx
            self._redraw()

    def _fit_text(self, font, text, max_width):
        if max_width <= 4:
            return ""
        if font.measure(text) <= max_width:
            return text
        t = text
        while len(t) > 1 and font.measure(t + "…") > max_width:
            t = t[:-1]
        return t + "…" if t else ""

    def _draw_chip(self, cv, cx, cy, cw, text, c, f):
        _canvas_round_rect(cv, cx, cy - 6, cx + cw, cy + 6, 4,
                           fill=c["chip_bg"], outline=c["chip_border"], width=1)
        cv.create_text(cx + cw / 2.0, cy, text=text, anchor="center",
                       fill=c["chip_text"], font=f["chip"])

    def _redraw(self):
        try:
            cv = self.canvas
            w = max(300, cv.winfo_width())
            c = ui_theme.colors()
            f = ui_theme.fonts(self)
            cv.delete("all")
            self._row_bounds = []
            if not self.rows:
                cv.create_text(w / 2.0, self._height / 2.0, text=i18n.t("drop_list_empty"),
                               fill=c["dim"], font=f["small"])
                cv.configure(scrollregion=(0, 0, w, self._height))
                return
            time_x = 10
            item_x = 60
            # 最小幅(キャンバス幅401px)では従来の上限を維持し、
            # ウィンドウを広げた分をアイテム名列とオプション列へ配分する。
            extra = max(0, w - 401)
            item_max = 112 + int(extra * 0.45)
            opt_x = item_x + item_max + 8
            opt_char_limit = self.OPT_MAX_CHARS + int(extra / 20)
            right_x = w - 5
            max_line_w = max(40, right_x - opt_x)
            cb = getattr(self, "on_columns_changed", None)
            if cb is not None:
                try:
                    cb(opt_x)
                except Exception:
                    pass
            y = 3
            for i, row in enumerate(self.rows):
                y1 = y
                item_text = self._fit_text(f["list_bold"], str(row.get("item", "")), item_max)
                opts = [str(o) for o in (row.get("options") or []) if str(o)]
                chip_specs = []
                for opt in opts:
                    shown = opt if len(opt) <= opt_char_limit else opt[:opt_char_limit] + "…"
                    text = self._fit_text(f["chip"], shown, max(24, max_line_w - 10))
                    cw = max(22, f["chip"].measure(text) + 10)
                    chip_specs.append((text, cw))
                opt_lines = []
                if chip_specs:
                    line = []
                    line_w = 0
                    for text, cw in chip_specs:
                        if line and line_w + 3 + cw > max_line_w:
                            opt_lines.append(line)
                            line = []
                            line_w = 0
                        line.append((text, cw))
                        line_w += cw + (3 if len(line) > 1 else 0)
                    if line:
                        opt_lines.append(line)
                extra_lines = max(0, len(opt_lines) - 1)
                row_h = self.ROW_H + extra_lines * self.OPT_LINE_H
                y2 = y1 + row_h
                hovered = (i == self.hover_index)
                selected = (i == self.selected_index)
                if selected:
                    fill = c["row_selected"]
                    outline = c["row_hover_border"]
                elif hovered:
                    fill = c["row_hover"]
                    outline = c["row_hover_border"]
                elif i % 2 == 1:
                    fill = c["row_alt"]
                    outline = ""
                else:
                    fill = c["panel"]
                    outline = ""
                _canvas_round_rect(cv, 2, y1, w - 2, y2, 4, fill=fill,
                                   outline=outline, width=1 if outline else 0)
                rk = row.get("rarity", "normal")
                accent = None
                if rk == "rare":
                    accent = c["accent"]
                elif rk == "unique":
                    accent = c["gold"]
                elif rk == "super":
                    accent = c["super_text"]
                if accent:
                    cv.create_line(6, y1 + 7, 6, y2 - 7, fill=accent, width=2, capstyle="round")
                cy = y1 + self.ROW_H / 2.0
                cv.create_text(time_x, cy, text=row.get("time", ""), anchor="w",
                               fill=c["dim"], font=f["tiny"])
                item_color = c["text"]
                if rk == "rare":
                    item_color = c["rare_text"]
                elif rk == "unique":
                    item_color = c["unique_text"]
                elif rk == "super":
                    item_color = c["super_text"]
                cv.create_text(item_x, cy, text=item_text,
                               anchor="w", fill=item_color, font=f["list_bold"])
                if not opts:
                    cv.create_text(opt_x + 2, cy, text="—", anchor="w", fill=c["dim"], font=f["tiny"])
                else:
                    for li, line in enumerate(opt_lines):
                        line_cy = cy + li * self.OPT_LINE_H
                        cx = opt_x
                        for text, cw in line:
                            self._draw_chip(cv, cx, line_cy, cw, text, c, f)
                            cx += cw + 3
                self._row_bounds.append((y1, y2, i))
                y = y2 + self.ROW_GAP
            total_h = (y - self.ROW_GAP) + 3
            cv.configure(scrollregion=(0, 0, w, max(total_h, self._height)))
        except tk.TclError:
            pass


def _rarity_from_type(dtype: int) -> str:
    if dtype in (4, 5):
        return "super"
    if dtype == 2:
        return "unique"
    if dtype in (1, 3):
        return "rare"
    return "normal"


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
        # prefix(オプション)ID -> 表示名。
        # lua(special_prefixNames.lua、言語別) → item.datのprefix定義内first名
        # (raw_prefix_names、lua未更新の639以降等) → #ID の順でフォールバックする。
        # ドロップスロット +0x24/+0x26/+0x28 のオプションIDをログ表示するために使う。
        self.prefix_names_map: dict = {}
        self.raw_prefix_names: dict = {}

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
            self.raw_prefix_names = load_item_prefix_names(self.item_loader.resolve_path())
            return len(self.ordered_items), None
        except FileNotFoundError:
            self.ordered_items = []
            self.raw_item_names = {}
            self.prefix_names_map = {}
            self.raw_prefix_names = {}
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
                 新規に出現した表示中アイテムの (id, X座標, Y座標, slot, アドレス, オプションIDリスト, 種別) リスト)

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
                # slot番号・実アドレス・種別も一緒に返す(検証・表示用)。
                dtype = struct.unpack_from("<H", buf, base + OFF_TYPE)[0]
                new_visible.append((item_id, x_raw // DISPLAY_X_DIV, y_raw // DISPLAY_Y_DIV, slot, data_start + base, options, dtype))
            self.slot_last_item_id[slot] = item_id

        return hidden_count, new_visible


# ══════════════════════════════════════════════════════════════════════════
# GUI
# ══════════════════════════════════════════════════════════════════════════
class DropCleanEngineGUI:
    def __init__(self, root: tk.Tk, *, allow_multiple: bool = False, update_handoff: dict = None):
        self.root = root
        self._allow_multiple = bool(allow_multiple)
        self.root.title(f"{i18n.t('engine_title')} V{APP_VERSION}")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.core = EngineCore()
        ui_theme.set_theme(self.core.settings.theme)
        ui_theme.apply_root_theme(root)
        self._status_kind = "idle"
        self.drop_rows = []
        ui_theme.subscribe(self._apply_theme)
        self.log_queue: "queue.Queue" = queue.Queue()
        self.stop_event = threading.Event()
        self.worker_thread: threading.Thread = None
        self.attached_pid = None

        self.window_picker = WindowPicker()
        self._pid_picker_active = False
        self._pid_picker_last_state = False
        self._pid_picker_after_id = None
        self._pid_pinned_after_id = None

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
        self._update_handoff = dict(update_handoff or {})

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
        self.root.minsize(440, 0)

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
            if self._update_handoff.get(HANDOFF_READY_EVENT):
                # 新方式: 新EXE側として起動確認を旧EXEへ通知し、旧EXE終了後に
                # 実行中の自分自身をDropClean.exeへ置換する
                self._start_new_update_finalize()
            elif self._update_handoff or _old_backup_files(self.core.base_dir):
                # 旧方式(v1.0.3以前)からの移行時のみ: 旧バックアップ等を条件確認しながら掃除
                self._start_post_update_cleanup()
            self.root.after(800, self._start_update_check)
        self.root.after(100, self._poll_update_queue)

    def _on_drop_columns_changed(self, opt_x):
        lbl = getattr(self, "_drops_header_opt", None)
        if lbl is None:
            return
        try:
            lbl.place_configure(x=opt_x)
        except tk.TclError:
            pass

    # ── UI構築 ──
    def _build_ui(self):
        pad = 8
        self._pad = pad
        c = ui_theme.colors()
        f = ui_theme.fonts(self.root)
        self.root.configure(bg=c["bg"])

        # 対象プロセス
        self.card_proc = ui_theme.RoundedCard(self.root, padding=7)
        self.card_proc.pack(fill="x", padx=pad, pady=(8, 3))
        row = self.card_proc.body
        ui_theme.ThemedLabel(row, text=i18n.t("target_process_frame"), fg_key="muted",
                             bg_key="panel", font=f["small"]).pack(side="left", padx=(1, 5))
        self.process_var = tk.StringVar()
        self.process_combo = ttk.Combobox(row, textvariable=self.process_var, state="readonly", width=20)
        self.process_combo.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.refresh_btn = ui_theme.GlassButton(
            row, i18n.t("refresh_btn"), self._refresh_processes,
            height=28, padx=10, surface="panel", font_key="small",
        )
        self.refresh_btn.pack(side="left", padx=(0, 4))
        self.pick_pid_btn = ui_theme.GlassButton(
            row, i18n.t("pick_pid_btn"), self._on_pick_pid_click,
            height=28, padx=10, surface="panel", font_key="small",
            tooltip=lambda: i18n.t("pick_pid_tooltip"),
        )
        self.pick_pid_btn.pack(side="left")

        # 開始/停止/状態
        self.card_ctrl = ui_theme.RoundedCard(self.root, padding=7)
        self.card_ctrl.pack(fill="x", padx=pad, pady=3)
        row = self.card_ctrl.body
        self.start_btn = ui_theme.GlassButton(
            row, i18n.t("start_btn"), self._on_start, style="primary",
            height=28, padx=10, surface="panel", font_key="button_primary",
        )
        self.start_btn.pack(side="left")
        self.stop_btn = ui_theme.GlassButton(
            row, i18n.t("stop_btn"), self._on_stop, style="normal",
            height=28, padx=10, surface="panel", font_key="small",
        )
        self.stop_btn.config(state="disabled")
        self.stop_btn.pack(side="left", padx=(6, 0))
        self.theme_btn = ui_theme.GlassButton(
            row, "", self._toggle_theme,
            height=28, padx=0, min_width=28, surface="panel", font_key="small",
            icon=self._theme_icon(),
            tooltip=lambda: i18n.t("theme_to_light") if ui_theme.current() == "dark" else i18n.t("theme_to_dark"),
        )
        self.theme_btn.pack(side="right")
        self.status_var = tk.StringVar(value=i18n.t("not_attached"))
        self.status_label = tk.Label(row, textvariable=self.status_var, bg=c["panel"],
                                     fg=c["muted"], font=f["small"], anchor="w")
        self.status_label.pack(side="left", padx=(8, 0))

        # 選択中DC・非表示件数・DC設定
        self.card_profile = ui_theme.RoundedCard(self.root, padding=7)
        self.card_profile.pack(fill="x", padx=pad, pady=3)
        frame_info = self.card_profile.body
        ui_theme.ThemedLabel(frame_info, text=i18n.t("selected_dc_label"), fg_key="text",
                             bg_key="panel", font=f["small_bold"]).pack(side="left")
        self.profile_badge = ui_theme.FlatBadge(
            frame_info, "-", height=21, radius=3, padx=8, surface="panel", font_key="small_bold",
        )
        self.profile_badge.pack(side="left", padx=(4, 0))
        self.hide_count_var = tk.StringVar(value=i18n.t("hide_count_dash"))
        ui_theme.ThemedLabel(frame_info, textvariable=self.hide_count_var, fg_key="muted",
                             bg_key="panel", font=f["small"]).pack(side="left", padx=(10, 0))
        self.dc_settings_btn = ui_theme.GlassButton(
            frame_info, i18n.t("open_dc_settings_btn"), self._open_settings,
            height=28, padx=10, surface="panel", font_key="small",
        )
        self.dc_settings_btn.pack(side="right")

        # ドロップリスト開閉ボタン(通常ボタンサイズ・左寄せ)
        # 日本語版のみ、ボタンの右にLua未翻訳アイテムの注意書きを出す
        self._log_expanded = False
        self._expanded_height = None
        log_row = ui_theme.ThemedFrame(self.root, bg_key="bg")
        log_row.pack(fill="x", padx=pad + 1, pady=(3, 0))
        self.log_toggle_btn = ui_theme.GlassButton(
            log_row, self._log_toggle_text(), self._toggle_log,
            height=28, padx=10, surface="bg", font_key="small",
        )
        self.log_toggle_btn.pack(side="left")
        if i18n.get_language() == "ja":
            ui_theme.ThemedLabel(log_row, text=i18n.t("drop_list_lua_note"),
                                 fg_key="muted", bg_key="bg",
                                 font=f["small"]).pack(side="left", padx=(8, 0))

        # 展開パネル(ドロップリスト)
        self.list_card = ui_theme.RoundedCard(self.root, padding=7)
        body = self.list_card.body
        self._drops_view = ui_theme.ThemedFrame(body, bg_key="panel")
        header = ui_theme.ThemedFrame(self._drops_view, bg_key="panel", height=16)
        header.pack(fill="x", padx=2, pady=(0, 2))
        header.pack_propagate(False)
        lbl_time = ui_theme.ThemedLabel(header, text=i18n.t("col_time"), fg_key="dim",
                                        bg_key="panel", font=f["tiny_bold"])
        lbl_time.place(x=10, rely=0.5, anchor="w")
        lbl_item = ui_theme.ThemedLabel(header, text=i18n.t("col_item"), fg_key="table_head",
                                        bg_key="panel", font=f["tiny_bold"])
        lbl_item.place(x=60, rely=0.5, anchor="w")
        lbl_opt = ui_theme.ThemedLabel(header, text=i18n.t("col_opt"), fg_key="table_head",
                                       bg_key="panel", font=f["tiny_bold"])
        lbl_opt.place(x=180, rely=0.5, anchor="w")
        self._drops_header_opt = lbl_opt

        self.drop_list = DropListView(self._drops_view, height=148)
        self.drop_list.on_columns_changed = self._on_drop_columns_changed
        self._drops_view.pack(fill="x")
        self.drop_list.pack(fill="x")

    def _theme_icon(self) -> str:
        return "moon" if ui_theme.current() == "dark" else "sun"

    def _apply_theme(self):
        try:
            c = ui_theme.colors()
            self.root.configure(bg=c["bg"])
            ui_theme.apply_ttk_style(self.root)
            if hasattr(self, "status_label"):
                self._set_status(self.status_var.get(), self._status_kind)
            if hasattr(self, "theme_btn"):
                self.theme_btn.config(icon=self._theme_icon())
        except tk.TclError:
            pass

    def _toggle_theme(self):
        ui_theme.toggle()
        self.core.settings.theme = ui_theme.current()
        self.core.settings.save()

    def _log_toggle_text(self) -> str:
        return i18n.t("drop_list_hide") if self._log_expanded else i18n.t("drop_list_show")

    def _toggle_log(self):
        self._log_expanded = not self._log_expanded
        if self._log_expanded:
            self.list_card.pack(fill="both", expand=True, padx=self._pad, pady=(4, self._pad))
            self.root.update_idletasks()
        else:
            self._expanded_height = self.root.winfo_height()
            self.list_card.pack_forget()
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

        self._cancel_pid_pinned_notice()
        self._pid_picker_active = True
        self._pid_picker_last_state = False
        self.pick_pid_btn.config(text=i18n.t("pick_pid_waiting_btn"))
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
        self._show_pid_pinned_notice(entry)

    def _cancel_pid_pinned_notice(self):
        if self._pid_pinned_after_id is not None:
            try:
                self.root.after_cancel(self._pid_pinned_after_id)
            except tk.TclError:
                pass
            self._pid_pinned_after_id = None

    def _show_pid_pinned_notice(self, entry: str):
        self._cancel_pid_pinned_notice()
        self._set_status(i18n.t("pid_pinned", entry=entry), self.COLOR_NOTICE, bold=True)
        self._pid_pinned_after_id = self.root.after(
            PID_PINNED_NOTICE_MS, self._expire_pid_pinned_notice
        )

    def _expire_pid_pinned_notice(self):
        self._pid_pinned_after_id = None
        # 3秒経過前に「開始」やピッカー操作で状態が変わっていたら上書きしない
        if self._status_kind != self.COLOR_NOTICE:
            return
        if self._pid_picker_active or (self.worker_thread is not None and self.worker_thread.is_alive()):
            return
        self._set_status(i18n.t("not_attached"), self.COLOR_IDLE)

    # ── 開始/停止 ──
    def _on_start(self):
        if self.worker_thread is not None and self.worker_thread.is_alive():
            return
        if self._pid_picker_active:
            self._log(i18n.t("cannot_start_while_picking"))
            return

        self._cancel_pid_pinned_notice()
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
        self._cancel_pid_pinned_notice()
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
                ordered_items=self.core.ordered_items,
                names_map=self.core.names_map,
            )
        except Exception as e:
            detail = f"{type(e).__name__}: {e}\n\n{traceback.format_exc()}"
            try:
                self._settings_win.destroy()
            except tk.TclError:
                pass
            self._settings_win = None
            messagebox.showerror(i18n.t("error_title"), i18n.t("settings_open_failed", err=detail))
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

        self._cancel_pid_pinned_notice()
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
        self.profile_badge.set_text(name)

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
                for item_id, x, y, slot, addr, options, dtype in new_visible:
                    # lua翻訳名 → item.datの生名 → ID:xxxx の順でフォールバック
                    name = (self.core.names_map.get(item_id)
                            or self.core.raw_item_names.get(item_id)
                            or f"ID:{item_id}")
                    opt_names = []
                    for opt_id in options:
                        # lua翻訳名 → item.datのprefix定義内first名 → #ID の順でフォールバック
                        opt_name = (self.core.prefix_names_map.get(opt_id)
                                    or self.core.raw_prefix_names.get(opt_id))
                        if opt_name:
                            opt_name = opt_name.strip()
                            if opt_name.startswith("[") and opt_name.endswith("]"):
                                opt_name = opt_name[1:-1]
                            opt_names.append(opt_name)
                        else:
                            opt_names.append(f"#{opt_id}")
                    payload = {
                        "time": time.strftime("%H:%M:%S"),
                        "x": x, "y": y, "item": name,
                        "options": opt_names,
                        "rarity": _rarity_from_type(dtype),
                    }
                    self.log_queue.put("__DROP__" + json.dumps(payload, ensure_ascii=False))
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
            elif msg.startswith("__DROP__"):
                try:
                    row = json.loads(msg[len("__DROP__"):])
                    self.drop_rows.append(row)
                    if len(self.drop_rows) > DropListView.MAX_ROWS:
                        self.drop_rows = self.drop_rows[-DropListView.MAX_ROWS:]
                    self.drop_list.add_drop(row)
                except Exception:
                    pass
            elif msg.startswith("__LOG__"):
                self._log(msg[len("__LOG__"):])
            else:
                self._log(msg)
        self.root.after(100, self._poll_log_queue)

    # ── アプリ内アップデート(GitHub Releases) ──
    @staticmethod
    def _updater_enabled() -> bool:
        """自動アップデートは配布用EXE(frozen)でのみ有効。"""
        return bool(getattr(sys, "frozen", False))

    def _cleanup_update_leftovers(self):
        """
        起動時の更新残骸処理:
          - DL途中の .part / 未適用の .update を削除
          - 失敗して残ったステージングEXE(現在実行中の自分自身は除く)を削除
          - 旧方式のバックアップ(.old*.exe)は本体があれば削除、本体欠損時は復元
        """
        base = self.core.base_dir
        exe = os.path.join(base, UPDATE_ASSET_NAME)
        upd = os.path.join(base, UPDATE_FILE_NAME)
        part = os.path.join(base, UPDATE_PART_FILE_NAME)
        current_exe = sys.executable if getattr(sys, "frozen", False) else None
        for p in (part, upd):
            if os.path.isfile(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
        _remove_staging_files(base, exclude_path=current_exe)
        backups = _old_backup_files(base)
        if not os.path.isfile(exe) and backups:
            if _rename_with_retry(backups[0], exe):
                backups = _old_backup_files(base)
        if os.path.isfile(exe):
            _remove_old_backup_files(base)

    def _start_post_update_cleanup(self):
        """旧方式からの移行時: 旧バックアップ・旧プロセスをバックグラウンドで片付ける。"""
        base = self.core.base_dir
        handoff = dict(self._update_handoff)
        self._update_handoff = {}
        threading.Thread(
            target=_cleanup_stale_update_files,
            args=(base, handoff),
            daemon=True,
        ).start()

    def _start_new_update_finalize(self):
        """
        新方式の更新後処理:
        旧EXEへ「新EXEの初期化完了」を通知し、旧EXE終了後に
        ステージングEXE自身をDropClean.exeへ原子的に置換する。
        """
        event_name = self._update_handoff.get(HANDOFF_READY_EVENT)
        handoff = dict(self._update_handoff)
        self._update_handoff = {}
        if not _open_and_signal_event(event_name):
            _show_native_message(
                f"旧バージョンへの起動確認通知に失敗しました（イベント: {event_name}）。"
                "更新を確定できません。",
                i18n.t("update_error_title"),
                error=True,
            )
            self.root.after(0, self.root.destroy)
            return
        threading.Thread(
            target=self._finalize_new_update_worker,
            args=(handoff,),
            daemon=True,
        ).start()

    def _finalize_new_update_worker(self, handoff: dict):
        base = self.core.base_dir
        target = os.path.join(base, UPDATE_ASSET_NAME)
        result = _finalize_new_update(base, handoff, sys.executable, target)
        if result.get("replace_ok"):
            # 実行中EXEのパスとPyInstallerアーカイブ参照先を実際の配置先へ更新する
            # （以降の遅延import・更新確認・再更新で存在しないステージングパスを
            #   参照しないようにする）
            try:
                sys.executable = target
            except Exception:
                pass
            _rebind_pyinstaller_archive(target)
            if not self._allow_multiple:
                _acquire_single_instance_after_update(base)
        else:
            try:
                self.update_queue.put(("finalize_failed", None))
            except Exception:
                pass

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
                    self._apply_update()
                elif kind == "finalize_failed":
                    messagebox.showerror(
                        i18n.t("update_error_title"),
                        i18n.t("update_finalize_failed"),
                        parent=self.root,
                    )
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
        c = ui_theme.colors()
        f = ui_theme.fonts(self.root)
        win = tk.Toplevel(self.root)
        win.title(i18n.t("update_title"))
        win.configure(bg=c["bg"])
        win.transient(self.root)
        win.resizable(False, False)
        frame = tk.Frame(win, bg=c["bg"], padx=14, pady=14)
        frame.pack(fill="both", expand=True)
        msg = i18n.t("update_available_message", new=info["version"], current=f"v{APP_VERSION}")
        notes = _clean_release_notes(info.get("notes") or "")
        if notes:
            msg += "\n\n" + notes
        # 更新内容が長くても見切れないよう、読み取り専用テキストを内容に合わせて
        # 自動拡張する（一定行数を超えた分はスクロールバーで閲覧）。
        text_row = tk.Frame(frame, bg=c["bg"])
        text_row.pack(fill="both", expand=True)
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
            background=c["bg"],
            foreground=c["text"],
            selectbackground=c["row_selected"],
            selectforeground=c["text_strong"],
            font=f["base"],
            cursor="arrow",
        )
        txt.insert("1.0", msg)
        txt.configure(state="disabled")
        txt.pack(side="left", fill="both", expand=True)
        vsb = tk.Scrollbar(text_row, orient="vertical", command=txt.yview, width=8,
                           relief="flat", bd=0, highlightthickness=0,
                           bg=c["scroll_thumb"], troughcolor=c["scroll_trough"],
                           activebackground=c["table_head"])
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
        btn_row = tk.Frame(frame, bg=c["bg"])
        btn_row.pack(pady=(14, 0))
        result = {"ok": False}

        def on_ok():
            result["ok"] = True
            win.destroy()

        def on_cancel():
            win.destroy()

        ui_theme.GlassButton(btn_row, i18n.t("update_cancel_btn"), on_cancel,
                             height=28, padx=13, surface="bg", font_key="small").pack(side="left", padx=4)
        ui_theme.GlassButton(btn_row, i18n.t("update_ok_btn"), on_ok, style="primary",
                             height=28, padx=13, surface="bg").pack(side="left", padx=4)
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
        c = ui_theme.colors()
        f = ui_theme.fonts(self.root)
        win = tk.Toplevel(self.root)
        win.title(i18n.t("update_download_title"))
        win.configure(bg=c["bg"])
        win.transient(self.root)
        win.resizable(False, False)
        frame = tk.Frame(win, bg=c["bg"], padx=14, pady=14)
        frame.pack(fill="both", expand=True)
        tk.Label(frame, text=i18n.t("update_downloading_label", version=info["version"]),
                 bg=c["bg"], fg=c["text"], font=f["base"]).pack(anchor="w")
        self._update_progress_label = tk.Label(frame, text=i18n.t("update_progress_start"),
                                               bg=c["bg"], fg=c["muted"], font=f["small"])
        self._update_progress_label.pack(anchor="w", pady=(8, 4))
        bar = ttk.Progressbar(frame, length=380, maximum=100, mode="determinate")
        bar.pack(fill="x")
        self._update_progress_bar = bar
        btn_row = tk.Frame(frame, bg=c["bg"])
        btn_row.pack(pady=(12, 0))

        def cancel():
            if self._update_cancel_event is not None:
                self._update_cancel_event.set()

        ui_theme.GlassButton(btn_row, i18n.t("update_progress_cancel_btn"), cancel,
                             height=28, padx=13, surface="bg", font_key="small").pack()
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
            # 更新前の事前確認: 書き込み権限と空き容量
            probe = os.path.join(base, ".dropclean_write_test")
            try:
                with open(probe, "wb") as pf:
                    pf.write(b"x")
                os.remove(probe)
            except OSError:
                try:
                    if os.path.exists(probe):
                        os.remove(probe)
                except OSError:
                    pass
                raise RuntimeError(i18n.t("update_write_permission_failed", path=base))
            if total:
                required = total + 1024 * 1024
                free = shutil.disk_usage(base).free
                if free < required:
                    raise RuntimeError(i18n.t("update_insufficient_space", needed=required, free=free))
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
                f.seek(0x3C)
                off_raw = f.read(4)
                if len(off_raw) != 4:
                    raise RuntimeError(i18n.t("update_verify_not_exe"))
                pe_off = struct.unpack("<I", off_raw)[0]
                f.seek(pe_off)
                if f.read(4) != b"PE\x00\x00":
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

    def _set_update_progress_applying(self):
        try:
            if self._update_progress_win is not None and self._update_progress_win.winfo_exists():
                if self._update_progress_label is not None:
                    self._update_progress_label.config(text=i18n.t("update_applying_message"))
                if self._update_progress_bar is not None:
                    self._update_progress_bar.config(mode="indeterminate")
                    self._update_progress_bar.start(10)
        except tk.TclError:
            pass

    def _apply_update(self):
        """
        ダウンロード済みの DropClean.update を新方式で適用する:
          1. DropClean.update -> DropClean.new.exe (ステージング) へ移動
          2. ステージングEXEを起動し、新EXEの「初期化完了」イベントを待つ
          3. 確認できたら旧ブートローダーを終了して旧EXEは終了
          4. 新EXEが旧EXE終了を確認後、実行中の自分自身を DropClean.exe へ原子的置換
        実行中の DropClean.exe は置換完了まで一切変更しないため、
        起動確認に失敗しても旧EXEは無傷のまま続行できる。
        """
        base = self.core.base_dir
        upd = os.path.join(base, UPDATE_FILE_NAME)
        part = os.path.join(base, UPDATE_PART_FILE_NAME)
        staging = os.path.join(base, UPDATE_STAGING_NAME)

        if not os.path.isfile(upd):
            self._update_apply_failed(i18n.t("update_prepare_failed"))
            return
        if os.path.isfile(part):
            try:
                os.remove(part)
            except OSError:
                pass
        # 古いステージングEXEが残っていれば掃除（使用中なら別名へ）
        if os.path.exists(staging):
            try:
                os.remove(staging)
            except OSError:
                staging = os.path.join(base, f"DropClean.new.{os.getpid()}.exe")
                try:
                    if os.path.exists(staging):
                        os.remove(staging)
                except OSError:
                    self._update_apply_failed(i18n.t("update_prepare_failed"))
                    return
        # 実体を実行中EXEに触れずステージングへ移し、配置を確認
        try:
            with open(upd, "rb") as f:
                if f.read(2) != b"MZ":
                    raise OSError("not MZ")
            if not _rename_with_retry(upd, staging):
                raise OSError("rename update -> staging failed")
            if not os.path.isfile(staging) or os.path.getsize(staging) <= 0:
                raise OSError("staging missing")
        except Exception:
            try:
                if os.path.isfile(staging):
                    os.remove(staging)
            except OSError:
                pass
            self._update_apply_failed(i18n.t("update_prepare_failed"))
            return

        self.stop_event.set()
        if self.worker_thread is not None and self.worker_thread.is_alive():
            self.worker_thread.join(timeout=2.0)
        self._save_window_position_for_exit()

        event_name = f"RSC_DropClean_UpdateReady_{os.getpid()}_{time.time_ns()}"
        try:
            ev_handle = _create_named_event(event_name)
        except Exception as e:
            self._update_apply_failed(
                i18n.t("update_apply_failed_launch", err=e), staging_path=staging
            )
            return

        env = _clean_pyinstaller_env(os.environ.copy())
        for key in (*_LEGACY_HANDOFF_ENV, UPDATE_ENV_RELAUNCHED):
            env.pop(key, None)
        mei = getattr(sys, "_MEIPASS", "") or ""
        cmd = [
            staging,
            UPDATE_ARG_APPLY,
            str(os.getpid()),
            str(os.getppid()),
            str(mei) if mei else "-",
            event_name,
        ]

        try:
            # windowed EXE(コンソール無し)からの起動でも標準ハンドル不足で失敗しないよう明示的にNULへ
            proc = subprocess.Popen(
                cmd,
                cwd=base,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception as e:
            _close_named_event(ev_handle)
            self._update_apply_failed(
                i18n.t("update_apply_failed_launch", err=e), staging_path=staging
            )
            return

        self._set_update_progress_applying()
        signaled = False
        try:
            deadline = time.monotonic() + UPDATE_READY_TIMEOUT
            while True:
                if proc.poll() is not None:
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                wait_ms = int(min(0.1, remaining) * 1000)
                if _wait_named_event(ev_handle, max(1, wait_ms)):
                    signaled = True
                    break
                try:
                    self.root.update()
                except tk.TclError:
                    break
            # イベント直後に新EXEが終了していた場合は失敗として扱う
            if signaled and proc.poll() is not None:
                signaled = False
        finally:
            _close_named_event(ev_handle)

        if not signaled:
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=5)
                except Exception:
                    pass
            self._update_apply_failed(
                i18n.t(
                    "update_apply_failed_launch",
                    err=i18n.t("update_new_not_ready"),
                ),
                staging_path=staging,
            )
            return

        # 新EXEの初期化完了を確認できた。旧ブートローダーを終了してから旧EXEを終了する
        # （旧ブートローダーによる一時フォルダ削除警告を出さない）
        _terminate_bootloader_parent_for_self()
        self._close_update_progress()
        self.stop_event.set()
        self.root.after(100, self.root.destroy)

    def _update_apply_failed(self, msg: str, staging_path: str = None):
        # 失敗時は未適用の .update / .part / ステージングEXEを残さない
        base = self.core.base_dir
        paths = [
            os.path.join(base, UPDATE_FILE_NAME),
            os.path.join(base, UPDATE_PART_FILE_NAME),
            os.path.join(base, UPDATE_STAGING_NAME),
        ]
        if staging_path:
            paths.append(staging_path)
        for p in paths:
            try:
                if os.path.isfile(p):
                    os.remove(p)
            except OSError:
                pass
        self._close_update_progress()
        self._update_in_progress = False
        messagebox.showerror(i18n.t("update_error_title"), msg, parent=self.root)

    def _on_worker_stopped(self):
        self._cancel_pid_pinned_notice()
        self.start_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self.process_combo.config(state="readonly")
        self._set_status(i18n.t("not_attached"), self.COLOR_IDLE)
        self.attached_pid = None

    # ── ログ出力(ログ欄UIは撤去済みのため何もしない) ──
    def _log(self, msg: str):
        pass

    # ── ステータス表示(状態が一目で分かるよう色/太字を切り替える) ──
    COLOR_IDLE = "idle"
    COLOR_BUSY = "busy"
    COLOR_RUNNING = "running"
    COLOR_NOTICE = "notice"

    def _set_status(self, text: str, color: str = COLOR_IDLE, bold: bool = False):
        self.status_var.set(text)
        self._status_kind = color
        kind = color
        if kind in ("idle", "#333333"):
            kind = "idle"
        elif kind in ("busy", "#b8860b"):
            kind = "busy"
        elif kind in ("running", "#0057d8"):
            kind = "running"
        elif kind == "notice":
            kind = "notice"
        else:
            kind = "idle"
        c = ui_theme.colors()
        fg = {"idle": c["muted"], "busy": c["gold"], "running": c["status"], "notice": c["accent"]}[kind]
        try:
            self.status_label.config(
                bg=c["panel"], fg=fg,
                font=ui_theme.fonts(self.root)["small_bold" if kind != "idle" else "small"],
            )
        except tk.TclError:
            pass


def main():
    # 起動モード（通常／テスト用多重起動／更新適用）はここ1箇所で決める。
    # ファイル名ではモードを変えない。旧版からの更新時のみ環境変数引き継ぎを互換受理する。
    try:
        allow_multiple, cli_handoff = _parse_cli_args(sys.argv[1:])
    except ValueError as e:
        _show_native_message(str(e), "RSC Drop Clean", error=True)
        return
    legacy_handoff = _consume_update_handoff_env()
    update_handoff = cli_handoff or (
        legacy_handoff if legacy_handoff.get(HANDOFF_READY_EVENT) else None
    )
    is_update_mode = update_handoff is not None

    # 旧版の更新処理から起動され、PyInstallerの一時フォルダを再利用してしまった場合は、
    # 内部環境変数を消して新規展開のプロセスへ引き継ぐ（旧版からの一度きりの移行処理）。
    relaunched = os.environ.pop(UPDATE_ENV_RELAUNCHED, None) == "1"
    if getattr(sys, "frozen", False) and not relaunched and not _is_fresh_self_extraction():
        if _relaunch_fresh_self():
            return

    settings = AppSettings(get_base_dir())
    if settings.language in i18n.SUPPORTED_LANGUAGES:
        i18n.set_language(settings.language)
    ui_theme.set_theme(settings.theme)

    # 通常起動のみ単一インスタンスを保証する（更新モードは旧インスタンスの終了を待つため除外）
    if not is_update_mode and not allow_multiple:
        try:
            acquired = _acquire_single_instance()
        except OSError as e:
            _show_native_message(
                f"単一インスタンスの初期化に失敗しました: {type(e).__name__}: {e}",
                i18n.t("engine_title"),
                error=True,
            )
            return
        if not acquired:
            # 既存ウィンドウには触らず、多重起動の警告ダイアログだけを表示して終了する
            _show_native_message(
                i18n.t("already_running"), i18n.t("engine_title"), warning=True,
            )
            return

    # 初回起動時のみ、日本語/Englishの選択ダイアログを表示する。
    # 選択結果は settings.json に保存し、次回以降はそれを読み込んで起動する。
    # この選択ダイアログは本体ウィンドウとは独立した単発のTkウィンドウとして
    # 完結させてから閉じる(隠した本体ウィンドウの子として出すと、Windows環境で
    # ウィンドウごと非表示のまま固まることがあるため)。
    if settings.language not in i18n.SUPPORTED_LANGUAGES:
        lang = i18n.prompt_language_selection()
        settings.language = lang
        settings.save()
    i18n.set_language(settings.language)
    ui_theme.set_theme(settings.theme)

    root = tk.Tk()
    root.configure(bg=ui_theme.colors()["bg"])
    DropCleanEngineGUI(root, allow_multiple=allow_multiple, update_handoff=update_handoff)
    root.mainloop()


if __name__ == "__main__":
    main()
