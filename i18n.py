# i18n.py
# --------------------------------------------------------------------------
# ドロップクリーン一式(dc_setting_gui.py / drop_clean_engine.py)用の
# 軽量な日本語/英語切り替えモジュール。
#
# 使い方:
#   import i18n
#   i18n.set_language("en")           # 起動時に一度だけ設定
#   label = i18n.t("start_btn")       # 単純な文言
#   msg = i18n.t("hide_count_value", count=12)  # {}プレースホルダ付き
#   name = i18n.get_type_name(18)     # アイテムタイプ名(片手剣 / One-Handed Sword)
#   group = i18n.get_category_group_name("weapon")  # カテゴリ見出し(武器 / Weapons)
# --------------------------------------------------------------------------

_current_lang = "ja"

SUPPORTED_LANGUAGES = ("ja", "en")


def set_language(lang: str) -> None:
    global _current_lang
    _current_lang = lang if lang in SUPPORTED_LANGUAGES else "ja"


def get_language() -> str:
    return _current_lang


def t(key: str, **kwargs) -> str:
    """キーに対応する現在言語の文言を返す。{name}等のプレースホルダはkwargsで埋める。"""
    entry = _STRINGS.get(key)
    if entry is None:
        return key
    text = entry.get(_current_lang) or entry.get("ja") or key
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError):
            return text
    return text


# ── アイテムタイプ名(dc_setting_dialog.cppのGetTypeNamesと同一 + 58双剣を追加) ──
TYPE_NAMES = {
    0: {"ja": "兜", "en": "Helmet"},
    1: {"ja": "冠", "en": "Crown"},
    2: {"ja": "グローブ", "en": "Gloves"},
    3: {"ja": "槍投擲機", "en": "Spear Thrower"},
    4: {"ja": "クロー", "en": "Claw"},
    5: {"ja": "手首", "en": "Wristband"},
    6: {"ja": "ベルト", "en": "Belt"},
    7: {"ja": "足", "en": "Boots"},
    8: {"ja": "首", "en": "Necklace"},
    9: {"ja": "指", "en": "Ring"},
    10: {"ja": "耳", "en": "Earring"},
    11: {"ja": "背中", "en": "Cape"},
    12: {"ja": "ブロ", "en": "Brooch"},
    13: {"ja": "腕刺青", "en": "Arm Tattoo"},
    14: {"ja": "肩刺青", "en": "Shoulder Tattoo"},
    15: {"ja": "十字架", "en": "Cross"},
    16: {"ja": "鎧", "en": "Armor"},
    17: {"ja": "職鎧", "en": "Class Armor"},
    18: {"ja": "片手剣", "en": "One-Handed Sword"},
    19: {"ja": "盾", "en": "Shield"},
    20: {"ja": "両手剣", "en": "Two-Handed Sword"},
    21: {"ja": "杖", "en": "Staff"},
    22: {"ja": "牙", "en": "Fang"},
    23: {"ja": "鈍器", "en": "Blunt Weapon"},
    24: {"ja": "翼", "en": "Wings"},
    25: {"ja": "投擲", "en": "Throwing Weapon"},
    26: {"ja": "弓", "en": "Bow"},
    27: {"ja": "矢", "en": "Arrow"},
    28: {"ja": "槍", "en": "Spear"},
    29: {"ja": "笛", "en": "Flute"},
    30: {"ja": "スリング", "en": "Sling"},
    31: {"ja": "ボトル", "en": "Bottle"},
    32: {"ja": "ステッキ", "en": "Wand"},
    33: {"ja": "鞭", "en": "Whip"},
    34: {"ja": "原石", "en": "Raw Gem"},
    35: {"ja": "赤POT", "en": "Red Potion"},
    36: {"ja": "青POT", "en": "Blue Potion"},
    37: {"ja": "水薬", "en": "Elixir"},
    38: {"ja": "能力アップ", "en": "Stat Boost"},
    39: {"ja": "異常回復", "en": "Status Cure"},
    40: {"ja": "復活系", "en": "Revival Item"},
    41: {"ja": "鍵", "en": "Key"},
    42: {"ja": "帰還", "en": "Return Scroll"},
    43: {"ja": "必殺技の巻物", "en": "Skill Scroll"},
    44: {"ja": "お菓子", "en": "Snack"},
    45: {"ja": "霊薬", "en": "Spirit Potion"},
    46: {"ja": "魔法液", "en": "Magic Fluid"},
    47: {"ja": "セッティング原石", "en": "Setting Gem"},
    48: {"ja": "その他特殊アイテム", "en": "Other Special Item"},
    49: {"ja": "クエストアイテム", "en": "Quest Item"},
    50: {"ja": "課金アイテム", "en": "Cash Item"},
    51: {"ja": "エンチャント系", "en": "Enchant Item"},
    52: {"ja": "ロト系", "en": "Lotto Item"},
    54: {"ja": "鎌", "en": "Scythe"},
    55: {"ja": "闘士武器", "en": "Fighter Weapon"},
    56: {"ja": "本", "en": "Book"},
    58: {"ja": "双剣", "en": "Dual Swords"},
    59: {"ja": "ほうき", "en": "Broom"},
    60: {"ja": "ダークコア", "en": "Dark Core"},
    61: {"ja": "コスチューム", "en": "Costume"},
    62: {"ja": "魔法石", "en": "Magic Stone"},
    63: {"ja": "銃", "en": "Gun"},
    64: {"ja": "魔弾石", "en": "Magic Bullet Stone"},
    65: {"ja": "錬金石", "en": "Alchemy Stone"},
    66: {"ja": "触媒石", "en": "Catalyst Stone"},
    67: {"ja": "アンカー", "en": "Anchor"},
    68: {"ja": "ラム酒", "en": "Rum"},
    69: {"ja": "大砲", "en": "Cannon"},
    70: {"ja": "エネルギーチャージャー", "en": "Energy Charger"},
}


