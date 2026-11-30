# discord-call-status

Discordで通話に参加すると、プロフィールのアクティビティに自動で「通話中」と表示するWindows向けの常駐スクリプトです。
個人通話（DM）・グループ通話・サーバーのボイスチャンネルのすべてに対応しています。

ユーザートークンの利用やクライアントの改造は行わず、Discord公式のRPC／Rich Presenceの仕組みだけを使っています。(セルフbotやbetter discordの利用は規約違反にあたるため)
今のところ改善や更新の予定は特にありません。オープンソースで規約にも抵触しないよう気を付けていますが使用は自己責任でお願いします。

## 主な機能

- 通話への参加・退出を検知し、「通話中」の表示を自動でON/OFF
- 通話の経過時間を表示（設定で切り替え可能）
- 通話の種類（個人通話／グループ通話／サーバー通話）の表示（任意）
- 初回だけOAuth2で認可し、以降はトークンを自動更新
- Discordを再起動しても自動で再接続
- 外部ライブラリ不要（Python標準ライブラリのみ）

## 仕組み

```
┌──────────────┐  名前付きパイプ(IPC)   ┌────────────────┐
│  本スクリプト  │ ───────────────────▶ │ Discord        │
│              │ ◀─────────────────── │ デスクトップ版   │
└──────┬───────┘                      └────────────────┘
       │ 認可コード → トークン交換
       ▼
┌──────────────┐
│ Discord API  │  (OAuth2 トークンエンドポイント)
└──────────────┘
```

1. **IPC接続**：ローカルのDiscordクライアントに名前付きパイプ（`\\?\pipe\discord-ipc-N`）で接続します。「オペコード＋長さ＋JSON」というプロトコルを自前で実装しています。
2. **認可**：`AUTHORIZE`（スコープは `rpc`、`rpc.voice.read`）で認可コードを取得し、OAuth2でアクセストークンに交換して `AUTHENTICATE` します。トークンは `token.json` に保存し、期限が切れたらリフレッシュトークンで更新します。
3. **通話状態の監視**：`GET_SELECTED_VOICE_CHANNEL` で、参加中の通話を一定間隔で確認します。
4. **表示の更新**：状態が変わったときだけ `SET_ACTIVITY` で表示を出したり消したりします。

## 動作環境

- Windows 10 / 11
- Python 3.9 以上
- Discord デスクトップ版（起動している必要があります）

## セットアップ

1. [Discord Developer Portal](https://discord.com/developers/applications) で「New Application」を作成します。アプリ名が表示の見出しになるので、「通話中」などにします。
2. 「OAuth2」画面で次の操作をします。
   - Client ID を控える
   - 「Reset Secret」で Client Secret を発行して控える
   - 「Redirects」に `http://127.0.0.1` を追加して保存する
3. 必要なら「General Information」でアプリのアイコンを設定します。
4. `config.example.json` をコピーして `config.json` を作成し、Client ID と Client Secret を入力します。
5. 実行します。

   ```
   py discord_call_status.py
   ```

6. 初回はDiscord上に認可画面が出るので、承認します。

終了するときは `Ctrl + C` を押します。終了時に表示も消えます。

## 設定（config.json）

| キー | 説明 | 既定値 |
|---|---|---|
| `client_id` | アプリの Client ID | （必須） |
| `client_secret` | アプリの Client Secret | （必須） |
| `redirect_uri` | Developer Portal に登録したリダイレクトURI | `http://127.0.0.1` |
| `details` | 詳細欄に出す文字列（空なら非表示） | `""` |
| `show_call_kind` | 通話の種類を表示するか | `false` |
| `show_elapsed` | 経過時間を表示するか | `true` |
| `activity_type` | 0=プレイ中 / 2=再生中 / 3=視聴中 / 5=競争中 | `0` |
| `poll_seconds` | 通話状態を確認する間隔（秒） | `3` |
| `status_display_type` | （任意）一覧などの短い表示に使う項目。0=アプリ名 / 1=state / 2=details | なし |

## 制限事項

- デスクトップ版Discordで参加した通話だけを検知します。スマホから参加した通話は検知できません。
- Discordが自動検知したゲームを同時にプレイしていると、メンバー一覧などの短い表示ではゲームが優先され、「通話中」は「+1」にまとめられます（プロフィールを開けば両方表示されます）。表示の優先順位を変える公式の手段はないため、通話中というステータスを前面に表示するようには変更できません。
- Discordの「アクティビティ状況を表示」をオフにすると、この表示も消えます。
- 仮に通話中の表示を残しながらゲームをしたい場合は手動でDiscordの**ゲームアクティビティ状況を表示**タプから起動中のゲームをゲームアクティビティから除外してもらう必要があります。手間にはなりますが規約に抵触しないよう作成するとこうなることは免れないので受け入れてください。

## セキュリティ

`config.json`（Client Secret）と `token.json`（アクセストークン）は `.gitignore` でリポジトリから除外しています。誤って公開してしまった場合は、Developer Portalで Client Secret を再発行し、`token.json` を削除してください。

## 使用技術

- Python 3（標準ライブラリのみ：`struct`、`json`、`urllib` など）
- Discord RPC（IPC）／Rich Presence
- OAuth2（認可コードフロー、リフレッシュトークン）
