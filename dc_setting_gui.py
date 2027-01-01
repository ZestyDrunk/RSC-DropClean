# dc_setting_gui.py
# --------------------------------------------------------------------------
# DC設定画面(dc_setting_dialog.cpp の Python/tkinter 移植)。
#
# 元のC++版にあった「クイックボタン」「特殊ボタン(ノーマルU/DXU/BFU/800/900/
# 1000/2100/特殊/特殊2/10万)」は旧私鯖固有のハードコードIDに依存していたため、
# 今回は実装しない。プロファイル管理・カテゴリ絞り込み・検索・個別チェック・
# 汎用の一括ON/OFFのみを実装する。
# 動けば良い感じ。公式DCが実装されるまでなので細かく調整していないし、しない。
# --------------------------------------------------------------------------

import os
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
from typing import Optional

import re
import i18n
import ui_theme
from app_settings import AppSettings
from dc_manager import DCManager, MAX_PROFILES
from item_dat_loader import (
    ItemDatLoader, ItemInfo,
    resolve_redstone_base_dir, load_special_item_names,
)
from paths_common import get_base_dir


# ── カテゴリグループ(dc_setting_dialog.cppと同一の並び + 武器にビーストマンの双剣を追加) ──
# グループ見出しの表示名(日本語/英語)は i18n.get_category_group_name() で解決する。
CATEGORY_GROUPS = [
    ("weapon", [18, 20, 28, 26, 21, 22, 23, 24, 29, 25, 4, 30, 32, 33, 54, 55, 56, 58, 59, 60, 63, 65, 67, 69]),
    ("armor_support", [8, 0, 1, 10, 11, 6, 2, 5, 3, 16, 17, 7, 9, 19, 27, 31, 12, 13, 14, 15, 64, 66, 68, 70]),
    ("other", [34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 61, 62]),
]


def get_type_name(type_id: int) -> str:
    return i18n.get_type_name(type_id)


def is_placeholder(item: ItemInfo, disp_name: str = "") -> bool:
    """ドロップしないアイテムなどカテゴリ一覧に不要なものを非表示(細かく指定するとミスるので大まかに)"""
    name = item.name
    if not name:
        return True

    # 生の内部名(item.name)と日本語表示名(disp_name)の両方をチェック
    names_to_check = [name]
    if disp_name:
        names_to_check.append(disp_name)

    for n in names_to_check:
        if n == "valid name":
            return True
        if "[D]" in n or "[E]" in n:
            return True
        if "インフィニティ" in n:
            return True
        if len(n) >= 2 and n[0] == "I" and n[1] == "F":
            return True
        if n.startswith("Rank") or "Rank" in n:
            return True

    return False


def is_bfu_item(item: ItemInfo) -> bool:
    """BFU: ユニーク装備かつULT・要求Lv775で、ユニーク効果IDに522と530を含む。"""
    return (
        item.is_unique
        and item.is_ult
        and item.required_level == 775
        and 522 in item.effect_ids
        and 530 in item.effect_ids
    )


class CategoryEntry:
    __slots__ = ("name", "is_header", "type_id")

    def __init__(self, name: str, is_header: bool, type_id: int = -1):
        self.name = name
        self.is_header = is_header
        self.type_id = type_id


