"""
Discord 通話中ステータス表示スクリプト（Windows / デスクトップ版Discord用）

仕組み:
  1. ローカルで動いている Discord クライアントに IPC（名前付きパイプ）で接続
  2. 初回だけ OAuth2 認可（rpc, rpc.voice.read）を行いトークンを保存
  3. 数秒ごとに「今どの通話に入っているか」を問い合わせ
  4. 通話に入ったら Rich Presence を表示、抜けたら消す

ユーザートークンは一切使わず、公式の RPC / Rich Presence の仕組みだけを使います。
外部ライブラリ不要（Python 3.9 以上）。
"""

import json
import os
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
TOKEN_PATH = BASE_DIR / "token.json"

API_BASE = "https://discord.com/api/v10"
SCOPES = ["rpc", "rpc.voice.read"]

# IPC のオペコード
OP_HANDSHAKE = 0
OP_FRAME = 1
OP_CLOSE = 2

# チャンネル種別（表示用）
CHANNEL_KIND = {
    1: "個人通話",
    2: "サーバー通話",
    3: "グループ通話",
    13: "ステージ",
}


def log(msg):
    print(time.strftime("[%H:%M:%S]"), msg, flush=True)


# ---------------------------------------------------------------------------
# 1. Discord クライアントとの IPC 接続
# ---------------------------------------------------------------------------
class DiscordIPC:
    """Discord の IPC プロトコルを最小限で実装したクラス。

    データの形式: [オペコード 4byte][長さ 4byte][JSON本体]（リトルエンディアン）
    """

    def __init__(self, client_id):
        self.client_id = client_id
        self.pipe = None

    def connect(self):
        # Discord は discord-ipc-0 〜 9 のどれかでパイプを開いている
        for i in range(10):
            try:
                self.pipe = open(rf"\\?\pipe\discord-ipc-{i}", "r+b", buffering=0)
                break
            except OSError:
                continue
        else:
            raise ConnectionError("Discordが見つかりません（デスクトップ版は起動していますか？）")

        self._send(OP_HANDSHAKE, {"v": 1, "client_id": self.client_id})
        op, data = self._recv()
        if op == OP_CLOSE or data.get("evt") != "READY":
            raise ConnectionError(f"ハンドシェイクに失敗しました: {data}")
        return data["data"]["user"]

    def close(self):
        if self.pipe:
            try:
                self.pipe.close()
            except OSError:
                pass
            self.pipe = None

    def _send(self, op, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.pipe.write(struct.pack("<II", op, len(body)) + body)

    def _recv_exact(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.pipe.read(n - len(buf))
            if not chunk:
                raise ConnectionError("Discordとの接続が切れました")
            buf += chunk
        return buf

    def _recv(self):
        op, length = struct.unpack("<II", self._recv_exact(8))
        return op, json.loads(self._recv_exact(length).decode("utf-8"))

    def command(self, cmd, args=None):
        """コマンドを送り、同じ nonce の応答が返るまで待つ。"""
        nonce = str(uuid.uuid4())
        self._send(OP_FRAME, {"cmd": cmd, "args": args or {}, "nonce": nonce})
        while True:
            op, data = self._recv()
            if op == OP_CLOSE:
                raise ConnectionError(f"Discordが接続を閉じました: {data}")
            if data.get("nonce") != nonce:
                continue  # 関係ないメッセージは読み飛ばす
            if data.get("evt") == "ERROR":
                raise RuntimeError(f"{cmd} が失敗しました: {data.get('data')}")
            return data.get("data")


# ---------------------------------------------------------------------------
# 2. OAuth2 認可とトークン管理
# ---------------------------------------------------------------------------
def request_token(cfg, form):
    """Discord のトークンエンドポイントに問い合わせ、結果を token.json に保存する。"""
    form = {"client_id": cfg["client_id"], "client_secret": cfg["client_secret"], **form}
    req = urllib.request.Request(
        f"{API_BASE}/oauth2/token",
        data=urllib.parse.urlencode(form).encode(),
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "DiscordCallStatus (personal script, 1.0)",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            token = json.load(res)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"トークン取得に失敗しました ({e.code}): {e.read().decode(errors='replace')}")

    token["expires_at"] = time.time() + token.get("expires_in", 0) - 60
    TOKEN_PATH.write_text(json.dumps(token, indent=2), encoding="utf-8")
    return token


def authorize_new(ipc, cfg):
    """Discord 上に認可画面を出し、承認されたらトークンに交換する。"""
    log("Discordに認可画面を表示します。Discord側で「認証」を押してください。")
    result = ipc.command("AUTHORIZE", {"client_id": cfg["client_id"], "scopes": SCOPES})
    form = {"grant_type": "authorization_code", "code": result["code"]}
    if cfg.get("redirect_uri"):
        form["redirect_uri"] = cfg["redirect_uri"]
    return request_token(cfg, form)


def get_token(ipc, cfg):
    """保存済みトークンを使う。期限切れなら更新、だめなら認可からやり直す。"""
    if TOKEN_PATH.exists():
        token = json.loads(TOKEN_PATH.read_text(encoding="utf-8"))
        if time.time() < token.get("expires_at", 0):
            return token
        try:
            log("トークンを更新します")
            return request_token(cfg, {"grant_type": "refresh_token", "refresh_token": token["refresh_token"]})
        except Exception as e:
            log(f"更新できなかったので認可をやり直します: {e}")
    return authorize_new(ipc, cfg)


def authenticate(ipc, cfg):
    token = get_token(ipc, cfg)
    try:
        ipc.command("AUTHENTICATE", {"access_token": token["access_token"]})
    except RuntimeError:
        # トークンが無効になっていた場合は1回だけ認可からやり直す
        TOKEN_PATH.unlink(missing_ok=True)
        token = authorize_new(ipc, cfg)
        ipc.command("AUTHENTICATE", {"access_token": token["access_token"]})


# ---------------------------------------------------------------------------
# 3. 表示内容（Rich Presence）の組み立て
# ---------------------------------------------------------------------------
def build_activity(cfg, channel, started_at):
    activity = {"type": cfg.get("activity_type", 0)}
    if cfg.get("details"):
        activity["details"] = cfg["details"]
    if cfg.get("show_call_kind"):
        activity["state"] = CHANNEL_KIND.get(channel.get("type"), "通話")
    if cfg.get("show_elapsed", True):
        activity["timestamps"] = {"start": started_at}
    if "status_display_type" in cfg:
        # 0=アプリ名 / 1=state / 2=details をメンバー一覧などの短い表示に使う
        activity["status_display_type"] = cfg["status_display_type"]
    return activity


def set_activity(ipc, activity):
    args = {"pid": os.getpid()}
    if activity is not None:
        args["activity"] = activity
    ipc.command("SET_ACTIVITY", args)  # activity を省略すると表示が消える


# ---------------------------------------------------------------------------
# 4. メインループ: 通話状態を監視して表示を切り替える
# ---------------------------------------------------------------------------
def watch(ipc, cfg):
    interval = cfg.get("poll_seconds", 3)
    current_id = None   # いま入っている通話のチャンネルID
    started_at = None   # 通話に入った時刻（経過時間表示用）

    while True:
        channel = ipc.command("GET_SELECTED_VOICE_CHANNEL")  # 通話していなければ None
        channel_id = channel["id"] if channel else None

        if channel_id != current_id:
            if channel:
                if current_id is None:
                    started_at = int(time.time())
                set_activity(ipc, build_activity(cfg, channel, started_at))
                log(f"通話を検知: {CHANNEL_KIND.get(channel.get('type'), '通話')} → 表示ON")
            else:
                set_activity(ipc, None)
                started_at = None
                log("通話終了 → 表示OFF")
            current_id = channel_id

        time.sleep(interval)


def load_config():
    if not CONFIG_PATH.exists():
        sys.exit("config.json がありません。config.example.json をコピーして作成してください。")
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    for key in ("client_id", "client_secret"):
        if not cfg.get(key) or "ここに" in str(cfg[key]):
            sys.exit(f"config.json の {key} を設定してください。")
    return cfg


def main():
    cfg = load_config()
    ipc = DiscordIPC(cfg["client_id"])

    while True:
        try:
            user = ipc.connect()
            log(f"Discordに接続しました（{user.get('username')}）")
            authenticate(ipc, cfg)
            log("認証OK。通話状態の監視を開始します（終了は Ctrl+C）")
            watch(ipc, cfg)
        except KeyboardInterrupt:
            try:
                set_activity(ipc, None)
            except Exception:
                pass
            ipc.close()
            log("終了しました")
            return
        except (ConnectionError, OSError) as e:
            log(f"{e} → 10秒後に再接続します")
            ipc.close()
            time.sleep(10)
        except RuntimeError as e:
            ipc.close()
            sys.exit(f"エラー: {e}")


if __name__ == "__main__":
    main()