def get_type_name(type_id: int) -> str:
    entry = TYPE_NAMES.get(type_id)
    if entry is None:
        return str(type_id)
    return entry.get(_current_lang) or entry.get("ja") or str(type_id)


# ── カテゴリ見出し ──
CATEGORY_GROUP_NAMES = {
    "weapon": {"ja": "武器", "en": "Weapons"},
    "armor_support": {"ja": "防具/補助系", "en": "Armor / Support"},
    "other": {"ja": "その他", "en": "Other"},
}


def get_category_group_name(key: str) -> str:
    entry = CATEGORY_GROUP_NAMES.get(key)
    if entry is None:
        return key
    return entry.get(_current_lang) or entry.get("ja") or key


# ── UI文言 ──
_STRINGS = {
    # 共通
    "error_title": {"ja": "エラー", "en": "Error"},
    "confirm_title": {"ja": "確認", "en": "Confirm"},
    "already_running": {
        "ja": "RSC ドロップクリーンはすでに起動しています。\n\n"
              "多重起動は設定やDCデータの上書きなど、思わぬ不具合を引き起こすおそれがあるため、"
              "同時に1つだけ起動できるようにしています。",
        "en": "RSC Drop Clean is already running.\n\n"
              "Running multiple instances at the same time can cause unexpected problems, "
              "such as overwriting settings or DC data. "
              "For this reason, only one instance can run at a time.",
    },
    "on": {"ja": "ON", "en": "ON"},
    "off": {"ja": "OFF", "en": "OFF"},
    "display_scope": {"ja": "表示中", "en": "Shown items"},
    "all_items_scope": {"ja": "全件", "en": "All items"},
    "item_dat_not_found": {
        "ja": "item.dat が見つかりません。RSCのインストールパスを確認するか、設定で item.dat の場所を指定してください。",
        "en": "item.dat could not be found. Please check the RSC install path, or specify the item.dat location in settings.",
    },
    "lua_load_failed": {
        "ja": "Luaファイルの読み込みに失敗しました: {err}",
        "en": "Failed to load the Lua file: {err}",
    },

    # dc_setting_gui.py
    "dc_settings_title": {"ja": "ドロップクリーン設定", "en": "Drop Clean Settings"},
    "current_dc_frame": {"ja": "選択中DC", "en": "Selected DC"},
    "profile_label": {"ja": "プロファイル:", "en": "Profile:"},
    "dc_auto_apply_info": {
        "ja": "設定変更は即時反映され、自動保存されます",
        "en": "Changes are applied immediately and saved automatically.",
    },
    "filter_frame": {"ja": "絞り込み", "en": "Filter"},
    "category_label": {"ja": "カテゴリ:", "en": "Category:"},
    "search_label": {"ja": "検索:", "en": "Search:"},
    "bulk_frame": {"ja": "一括切り替え", "en": "Bulk Toggle"},
    "bulk_on_display": {"ja": "表示中のみON", "en": "ON (Shown Only)"},
    "bulk_off_display": {"ja": "表示中のみOFF", "en": "OFF (Shown Only)"},
    "bulk_on_all": {"ja": "全てON", "en": "ON (All)"},
    "bulk_off_all": {"ja": "全てOFF", "en": "OFF (All)"},
    "bulk_tip_display": {"ja": "現在表示しているカテゴリ", "en": "Currently displayed category"},
    "bulk_tip_all": {"ja": "すべてのアイテム", "en": "All items"},
    "check_meaning_info": {
        "ja": "チェック有り(ON)=アイテム非表示 / チェック無し(OFF)=アイテム表示",
        "en": "Checked (ON) = item hidden / Unchecked (OFF) = item shown",
    },
    "search_no_results": {"ja": "該当なし", "en": "No matches"},
    "search_select_from_list": {
        "ja": "検索結果リストから選択してください。無い場合はさらに絞り込んでください。",
        "en": "Please select from the search results list. If it's not there, narrow your search further.",
    },
    "create_new_profile_option": {"ja": "新規作成...", "en": "Create New..."},
    "create_new_title": {"ja": "新規作成", "en": "Create New"},
    "profile_max_reached": {
        "ja": "プロファイルは最大{max}件までです。",
        "en": "You can create up to {max} profiles.",
    },
    "new_profile_prompt": {
        "ja": "自分が分かりやすい設定名を新規プロファイル名として入力してください\n(例: Uのみ)",
        "en": "Enter a name for the new profile\n(e.g. U only)",
    },
    "profile_name_exists": {
        "ja": "同じ名前のプロファイルが既に存在します。",
        "en": "A profile with that name already exists.",
    },
    "profile_create_failed": {
        "ja": "プロファイルの作成に失敗しました。",
        "en": "Failed to create the profile.",
    },
    "profile_status": {
        "ja": "プロファイル: {name} ({count} ブロック)",
        "en": "Profile: {name} ({count} blocks)",
    },
    "bulk_confirm_display": {
        "ja": "表示中のカテゴリ内を全て{state}にします。よろしいですか?",
        "en": "Set all currently shown items to {state}. Continue?",
    },
    "bulk_confirm_all": {
        "ja": "全てのアイテムを{state}にします。よろしいですか?",
        "en": "Set ALL items to {state}. Continue?",
    },
    "bulk_saved": {
        "ja": "{scope}の変更を保存しました。",
        "en": "{scope} changes saved.",
    },
    "quick_u_only": {"ja": "Uのみ", "en": "U only"},
    "quick_tip_u_only": {"ja": "DX・ULT以外のユニーク装備", "en": "Unique, not DX/ULT"},
    "quick_tip_dxu": {"ja": "ユニークかつDXの装備", "en": "Unique + DX"},
    "quick_tip_bfu": {"ja": "BFU専用効果を持つ775 ULTユニーク", "en": "Lv775 ULT uniques with BFU effect"},
    "quick_tip_775": {"ja": "775 ULTユニーク（BFU以外）", "en": "Lv775 ULT uniques (excl. BFU)"},
    "quick_tip_800": {"ja": "800 DXユニーク装備", "en": "Lv800 DX unique items"},
    "quick_tip_900": {"ja": "900 ULTユニーク装備", "en": "Lv900 ULT unique items"},
    "quick_tip_1000": {"ja": "1000 ULTユニーク装備", "en": "Lv1000 ULT unique items"},
    "quick_tip_1100": {"ja": "1100 DXユニーク装備", "en": "Lv1100 DX unique items"},
    # 【1250 の条件とツールチップの「非ユニーク含む」について】
    # 1250 ボタンは「ULTフラグあり かつ 要求Lv==1250」だけで判定し、unique は条件にしていない。
    # 現行 item.dat では 1250 ULT 装備が54件あり、そのうち51件はユニーク装備だが、
    # 残り3件は uniqueData を持たない（is_unique=False）別枠の装備:
    #   - ID 5631: コラプテッドフォース・ダスター（ほうき, 要求Lv1250, DropLv1250, 効果721/722/931）
    #   - ID 5632: コラプテッドフォース・ブルーム（ほうき, 要求Lv1250, DropLv1250, 効果195/932）
    #   - ID 5633: コラプテッドフォース・ダークコア（ダークコア, 要求Lv1250, DropLv1250, 効果200/932）
    # 3件とも同じ Corrupted Force 系だが、uniqueData 6枠が未実装（全枠0xFFFF）で、
    # 通常効果は持つものの is_unique=False・DXなし・ULTフラグのみ。
    # Lua名もこの3件だけ未翻訳の「コラプテッドフォース…」で、他の1250装備は
    # 「堕落したフォース…／堕落した力の…」になっている（実装漏れ・未実装の可能性が高い）。
    # そのため unique を条件に入れるとこの3件が一括切替から漏れる。ゲーム更新で
    # uniqueData が追加されても「ULT && 要求Lv1250」なら引き続き対象に含まれる。
    # ツールチップは内部事情を出さず「1250 ULT装備」とだけ表示する（この3件も対象に含まれる）。
    "quick_tip_1250": {"ja": "1250 ULT装備", "en": "Lv1250 ULT items"},
    "quick_confirm_title": {"ja": "一括切り替えの確認", "en": "Confirm bulk toggle"},
    "quick_confirm_body": {
        "ja": "「{label}」（{count} 件）を一括変更します。\nON = 非表示 / OFF = 表示",
        "en": "\"{label}\" ({count} items) will be changed in bulk.\nON = hide / OFF = show",
    },
    "quick_on_btn": {"ja": "ON（非表示）", "en": "ON (Hide)"},
    "quick_off_btn": {"ja": "OFF（表示）", "en": "OFF (Show)"},
    "quick_cancel_btn": {"ja": "キャンセル", "en": "Cancel"},
    "quick_saved": {
        "ja": "「{label}」を{state}に適用しました（{count} 件）",
        "en": "Applied {state} to \"{label}\" ({count} items)",
    },
    "quick_no_targets": {
        "ja": "「{label}」に該当するアイテムが見つかりません。",
        "en": "No items matched \"{label}\".",
    },

    # drop_clean_engine.py
    "engine_title": {"ja": "RSC ドロップクリーン", "en": "RSC Drop Clean"},
    "target_process_frame": {"ja": "対象プロセス", "en": "Target Process"},
    "refresh_btn": {"ja": "更新", "en": "Refresh"},
    "pick_pid_btn": {"ja": "画面クリック", "en": "Pick window"},
    "pick_pid_tooltip": {
        "ja": "ゲーム画面をクリックしてPIDを取得します",
        "en": "Click the game window to get its PID",
    },
    "pick_pid_waiting_btn": {"ja": "クリック待機...", "en": "Waiting..."},
    "start_btn": {"ja": "開始", "en": "Start"},
    "stop_btn": {"ja": "停止", "en": "Stop"},
    "not_attached": {"ja": "停止中（「開始」を押してください）", "en": "Stopped (press Start)"},
    "selected_dc_label": {"ja": "選択中DC:", "en": "Selected DC:"},
    "hide_count_dash": {"ja": "非表示対象: - 件", "en": "Hidden items: -"},
    "hide_count_value": {"ja": "非表示対象: {count} 件", "en": "Hidden items: {count}"},
    "open_dc_settings_btn": {"ja": "DC設定", "en": "DC Settings"},
    "log_frame": {"ja": "ログ", "en": "Log"},
    "theme_to_light": {"ja": "ライトモードに切り替え", "en": "Switch to light mode"},
    "theme_to_dark": {"ja": "ダークモードに切り替え", "en": "Switch to dark mode"},
    "drop_list_title": {"ja": "ドロップリスト", "en": "Drop List"},
    "drop_list_sub": {
        "ja": "最近のドロップ　・　行をクリックで選択",
        "en": "Recent drops  ·  Click a row to select",
    },
    "drop_list_all": {"ja": "すべて", "en": "All"},
    "drop_list_show": {"ja": "ドロップリストを表示", "en": "Show drop list"},
    "drop_list_hide": {"ja": "ドロップリストを隠す", "en": "Hide drop list"},
    # 日本語版のみ表示する注意書き(英語版では出さない。t()は空文字だとjaへ
    # フォールバックするため、表示可否は呼び出し側で言語判定する)
    "drop_list_lua_note": {"ja": "Lua日本語がないものは英語表記のままです。", "en": ""},
    "drop_list_empty": {"ja": "ドロップはまだありません", "en": "No drops yet"},
    "view_log_btn": {"ja": "ログ", "en": "Log"},
    "view_drops_btn": {"ja": "ドロップ", "en": "Drops"},
    "col_time": {"ja": "時刻", "en": "Time"},
    "col_pos": {"ja": "座標", "en": "Pos"},
    "col_item": {"ja": "アイテム名", "en": "Item"},
    "col_opt": {"ja": "オプション", "en": "Options"},
    "rarity_normal": {"ja": "NORMAL", "en": "NORMAL"},
    "rarity_rare": {"ja": "RARE", "en": "RARE"},
    "rarity_unique": {"ja": "UNIQUE", "en": "UNIQUE"},
    "rarity_super": {"ja": "SUPER UNIQUE", "en": "SUPER UNIQUE"},

    "loading_item_dat": {"ja": "item.dat を読み込んでいます...", "en": "Loading item.dat..."},
    "item_dat_load_failed": {"ja": "item.dat 読込失敗: {err}", "en": "Failed to load item.dat: {err}"},
    "item_dat_load_success": {"ja": "item.dat 読込完了 ({count} 件)", "en": "item.dat loaded ({count} items)"},
    "item_dat_reloaded": {"ja": "item.dat を再読込しました ({count} 件)", "en": "item.dat reloaded ({count} items)"},
    "dc_applied": {"ja": "DC.dat 反映 (非表示対象 {hidden} 件)", "en": "DC.dat applied (hidden: {hidden})"},
    "dc_reapplied": {"ja": "DC.dat 再反映 (非表示対象 {hidden} 件)", "en": "DC.dat reapplied (hidden: {hidden})"},
    "dc_manual_reload": {
        "ja": "DC.dat を手動再読込しました (非表示対象 {hidden} 件)",
        "en": "DC.dat manually reloaded (hidden: {hidden})",
    },
    "dc_restored_from_profile": {
        "ja": "同階層の DC.dat が見つからなかったため、プロファイル『{profile}』から復元しました。",
        "en": "DC.dat was missing, so it was restored from profile '{profile}'.",
    },
    "process_list_updated": {"ja": "プロセス一覧を更新しました ({count} 件)", "en": "Process list refreshed ({count} found)"},
    "pid_pick_cancelled": {"ja": "PID選択をキャンセルしました。", "en": "PID selection cancelled."},
    "cannot_pick_while_monitoring": {
        "ja": "監視中は選択できません。先に「停止」してください。",
        "en": "Cannot select while monitoring. Please Stop first.",
    },
    "click_prompt": {"ja": "クリックしてください... (Escでキャンセル)", "en": "Click the game window... (Esc to cancel)"},
    "waiting_for_click": {"ja": "クリック待機中...", "en": "Waiting for click..."},
    "mouse_state_failed": {
        "ja": "マウス状態の取得に失敗しました(Windows環境で実行してください): {err}",
        "en": "Failed to get mouse state (please run on Windows): {err}",
    },
    "window_info_failed": {"ja": "ウィンドウ情報の取得に失敗しました: {err}", "en": "Failed to get window info: {err}"},
    "window_info_not_obtained": {
        "ja": "ウィンドウ情報を取得できませんでした。もう一度お試しください。",
        "en": "Could not get window info. Please try again.",
    },
    "unknown_process": {"ja": "不明なプロセス", "en": "Unknown process"},
    "process_name_warning": {
        "ja": "注意: クリックしたウィンドウのプロセス名は '{name}' です。{filter} ではない可能性があります。",
        "en": "Note: the clicked window's process name is '{name}', which may not be {filter}.",
    },
    "pid_selected": {
        "ja": "クリックしたウィンドウから PID={pid} ({name}) を選択しました。",
        "en": "Selected PID={pid} ({name}) from the clicked window.",
    },
    "pid_pinned": {
        "ja": "{entry} にPIDを固定しました",
        "en": "Pinned PID to {entry}",
    },
    "cannot_start_while_picking": {
        "ja": "PID選択中は開始できません。クリックして選択を完了するか、Escでキャンセルしてください。",
        "en": "Cannot start while picking a PID. Click to finish selecting, or press Esc to cancel.",
    },
    "no_process_selected": {
        "ja": "対象プロセスが選択されていません。「更新」で一覧を取得してください。",
        "en": "No target process selected. Click 'Refresh' to get the list.",
    },
    "attaching": {"ja": "アタッチ中... PID={pid}", "en": "Attaching... PID={pid}"},
    "stopping": {"ja": "停止中...", "en": "Stopping..."},
    "settings_open_failed": {
        "ja": "設定画面の起動に失敗しました: {err}",
        "en": "Failed to open the settings window: {err}",
    },
    "profile_changed_from_settings": {
        "ja": "設定画面でプロファイルを『{profile}』に変更しました (非表示対象 {hidden} 件)",
        "en": "Profile changed to '{profile}' in settings (hidden: {hidden})",
    },
    "attach_failed": {"ja": "アタッチ失敗: {err}", "en": "Attach failed: {err}"},
    "signature_not_found": {
        "ja": "シグネチャが見つかりませんでした。対象プロセスを確認してください。",
        "en": "Signature not found. Please check the target process.",
    },
    "table_not_found": {
        "ja": "ドロップテーブルの位置を特定できませんでした。(アップデートで構造が変わった可能性があります)",
        "en": "Could not locate the drop table. (The structure may have changed in an update.)",
    },
    "attach_success": {
        "ja": "アタッチ成功 PID={pid} data_start={addr}",
        "en": "Attach succeeded PID={pid} data_start={addr}",
    },
    "monitoring": {"ja": "ドロップクリーン実行中 PID={pid}", "en": "Drop Clean running PID={pid}"},
    "process_terminated": {
        "ja": "PID={pid} のプロセス終了を検知しました。監視を停止します(自動での他プロセスへの切替は行いません)。",
        "en": "Detected that PID={pid} has exited. Stopping monitoring (will not auto-switch to another process).",
    },
    "memory_access_failed": {
        "ja": "メモリアクセスに失敗したため監視を停止します: {err}",
        "en": "Stopping monitoring due to a memory access failure: {err}",
    },
    "update_title": {"ja": "アップデート", "en": "Update"},
    "update_available_message": {
        "ja": "新しいバージョンが利用可能です\n\nバージョン {new} が公開されました。現在のバージョンは {current} です。\nアップデートファイル（DropClean.exe）は GitHub Releases からダウンロードします。",
        "en": "A new version is available\n\nVersion {new} has been released. You are currently on {current}.\nThe update file (DropClean.exe) will be downloaded from GitHub Releases.",
    },
    "update_ok_btn": {"ja": "アップデート", "en": "Update"},
    "update_cancel_btn": {"ja": "後で", "en": "Later"},
    "update_progress_cancel_btn": {"ja": "キャンセル", "en": "Cancel"},
    "update_download_title": {"ja": "アップデートをダウンロード中", "en": "Downloading Update"},
    "update_downloading_label": {
        "ja": "{version} をダウンロードしています...",
        "en": "Downloading {version}...",
    },
    "update_progress_start": {"ja": "準備中...", "en": "Preparing..."},
    "update_progress_text": {
        "ja": "{percent}% ({done:,} / {total:,} バイト)",
        "en": "{percent}% ({done:,} / {total:,} bytes)",
    },
    "update_progress_bytes": {"ja": "{done:,} バイト", "en": "{done:,} bytes"},
    "update_cancelled": {
        "ja": "アップデートをキャンセルしました。",
        "en": "Update cancelled.",
    },
    "update_error_title": {"ja": "アップデートエラー", "en": "Update Error"},
    "update_download_failed": {
        "ja": "アップデートのダウンロードに失敗しました:\n{err}",
        "en": "Failed to download the update:\n{err}",
    },
    "update_verify_size_mismatch": {
        "ja": "ダウンロードしたファイルのサイズが一致しません (取得: {done} / 期待: {total})",
        "en": "Downloaded file size mismatch (got: {done} / expected: {total})",
    },
    "update_verify_hash_mismatch": {
        "ja": "ダウンロードしたファイルの検証(SHA256)に失敗しました。",
        "en": "Downloaded file failed verification (SHA256).",
    },
    "update_verify_not_exe": {
        "ja": "ダウンロードしたファイルがEXE形式ではありません。",
        "en": "The downloaded file is not a valid EXE.",
    },
    "update_apply_failed_rename_old": {
        "ja": "現在のEXEをバックアップに移動できませんでした。ファイルが他のプログラムに使用されていないか確認してください。",
        "en": "Could not move the current EXE to backup. Check that the file is not in use by another program.",
    },
    "update_apply_failed_rename_new": {
        "ja": "新しいEXEの配置に失敗しました。元のバージョンに戻しました。",
        "en": "Failed to place the new EXE. Restored the previous version.",
    },
    "update_apply_failed_launch": {
        "ja": "新しいバージョンの起動を確認できませんでした。現在のバージョンのまま続行します:\n{err}",
        "en": "Could not confirm that the new version started. Continuing with the current version:\n{err}",
    },
    "update_prepare_failed": {
        "ja": "更新ファイルの準備に失敗しました。現在のバージョンのまま続行します。",
        "en": "Failed to prepare the update file. Continuing with the current version.",
    },
    "update_new_not_ready": {
        "ja": "新しいバージョンの起動確認がタイムアウトしました。",
        "en": "Timed out waiting for the new version to finish starting.",
    },
    "update_applying_message": {
        "ja": "新しいバージョンを起動しています...",
        "en": "Starting the new version...",
    },
    "update_write_permission_failed": {
        "ja": "更新先フォルダに書き込みできません:\n{path}\n管理者権限やフォルダの書き込み権限を確認してください。",
        "en": "Cannot write to the update folder:\n{path}\nCheck administrator permissions and folder write access.",
    },
    "update_insufficient_space": {
        "ja": "更新に必要な空き容量が不足しています (必要: {needed:,} バイト / 空き: {free:,} バイト)",
        "en": "Not enough free disk space for the update (needed: {needed:,} bytes / free: {free:,} bytes)",
    },
    "update_finalize_failed": {
        "ja": "新しいバージョンは起動しましたが、DropClean.exe へのファイル置き換えに失敗しました。\nウイルス対策ソフトや同期ソフトのロックを確認し、アプリを再起動してください。",
        "en": "The new version started, but replacing DropClean.exe failed.\nCheck for locks by antivirus or sync software, then restart the app.",
    },
}