class DCSettingApp:
    def __init__(self, root: tk.Tk, on_profile_changed=None, on_dc_saved=None, *,
                 ordered_items: list[ItemInfo], names_map: dict):
        """
        root: このダイアログの親コンテナ。tk.Tk() 単体起動時はTkそのもの、
              本体アプリに統合される場合は tk.Toplevel が渡される想定。
              title()/geometry() など必要なAPIはどちらも共通なので分岐不要。
        on_profile_changed: 現在有効なプロファイル名が変わるたび(切替/新規作成)
              on_profile_changed(profile_name: str) の形で呼び出されるコールバック。
              本体側UIの表示更新に使う。単体起動時は None のまま(何もしない)。
        on_dc_saved: チェックボックスの個別/一括変更等、DC.datへの書き込みが
              実際に発生するたび on_dc_saved(profile_name: str) の形で呼び出される
              コールバック。プロファイル切替を伴わない「中身の変更」を本体側へ
              伝えるためのもの(これが無いと、本体側の「開始」を押していない間、
              チェックボックス変更が一切通知されなくなる)。
        ordered_items: 本体が起動時に読み込んだ item.dat の出現順リスト(必須)。
        names_map: 本体が読み込んだ special_itemNames.lua の ID→表示名辞書(必須)。
        """
        self.root = root
        self.base_dir = get_base_dir()
        self.settings = AppSettings(self.base_dir)
        # 本体経由で起動された場合は既に言語が設定されているが、単体起動時のために
        # ここでも念のため反映しておく(設定済みなら実質何もしない)。
        i18n.set_language(self.settings.language or "ja")
        ui_theme.set_theme(self.settings.theme)
        ui_theme.apply_root_theme(self.root)
        ui_theme.subscribe(self._apply_theme)

        self.root.title(i18n.t("dc_settings_title"))
        self.root.geometry("470x640")

        self.on_profile_changed = on_profile_changed
        self.on_dc_saved = on_dc_saved

        self.dc_manager = DCManager(self.base_dir)
        if ordered_items is None:
            raise ValueError(
                "DCSettingApp: ordered_items が渡されていません。"
                "EngineCore.load_item_list() の読み込み結果 (list[ItemInfo]) を渡してください。"
            )
        if names_map is None:
            raise ValueError(
                "DCSettingApp: names_map が渡されていません。"
                "EngineCore.names_map (special_itemNames.lua の ID→表示名辞書) を渡してください。"
            )
        if not isinstance(ordered_items, (list, tuple)):
            raise TypeError(
                f"DCSettingApp: ordered_items の型が不正です: "
                f"{type(ordered_items).__name__} (list[ItemInfo] を渡してください)"
            )
        if not isinstance(names_map, dict):
            raise TypeError(
                f"DCSettingApp: names_map の型が不正です: "
                f"{type(names_map).__name__} (dict[int, str] を渡してください)"
            )
        if len(ordered_items) == 0:
            raise ValueError(
                "DCSettingApp: ordered_items が空です。item.dat の読み込みに失敗しているか、"
                "アイテムが1件もありません。アプリ起動時の item.dat 読み込み結果を確認してください。"
            )
        self.block_items: list[ItemInfo] = list(ordered_items)
        self._names_map: dict = names_map
        self.dc_bytes = bytearray()
        self.display_indices: list[int] = []
        self.categories: list[CategoryEntry] = []
        self.jp_names_map: dict[int, str] = {}

        self.is_loading = False
        self._search_after_id = None

        # 検索は「入力中は上位10件のプレビューをドロップダウン表示するだけ」に留め、
        # そこから選択(またはEnterで完全一致1件に確定)した時だけ、そのアイテムの
        # 本来のカテゴリへ切り替えてジャンプ(スクロール+選択)する方式にする。
        # (毎キー入力で下部一覧=Treeviewを大量に書き換えるとフリーズしやすいための対策。
        #  またカテゴリ無視の一覧をそのまま出す方式だと、カテゴリのプルダウン表示が
        #  実態と食い違って見えるのと、一括ON/OFFボタンが複数カテゴリ混在の一覧に対して
        #  効いてしまい紛らわしいため、この方式はやめた)
        self.search_popup: Optional[tk.Toplevel] = None
        self.search_listbox: Optional[tk.Listbox] = None
        self._search_preview_indices: list[int] = []
        self.SEARCH_PREVIEW_LIMIT = 10

        self._build_ui()
        self._init_load()
        # アイテム説明カード(追加装飾): GUI表示と既存の初期化が終わってから遅延接続する
        # 不要になった場合は item_tooltip.py と _setup_item_tooltip / _on_item_tooltip_error を削除する
        self.root.after(300, self._setup_item_tooltip)

    def _setup_item_tooltip(self):
        try:
            if not self.root.winfo_exists():
                return
        except tk.TclError:
            return
        try:
            from item_tooltip import attach_item_tooltip
            self._item_tooltip = attach_item_tooltip(
                self.root, self.tree,
                settings=self.settings,
                block_items=self.block_items,
                names_map=self.jp_names_map,
                on_error=self._on_item_tooltip_error,
            )
        except Exception as e:
            self._on_item_tooltip_error(f"ツールチップ初期化エラー: {type(e).__name__}: {e}")

    def _on_item_tooltip_error(self, message: str):
        try:
            self.status_var.set(message)
        except tk.TclError:
            pass

    # ── UI構築 ──
    def _build_ui(self):
        pad = 8

        # パネル1: プロファイル選択
        frame1 = ui_theme.GroupCard(self.root, i18n.t("current_dc_frame"))
        frame1.pack(fill="x", padx=pad, pady=(pad - 4, 2))

        ttk.Label(frame1.body, text=i18n.t("profile_label"), style="Panel.TLabel").pack(side="left", padx=(1, 4))
        self.profile_var = tk.StringVar()
        self.profile_combo = ttk.Combobox(frame1.body, textvariable=self.profile_var, state="readonly", width=30)
        self.profile_combo.pack(side="left", padx=4)
        self.profile_combo.bind("<<ComboboxSelected>>", self._on_profile_selected)

        ui_theme.ThemedLabel(
            self.root,
            text=i18n.t("dc_auto_apply_info"),
            fg_key="muted", bg_key="bg",
            font=ui_theme.fonts(self.root)["small"],
            wraplength=440, justify="left",
        ).pack(fill="x", padx=pad)

        # パネル2: カテゴリ + 検索
        frame2 = ui_theme.GroupCard(self.root, i18n.t("filter_frame"))
        frame2.pack(fill="x", padx=pad, pady=4)

        row2 = ttk.Frame(frame2.body, style="Panel.TFrame")
        row2.pack(fill="x")

        ttk.Label(row2, text=i18n.t("category_label"), style="Panel.TLabel").pack(side="left")
        self.category_var = tk.StringVar()
        self.category_combo = ttk.Combobox(row2, textvariable=self.category_var, state="readonly", width=20)
        self.category_combo.pack(side="left", padx=(4, 16))
        self.category_combo.bind("<<ComboboxSelected>>", self._on_category_selected)

        ttk.Label(row2, text=i18n.t("search_label"), style="Panel.TLabel").pack(side="left")
        self.search_var = tk.StringVar()
        self.search_entry = ttk.Entry(row2, textvariable=self.search_var, width=30)
        self.search_entry.pack(side="left", padx=4)
        self.search_var.trace_add("write", self._on_search_changed)
        self.search_entry.bind("<Return>", self._confirm_search)
        self.search_entry.bind("<Escape>", lambda e: self._hide_search_popup())
        self.search_entry.bind("<FocusOut>", self._on_search_entry_focus_out)

        # パネル3: 一括切り替え + クイック一括切り替えボタン
        frame3 = ui_theme.GroupCard(self.root, i18n.t("bulk_frame"))
        frame3.pack(fill="x", padx=pad, pady=4)
        row3 = ttk.Frame(frame3.body, style="Panel.TFrame")
        row3.pack(fill="x")

        for text, cmd, tip in (
            (i18n.t("bulk_on_display"), lambda: self._bulk_set(True, only_display=True), i18n.t("bulk_tip_display")),
            (i18n.t("bulk_off_display"), lambda: self._bulk_set(False, only_display=True), i18n.t("bulk_tip_display")),
            (i18n.t("bulk_on_all"), lambda: self._bulk_set(True, only_display=False), i18n.t("bulk_tip_all")),
            (i18n.t("bulk_off_all"), lambda: self._bulk_set(False, only_display=False), i18n.t("bulk_tip_all")),
        ):
            ui_theme.GlassButton(row3, text, cmd, height=28, padx=10,
                                 surface="panel", font_key="small", tooltip=tip).pack(side="left", padx=(0, 6))

        # ツールチップはボタン名の繰り返しを避け、対象条件だけを短く表示する。
        # 1250 は「ULTフラグあり かつ 要求Lv==1250」のみで判定（unique不問）。
        # コラプテッドフォース・ダスター(5631)／ブルーム(5632)／ダークコア(5633) の3件は
        # 同じ Corrupted Force 系だが uniqueData 未実装（全枠0xFFFF）で is_unique=False のため、
        # unique を条件にすると取りこぼす。将来 uniqueData が追加されてもこの条件なら対象に含まれる。
        # 詳細なメモ（効果ID・未翻訳名など）は i18n.py の quick_tip_1250 付近に記載。
        quick_rows = (
            (("u_only", i18n.t("quick_u_only"), i18n.t("quick_tip_u_only")),
             ("dxu", "DXU", i18n.t("quick_tip_dxu")),
             ("bfu", "BFU", i18n.t("quick_tip_bfu"))),
            (("775", "775", i18n.t("quick_tip_775")),
             ("800", "800", i18n.t("quick_tip_800")),
             ("900", "900", i18n.t("quick_tip_900")),
             ("1000", "1000", i18n.t("quick_tip_1000")),
             ("1100", "1100", i18n.t("quick_tip_1100")),
             ("1250", "1250", i18n.t("quick_tip_1250"))),
        )
        for specs in quick_rows:
            qrow = ttk.Frame(frame3.body, style="Panel.TFrame")
            qrow.pack(fill="x", pady=(6, 0))
            for kind, label, tip in specs:
                ui_theme.GlassButton(
                    qrow, label, lambda k=kind, l=label: self._quick_set(k, l),
                    height=28, padx=10, surface="panel", font_key="small", tooltip=tip,
                ).pack(side="left", padx=(0, 6))

        ui_theme.ThemedLabel(
            self.root,
            text=i18n.t("check_meaning_info"),
            fg_key="muted", bg_key="bg",
            font=ui_theme.fonts(self.root)["small"],
            wraplength=440, justify="left",
        ).pack(fill="x", padx=pad, pady=(4, 0))

        # アイテム一覧(Treeview、チェック状態はテキストプレフィックスで表現)
        list_frame = ttk.Frame(self.root)
        list_frame.pack(fill="both", expand=True, padx=pad, pady=(4, 4))

        self.tree = ttk.Treeview(list_frame, columns=("name",), show="", selectmode="browse")
        self.tree.column("name", anchor="w")
        vsb = ttk.Scrollbar(list_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.tree.bind("<Button-1>", self._on_tree_click)

        # ステータスバー
        self.status_var = tk.StringVar(value="")
        self.status_label = ui_theme.ThemedLabel(
            self.root, textvariable=self.status_var, fg_key="muted", bg_key="bg",
            font=ui_theme.fonts(self.root)["small"], anchor="w",
        )
        self.status_label.pack(fill="x", padx=pad, pady=(0, pad))

    def _apply_theme(self):
        try:
            c = ui_theme.colors()
            self.root.configure(bg=c["bg"])
            ui_theme.apply_ttk_style(self.root)
            if self.search_listbox is not None:
                self._style_search_listbox()
        except tk.TclError:
            pass

    def _style_search_listbox(self):
        if self.search_listbox is None:
            return
        c = ui_theme.colors()
        try:
            self.search_listbox.configure(
                bg=c["field_bg"], fg=c["text"],
                selectbackground=c["tree_sel_bg"], selectforeground=c["tree_sel_fg"],
                highlightthickness=1, highlightbackground=c["panel_border"],
                relief="flat", bd=0, font=ui_theme.fonts(self.root)["base"],
            )
            if self.search_popup is not None:
                self.search_popup.configure(bg=c["panel_border"])
        except tk.TclError:
            pass

    # ── 初期ロード ──
    def _init_load(self):
        self._load_jp_names()
        self.dc_manager.ensure_dc_root_exists()
        # block_items は __init__ で必須受け取り済み（ここでの item.dat 再読み込みは行わない）

        profiles = self.dc_manager.get_profiles()
        if not profiles:
            self.dc_manager.load_or_create_default(len(self.block_items))
            profiles = self.dc_manager.get_profiles()

        self.profile_combo["values"] = [i18n.t("create_new_profile_option")] + profiles

        current_profile = self.dc_manager.resolve_profile(self.settings.dc_profile)
        if current_profile:
            self.profile_combo.current(profiles.index(current_profile) + 1)
        else:
            self.profile_combo.current(0)

        current = self.profile_var.get()
        if current and current != i18n.t("create_new_profile_option"):
            self._load_profile(current, notify=False)

    def _load_jp_names(self):
        """渡された special_itemNames.lua 辞書からアイテムの表示名を読み込む。"""
        raw_map = self._names_map

        # 5C問題（ダメ文字）対策でファイル側に付加されたバックスラッシュ(\)を表示用に除去
        dame_moji = "ソЫ噂浬欺圭構蚕十申曾箪貼能表暴予禄兔喀媾彌拿杤歃濬畚秉綵臀藹觸軆鐔饅鷭"
        cleaned_map = {}
        for item_id, name in raw_map.items():
            if name:
                # ダメ文字の直後にある \ を1つだけ除去（例: "加工可能\" -> "加工可能"）
                cleaned_name = re.sub(
                    rf"([{re.escape(dame_moji)}])\\", r"\1", name
                )
                cleaned_map[item_id] = cleaned_name
            else:
                cleaned_map[item_id] = name

        self.jp_names_map = cleaned_map

    # ── プロファイル関連 ──
    def _on_profile_selected(self, _event=None):
        selected = self.profile_var.get()
        if selected == i18n.t("create_new_profile_option"):
            self._create_new_profile()
        else:
            self.settings.dc_profile = selected
            self.settings.save()
            self._load_profile(selected)

    def _create_new_profile(self):
        profiles = self.dc_manager.get_profiles()
        if len(profiles) >= MAX_PROFILES:
            messagebox.showwarning(i18n.t("error_title"), i18n.t("profile_max_reached", max=MAX_PROFILES))
            self._reload_profile_combo(self.settings.dc_profile)
            return

        name = simpledialog.askstring(
            i18n.t("create_new_title"),
            i18n.t("new_profile_prompt"),
            parent=self.root,
        )
        if not name:
            self._reload_profile_combo(self.settings.dc_profile)
            return
        name = name.strip()
        if not name:
            self._reload_profile_combo(self.settings.dc_profile)
            return
        if name in profiles:
            messagebox.showwarning(i18n.t("error_title"), i18n.t("profile_name_exists"))
            self._reload_profile_combo(self.settings.dc_profile)
            return

        source = self.settings.dc_profile if self.settings.dc_profile in profiles else (profiles[0] if profiles else None)
        ok = self.dc_manager.create_profile_from_existing(name, source, default_size=len(self.block_items))
        if not ok:
            messagebox.showerror(i18n.t("error_title"), i18n.t("profile_create_failed"))
            self._reload_profile_combo(self.settings.dc_profile)
            return

        self.settings.dc_profile = name
        self.settings.save()
        self._reload_profile_combo(name)
        self._load_profile(name)

    def _reload_profile_combo(self, select_profile: str):
        profiles = self.dc_manager.get_profiles()
        self.profile_combo["values"] = [i18n.t("create_new_profile_option")] + profiles
        if select_profile and select_profile in profiles:
            self.profile_combo.current(profiles.index(select_profile) + 1)
        elif profiles:
            self.profile_combo.current(1)
        else:
            self.profile_combo.current(0)

    def _load_profile(self, profile_name: str, notify: bool = True):
        self.is_loading = True

        raw = self.dc_manager.read_dc_bytes(profile_name)
        self.dc_bytes = bytearray(len(self.block_items))
        copy_len = min(len(raw), len(self.dc_bytes))
        self.dc_bytes[:copy_len] = raw[:copy_len]

        self._build_categories()
        self._refresh_filter()
        self._populate_list()

        # 選択中プロファイルの内容を「現在有効」DC.datへ確実に同期しておく
        self.dc_manager.write_dc_bytes(profile_name, bytes(self.dc_bytes))

        self.is_loading = False
        self.status_var.set(i18n.t("profile_status", name=profile_name, count=len(self.block_items)))

        # notify=False は「設定画面を開いた際に現在のプロファイルを表示するだけ」の
        # 初回読み込み用。実際に切り替わったわけではないので本体側へは通知しない
        # (毎回開くたびに「プロファイルを変更しました」とログに出るのを防ぐ)。
        if notify and self.on_profile_changed:
            self.on_profile_changed(profile_name)

    # ── カテゴリ構築 ──
    def _build_categories(self):
        self.categories = []
        present_types = {b.type for b in self.block_items if b.type is not None and b.type >= 0}

        display_values = []
        for group_key, type_ids in CATEGORY_GROUPS:
            header = CategoryEntry(f"── {i18n.get_category_group_name(group_key)} ──", True)
            self.categories.append(header)
            display_values.append(header.name)
            for type_id in type_ids:
                if type_id in present_types:
                    entry = CategoryEntry(get_type_name(type_id), False, type_id)
                    self.categories.append(entry)
                    display_values.append(entry.name)

        self.category_combo["values"] = display_values
        for i, cat in enumerate(self.categories):
            if not cat.is_header:
                self.category_combo.current(i)
                break

    def _on_category_selected(self, _event=None):
        sel = self.category_combo.current()
        if 0 <= sel < len(self.categories) and self.categories[sel].is_header:
            for i in range(sel + 1, len(self.categories)):
                if not self.categories[i].is_header:
                    self.category_combo.current(i)
                    break

        self._hide_search_popup()
        self._refresh_filter()
        self._populate_list()

    # ── 検索 ──
    # 入力中は最大10件のプレビューをドロップダウン表示するだけに留める
    # (下部一覧=Treeviewを毎キー入力で書き換えるとフリーズしやすいための対策)。
    # プレビューから選択、またはEnterで検索語に完全一致する項目が1件だけ見つかった
    # 場合に、そのアイテムの本来のカテゴリへ切り替えてジャンプ(スクロール+選択)する。
    def _on_search_changed(self, *_args):
        if self._search_after_id is not None:
            self.root.after_cancel(self._search_after_id)
        self._search_after_id = self.root.after(150, self._do_search_preview)

    def _do_search_preview(self):
        self._search_after_id = None
        query = self.search_var.get().strip()
        if not query:
            self._hide_search_popup()
            return

        matches = self._global_search_matches(query)
        self._search_preview_indices = matches[: self.SEARCH_PREVIEW_LIMIT]
        self._show_search_popup()

    def _confirm_search(self, _event=None):
        """Enterキー: 検索語に完全一致するアイテムが1件だけなら、それにジャンプする。
        完全一致が0件/複数件で一意に決まらない場合は、ドロップダウンから選んでもらう
        よう促すメッセージをステータスバーに出す(一覧側には何もしない)。"""
        query = self.search_var.get().strip()
        if not query:
            self._hide_search_popup()
            return

        query_lower = query.lower()
        exact_matches: list[int] = []
        for i, item in enumerate(self.block_items):
            disp_name = self.jp_names_map.get(item.id, item.name)
            if is_placeholder(item, disp_name):
                continue
            if disp_name.lower() == query_lower:
                exact_matches.append(i)

        if len(exact_matches) == 1:
            self._jump_to_item(exact_matches[0])
        else:
            self.status_var.set(i18n.t("search_select_from_list"))

    def _jump_to_item(self, real_idx: int):
        """指定インデックスのアイテムの本来のカテゴリへ切り替え、その行までスクロールして選択する。"""
        item = self.block_items[real_idx]
        for i, cat in enumerate(self.categories):
            if not cat.is_header and cat.type_id == item.type:
                self.category_combo.current(i)
                break

        self._refresh_filter()
        self._populate_list()
        self._hide_search_popup()

        row_id = str(real_idx)
        if self.tree.exists(row_id):
            self.tree.selection_set(row_id)
            self.tree.focus(row_id)
            self.tree.see(row_id)

    def _global_search_matches(self, query: str) -> list[int]:
        """カテゴリを無視して、画面表示名(disp_name)に対する部分一致でアイテムを検索する。
        item.dat内の生の内部名(item.name)は画面に見えていないため検索対象に含めない。"""
        query = query.lower()
        matches: list[int] = []
        for i, item in enumerate(self.block_items):
            disp_name = self.jp_names_map.get(item.id, item.name)
            if is_placeholder(item, disp_name):
                continue
            if query in disp_name.lower():
                matches.append(i)
        return matches

    # ── 検索プレビュー用ドロップダウン ──
    def _show_search_popup(self):
        if self.search_popup is None:
            self.search_popup = tk.Toplevel(self.root)
            self.search_popup.overrideredirect(True)
            self.search_popup.attributes("-topmost", True)
            self.search_listbox = tk.Listbox(self.search_popup, height=self.SEARCH_PREVIEW_LIMIT, activestyle="dotbox")
            self.search_listbox.pack(fill="both", expand=True)
            self.search_listbox.bind("<Button-1>", self._on_search_listbox_click)
            self._style_search_listbox()

        self.search_listbox.delete(0, "end")
        if self._search_preview_indices:
            for idx in self._search_preview_indices:
                item = self.block_items[idx]
                disp_name = self.jp_names_map.get(item.id, item.name)
                self.search_listbox.insert("end", disp_name)
        else:
            self.search_listbox.insert("end", i18n.t("search_no_results"))

        x = self.search_entry.winfo_rootx()
        y = self.search_entry.winfo_rooty() + self.search_entry.winfo_height()
        w = self.search_entry.winfo_width()
        self.search_popup.geometry(f"{w}x160+{x}+{y}")
        self.search_popup.deiconify()

    def _on_search_listbox_click(self, event):
        idx = self.search_listbox.nearest(event.y)
        if 0 <= idx < len(self._search_preview_indices):
            real_idx = self._search_preview_indices[idx]
            self.root.after(1, lambda: self._jump_to_item(real_idx))

    def _hide_search_popup(self):
        if self.search_popup is not None:
            self.search_popup.withdraw()

    def _on_search_entry_focus_out(self, _event=None):
        # プレビューのクリックを拾えるよう、少し遅延させてから隠す
        self.root.after(150, self._hide_search_popup_if_unfocused)

    def _hide_search_popup_if_unfocused(self):
        if self.search_popup is None:
            return
        try:
            focused = self.root.focus_get()
        except KeyError:
            # ttk.Comboboxの内部ドロップダウン("popdown")等、Tkinterのwidget
            # 管理外の特殊ウィンドウにフォーカスがあるとfocus_get()がKeyErrorを
            # 出すことがある(既知のTkinterの挙動)。その場合は「検索欄/検索
            # ドロップダウン以外にフォーカスが移った」とみなしてポップアップを閉じる。
            self._hide_search_popup()
            return
        if focused is self.search_entry or focused is self.search_listbox:
            return
        self._hide_search_popup()

    # ── フィルタリング(カテゴリのみ。検索は別経路で確定表示する) ──
    def _refresh_filter(self):
        self.display_indices = []

        cat_idx = self.category_combo.current()
        filter_type = None
        if 0 <= cat_idx < len(self.categories) and not self.categories[cat_idx].is_header:
            filter_type = self.categories[cat_idx].type_id

        for i, item in enumerate(self.block_items):
            disp_name = self.jp_names_map.get(item.id, item.name)
            if is_placeholder(item, disp_name):
                continue
            if filter_type is not None and item.type != filter_type:
                continue
            self.display_indices.append(i)

    def _populate_list(self):
        self.tree.delete(*self.tree.get_children())
        for real_idx in self.display_indices:
            item = self.block_items[real_idx]
            disp_name = self.jp_names_map.get(item.id, item.name)
            checked = real_idx < len(self.dc_bytes) and self.dc_bytes[real_idx] == 1
            prefix = "[x] " if checked else "[ ] "
            self.tree.insert("", "end", iid=str(real_idx), values=(prefix + disp_name,))

    # ── チェック切り替え ──
    def _on_tree_click(self, event):
        row_id = self.tree.identify_row(event.y)
        if not row_id or not row_id.isdigit():
            return
        real_idx = int(row_id)
        if real_idx >= len(self.dc_bytes):
            return
        self.dc_bytes[real_idx] = 0 if self.dc_bytes[real_idx] == 1 else 1

        item = self.block_items[real_idx]
        disp_name = self.jp_names_map.get(item.id, item.name)
        checked = self.dc_bytes[real_idx] == 1
        prefix = "[x] " if checked else "[ ] "
        self.tree.item(row_id, values=(prefix + disp_name,))

        self._save_current()

    # ── 一括切り替え ──
    def _bulk_set(self, on: bool, only_display: bool):
        state = i18n.t("on") if on else i18n.t("off")
        if only_display:
            msg = i18n.t("bulk_confirm_display", state=state)
        else:
            msg = i18n.t("bulk_confirm_all", state=state)
        if not messagebox.askyesno(i18n.t("confirm_title"), msg):
            return

        if only_display:
            for idx in self.display_indices:
                self.dc_bytes[idx] = 1 if on else 0
        else:
            for i in range(len(self.dc_bytes)):
                self.dc_bytes[i] = 1 if on else 0

        self._save_current()
        self._populate_list()
        scope = i18n.t("display_scope") if only_display else i18n.t("all_items_scope")
        self.status_var.set(i18n.t("bulk_saved", scope=scope))

    # ── クイック一括切り替え ──
    def _quick_matches(self, kind: str, item: ItemInfo) -> bool:
        lv = item.required_level
        if kind == "u_only":
            return item.is_unique and not item.is_dx and not item.is_ult
        if kind == "dxu":
            return item.is_unique and item.is_dx
        if kind == "775":
            return item.is_unique and item.is_ult and lv == 775 and not is_bfu_item(item)
        if kind == "bfu":
            return is_bfu_item(item)
        if kind == "800":
            return item.is_unique and item.is_dx and lv == 800
        if kind == "900":
            return item.is_unique and item.is_ult and lv == 900
        if kind == "1000":
            return item.is_unique and item.is_ult and lv == 1000
        if kind == "1100":
            return item.is_unique and item.is_dx and lv == 1100
        if kind == "1250":
            # 1250 は unique 不問: コラプテッドフォース・ダスター(5631)／ブルーム(5632)／
            # ダークコア(5633) は uniqueData 未実装で is_unique=False のため、
            # unique を条件にすると取りこぼす（詳細は i18n.py の quick_tip_1250 付近）。
            return item.is_ult and lv == 1250
        raise ValueError(f"unknown quick button kind: {kind}")

    def _quick_targets(self, kind: str) -> list:
        targets = []
        for idx, item in enumerate(self.block_items):
            disp_name = self.jp_names_map.get(item.id, item.name)
            if is_placeholder(item, disp_name):
                continue
            if not (0 < item.drop_level <= 1250):
                continue
            if self._quick_matches(kind, item):
                targets.append(idx)
        return targets

    def _quick_set(self, kind: str, label: str):
        targets = self._quick_targets(kind)
        count = len(targets)
        if count == 0:
            messagebox.showinfo(
                i18n.t("confirm_title"),
                i18n.t("quick_no_targets", label=label),
                parent=self.root,
            )
            return
        choice = self._ask_quick_toggle(label, count)
        if choice is None:
            return
        on = (choice == "on")
        for idx in targets:
            if idx < len(self.dc_bytes):
                self.dc_bytes[idx] = 1 if on else 0
        self._save_current()
        self._populate_list()
        state = i18n.t("on") if on else i18n.t("off")
        self.status_var.set(i18n.t("quick_saved", label=label, state=state, count=count))

    def _ask_quick_toggle(self, label: str, count: int):
        c = ui_theme.colors()
        f = ui_theme.fonts(self.root)
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.title(i18n.t("quick_confirm_title"))
        win.configure(bg=c["bg"])
        win.transient(self.root)
        win.resizable(False, False)
        frame = tk.Frame(win, bg=c["bg"], padx=16, pady=14)
        frame.pack(fill="both", expand=True)
        tk.Label(
            frame,
            text=i18n.t("quick_confirm_body", label=label, count=count),
            bg=c["bg"], fg=c["text"], font=f["base"], justify="left", wraplength=360,
        ).pack(anchor="w")
        btn_row = tk.Frame(frame, bg=c["bg"])
        btn_row.pack(pady=(14, 0))
        result = {"value": None}

        def choose(value):
            result["value"] = value
            try:
                win.destroy()
            except tk.TclError:
                pass

        ui_theme.GlassButton(btn_row, i18n.t("quick_on_btn"), lambda: choose("on"),
                             height=28, padx=10, surface="bg", font_key="small").pack(side="left", padx=(0, 6))
        ui_theme.GlassButton(btn_row, i18n.t("quick_off_btn"), lambda: choose("off"),
                             height=28, padx=10, surface="bg", font_key="small").pack(side="left", padx=(0, 6))
        ui_theme.GlassButton(btn_row, i18n.t("quick_cancel_btn"), lambda: choose(None),
                             height=28, padx=10, surface="bg", font_key="small").pack(side="left")
        win.protocol("WM_DELETE_WINDOW", lambda: choose(None))
        win.bind("<Escape>", lambda _e: choose(None))
        win.update_idletasks()
        try:
            w = max(win.winfo_reqwidth(), 320)
            h = win.winfo_reqheight()
            rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
            rw, rh = self.root.winfo_width(), self.root.winfo_height()
            x = rx + max(0, (rw - w) // 2)
            y = ry + max(0, (rh - h) // 2)
            win.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass
        win.deiconify()
        win.lift()
        win.focus_force()
        try:
            win.grab_set()
        except tk.TclError:
            pass
        win.wait_window()
        return result["value"]

    # ── 保存 ──
    def _save_current(self):
        if self.is_loading:
            return
        profile = self.profile_var.get()
        if not profile or profile == i18n.t("create_new_profile_option"):
            return
        self.dc_manager.write_dc_bytes(profile, bytes(self.dc_bytes))

        if self.on_dc_saved:
            self.on_dc_saved(profile)


def main():
    # 単体起動時は言語選択ダイアログは出さず、保存済みの設定(無ければ日本語)を使う。
    # 言語選択ダイアログは本体(drop_clean_engine.py)の初回起動時のみ表示する。
    settings = AppSettings(get_base_dir())
    i18n.set_language(settings.language or "ja")
    ui_theme.set_theme(settings.theme)
    # 単体起動では item.dat と lua を明示的に読み込んでから渡す（暗黙フォールバックなし）
    item_loader = ItemDatLoader(settings.red_stone_dat_path or None)
    ordered_items = item_loader.get_all_blocks_ordered()
    base_dir = resolve_redstone_base_dir(item_loader)
    names_map = load_special_item_names(base_dir, i18n.get_language())
    root = tk.Tk()
    root.configure(bg=ui_theme.colors()["bg"])
    app = DCSettingApp(root, ordered_items=ordered_items, names_map=names_map)
    root.mainloop()


if __name__ == "__main__":
    main()