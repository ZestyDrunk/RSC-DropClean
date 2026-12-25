# RSC Drop Clean

RSC (Red Stone for Community) 用の外部ドロップクリーンツールです。
ゲームクライアントには手を加えず、外部プロセスとしてゲームのメモリを読み書きし、
指定したアイテムのドロップ座標を画面外へ書き換えて非表示にします。

## 特徴

- 日本語 / English のUI切り替え（初回起動時に選択、`settings.json` に保存）
- ライトモード / ダークモードの切り替え（画面右上のボタン、`settings.json` に保存）
- ツヤのある半透明ガラス調ボタン（ライトは黒文字・ダークは白文字）
- 対象プロセスの手動選択（更新ボタン / ゲーム画面クリック / PID指定）
- DC設定画面でアイテムごとに非表示対象を設定（プロファイル保存、最大10件）
- ドロップアイテムのログ表示：`[x,y][アイテム名][op1][op2][op3]`
  - オプション（接頭辞）は `special_prefixNames.lua` の名称に変換（luaに無いIDは item.dat の prefix 名を使用）
- ゲームのアップデートで構造が変わっても追従しやすいコードアンカー方式で
  ドロップテーブルを特定
- 配布用EXE（`DropClean.exe`）は起動時にGitHub Releasesの最新版を確認し、
  新しい版があればダイアログの「OK」だけでダウンロード・適用・再起動まで完了

## 動作環境

- Windows (管理者権限で実行してください)
- RSC クライアントが起動していること
- ソースから実行する場合：Python 3.13 系

## セットアップ（ソースから実行）

```
pip install -r requirements.txt
python drop_clean_engine.py
```

## ビルド（EXE作成）

```
python -m PyInstaller --clean --noconfirm DropClean.spec
```

`dist\DropClean.exe` が生成されます。

## 使い方

1. `DropClean.exe`（または `python drop_clean_engine.py`）を管理者として起動
2. 初回起動時は言語（日本語 / English）を選択
3. 「更新」でプロセス一覧を取得するか、「ゲーム画面をクリックして選択」で
   対象の `Red Stone.exe` を選択
4. 「開始」を押すとアタッチして監視を開始
5. 非表示対象のアイテムは「DC設定はこちら」から設定

## ファイル構成

| ファイル | 役割 |
|---|---|
| `drop_clean_engine.py` | 本体GUI・ドロップテーブル特定・書き換え・ログ |
| `item_dat_loader.py` | item.dat 復号、アイテム名/オプション名の読み込み |
| `i18n.py` | 日本語/英語のUI文言 |
| `ui_theme.py` | ライト/ダークテーマ、角丸ボタン、ドロップリストなどのUI部品 |
| `app_settings.py` | `settings.json` の読み書き |
| `dc_manager.py` | DCプロファイル管理 |
| `dc_setting_gui.py` | DC設定画面 |
| `packet_crypt.py` | item.dat 復号用テーブル・復号ロジック |
| `paths_common.py` | 共通パス処理 |
| `DropClean.spec` | PyInstaller ビルド定義 |
| `button_materials/` | ライト/ダーク用の半透明ガラスボタンPNG素材 |

## 注意事項

- ゲームメモリの読み取りには管理者権限が必要です
- ドロップクリーンは、ゲームのアップデートで内部構造が変わると動作しなくなる
  可能性があります。その場合はソースを更新して再ビルドしてください
- `settings.json` / `DC.dat` / `DC/` は利用者ごとのローカルデータです
  （リポジトリには含めないでください）
- 自動アップデートは `DropClean.exe` と同じフォルダに書き込める場所
  （例: デスクトップやドキュメント配下の専用フォルダ）に置いて使用してください。
  OneDrive等の同期フォルダや書込不可の場所では更新に失敗する場合があります
- 更新用の一時ファイルは同じフォルダに `DropClean.update` / `DropClean.old.exe`
  として作成され、次回起動時や次回更新時に整理されます
- ボタン素材は Backgroundsy「Glossy buttons (PSD)」
  (https://backgroundsy.com/psd/glossy-buttons-psd) をベースに加工したものです