# ── 起動時の言語選択ダイアログ ──
def prompt_language_selection() -> str:
    """
    起動時に日本語/Englishを選択させるダイアログを表示する。
    選択結果("ja" または "en")を返す。ウィンドウを×で閉じた場合は "ja" を返す。

    注意: あえて既存のroot/Toplevelには依存せず、完全に独立した単発のtk.Tk()として
    表示している。「隠した(withdrawした)ウィンドウを親にしたtransientな子ウィンドウ」
    という組み方は、Windows環境では親が非表示のせいで子ウィンドウごと画面に一切
    描画されないまま固まることがあるため(見た目は無反応、Ctrl+Cも効かない)、
    そのパターンを避けている。
    """
    import tkinter as tk
    from tkinter import ttk

    result = {"lang": "ja"}

    win = tk.Tk()
    win.title("Language / 言語選択")
    win.resizable(False, False)

    frame = ttk.Frame(win, padding=24)
    frame.pack()

    ttk.Label(
        frame,
        text="言語を選択してください\nPlease select your language",
        justify="center",
    ).pack(pady=(0, 16))

    btn_frame = ttk.Frame(frame)
    btn_frame.pack()

    def choose(lang):
        result["lang"] = lang
        win.destroy()

    ttk.Button(btn_frame, text="日本語", width=14, command=lambda: choose("ja")).pack(side="left", padx=8)
    ttk.Button(btn_frame, text="English", width=14, command=lambda: choose("en")).pack(side="left", padx=8)

    win.protocol("WM_DELETE_WINDOW", lambda: choose("ja"))

    win.update_idletasks()
    ww, wh = win.winfo_width(), win.winfo_height()
    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    x = (sw - ww) // 2
    y = (sh - wh) // 2
    win.geometry(f"+{x}+{y}")

    # 前面に出す(admin権限コンソールから起動した場合など、裏に隠れて
    # 見落とされるのを防ぐ)。
    win.lift()
    win.attributes("-topmost", True)
    win.after(300, lambda: win.attributes("-topmost", False))
    win.focus_force()

    win.mainloop()
    return result["lang"]
