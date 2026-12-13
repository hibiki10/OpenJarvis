#!/usr/bin/env bash
# Google Cloud の無料枠サーバー（Debian / Ubuntu）に個人用 Jarvis をセットアップする。
#
# 使い方（サーバーの SSH 画面に貼り付けて実行）:
#   curl -fsSL https://raw.githubusercontent.com/hibiki10/OpenJarvis/main/personal/setup-server.sh -o setup.sh && bash setup.sh
#
# 何度実行しても安全（既にある設定ファイルや秘密情報は上書きしない）。
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/hibiki10/OpenJarvis.git}"
REPO_DIR="${REPO_DIR:-$HOME/OpenJarvis}"
JARVIS_HOME="$HOME/.openjarvis"
SECRETS_DIR="$HOME/.config/openjarvis"
SECRETS_FILE="$SECRETS_DIR/secrets.env"
SERVICE_NAME="jarvis"

step() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m%s\033[0m\n' "$*"; }

if [[ $EUID -eq 0 ]]; then
  echo "root ではなく、通常のユーザーで実行してください（sudo は内部で使います）。" >&2
  exit 1
fi

# ---------------------------------------------------------------- swap
step "1/7 メモリ不足対策（スワップ 2GB）"
if [[ $(sudo swapon --noheadings --show | wc -l) -eq 0 ]]; then
  sudo fallocate -l 2G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile >/dev/null
  sudo swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
  echo "スワップを追加しました。"
else
  echo "スワップは設定済みです。"
fi

# ---------------------------------------------------------------- packages
step "2/7 必要なパッケージのインストール"
# 起動直後は自動更新が apt を使っていることがあるので、終わるまで待つ（最大10分）
echo "サーバーの自動更新が終わるのを待っています（数分かかることがあります）..."
for _ in $(seq 1 120); do
  pgrep -x unattended-upgr >/dev/null || pgrep -x apt-get >/dev/null || pgrep -x dpkg >/dev/null || break
  sleep 5
done
sudo apt-get -o DPkg::Lock::Timeout=600 update -qq
sudo apt-get -o DPkg::Lock::Timeout=600 install -y -qq git curl ca-certificates python3 >/dev/null
if ! command -v uv >/dev/null 2>&1 && [[ ! -x "$HOME/.local/bin/uv" ]]; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
export PATH="$HOME/.local/bin:$PATH"
uv --version

# ---------------------------------------------------------------- repo
step "3/7 OpenJarvis の取得"
if [[ -d "$REPO_DIR/.git" ]]; then
  git -C "$REPO_DIR" pull --ff-only
else
  git clone --depth 1 "$REPO_URL" "$REPO_DIR"
fi

step "4/7 依存関係のインストール（数分かかります）"
(cd "$REPO_DIR" && uv sync --extra server --extra inference-google)

# ---------------------------------------------------------------- config
step "5/7 設定ファイルと人格設定"
mkdir -p "$JARVIS_HOME"
CONFIG_FILE="$JARVIS_HOME/config.toml"
if [[ ! -f "$CONFIG_FILE" ]]; then
  cp "$REPO_DIR/personal/config.example.toml" "$CONFIG_FILE"
  echo "作成: $CONFIG_FILE"
else
  echo "既存の $CONFIG_FILE を使います。"
fi
if [[ ! -f "$JARVIS_HOME/SOUL.md" ]]; then
  cp "$REPO_DIR/personal/SOUL.ja.md" "$JARVIS_HOME/SOUL.md"
  echo "作成: $JARVIS_HOME/SOUL.md"
fi

# ---------------------------------------------------------------- secrets
step "6/7 APIキーとボットのトークン"
mkdir -p "$SECRETS_DIR"
chmod 700 "$SECRETS_DIR"
[[ -f "$SECRETS_FILE" ]] || cp "$REPO_DIR/personal/secrets.env.example" "$SECRETS_FILE"
chmod 600 "$SECRETS_FILE"

get_secret() { grep -E "^$1=" "$SECRETS_FILE" | head -n1 | cut -d= -f2- || true; }
set_secret() {
  local key="$1" value="$2" tmp
  tmp="$(mktemp)"
  grep -vE "^$key=" "$SECRETS_FILE" > "$tmp" || true
  printf '%s=%s\n' "$key" "$value" >> "$tmp"
  cat "$tmp" > "$SECRETS_FILE"
  rm -f "$tmp"
}
ask_secret() {
  local key="$1" label="$2" value=""
  if [[ -n "$(get_secret "$key")" ]]; then
    echo "$key は設定済みです。"
    return
  fi
  while [[ -z "$value" ]]; do
    # 入力内容は画面に表示しない
    read -rsp "$label を貼り付けて Enter: " value < /dev/tty
    echo
    # 複数行を貼り付けた場合に残る行を読み捨てる（次の質問に流れ込まないように）
    while read -rs -t 0.3 _ < /dev/tty; do :; done
    # ブラウザのターミナルが貼り付け時に付ける目に見えない記号（ESC[200~ と ESC[201~）を取り除く
    value="${value//$'\e[200~'/}"
    value="${value//$'\e[201~'/}"
    value="${value//$'\e'/}"
    # 貼り付け時に紛れ込んだ空白や改行を取り除く（キーやトークンに空白は含まれない）
    value="${value//[[:space:]]/}"
    # 英数字と . : _ - 以外（日本語など）が混ざっていたら入れ直してもらう
    if [[ -n "$value" && ! "$value" =~ ^[A-Za-z0-9.:_-]+$ ]]; then
      local bad
      bad="$(printf '%s' "$value" | tr -d 'A-Za-z0-9.:_-' | head -c 20)"
      warn "英数字以外の文字（${bad}）が混ざっています。もう一度貼り付けてください。"
      value=""
    elif [[ -n "$value" ]]; then
      # 何が入ったか確認できるよう、最初と最後の4文字と文字数だけ表示する
      echo "受け取りました: ${value:0:4}…${value: -4}（${#value}文字）"
    fi
  done
  set_secret "$key" "$value"
  echo "$key を保存しました。"
}
# 以前の実行で壊れた値（日本語や空白が混ざったもの）が保存されていたら消す
for key in GEMINI_API_KEY TELEGRAM_BOT_TOKEN; do
  saved="$(get_secret "$key")"
  if [[ -n "$saved" && ! "$saved" =~ ^[A-Za-z0-9.:_-]+$ ]]; then
    warn "$key に英数字以外の文字が混ざっていたので、入れ直してください。"
    set_secret "$key" ""
  fi
done

ask_secret GEMINI_API_KEY "Gemini の API キー"

# Gemini の API キーが使えるか確認する（間違っていれば入れ直してもらう）
gemini_key_ok() {
  local code
  code="$(curl -s -o /dev/null -w '%{http_code}' \
    -H "x-goog-api-key: $(get_secret GEMINI_API_KEY)" \
    "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1" || true)"
  case "$code" in
    200) return 0 ;;
    400|401|403) return 1 ;;
    *)
      # ネットワークの都合などで確認できないときは、止めずに先へ進む
      warn "Gemini の API キーを確認できませんでした（応答: ${code}）。このまま進めます。"
      return 0 ;;
  esac
}
until gemini_key_ok; do
  warn "Gemini の API キーが正しくないようです。もう一度入力してください。"
  set_secret GEMINI_API_KEY ""
  ask_secret GEMINI_API_KEY "Gemini の API キー"
done
echo "Gemini の API キーを確認しました。"
ask_secret TELEGRAM_BOT_TOKEN "Telegram ボットのトークン"

# トークンが正しいか確認し、ボットのユーザー名を取得する（間違っていれば入れ直してもらう）
bot_username() {
  curl -sS "https://api.telegram.org/bot$(get_secret TELEGRAM_BOT_TOKEN)/getMe" 2>/dev/null | python3 -c '
import json, sys
try:
    data = json.load(sys.stdin)
except Exception:
    data = {}
print(data.get("result", {}).get("username", "") if data.get("ok") else "")
' || true
}
BOT_NAME="$(bot_username)"
while [[ -z "$BOT_NAME" ]]; do
  warn "Telegram ボットのトークンが正しくないようです。もう一度入力してください。"
  set_secret TELEGRAM_BOT_TOKEN ""
  ask_secret TELEGRAM_BOT_TOKEN "Telegram ボットのトークン"
  BOT_NAME="$(bot_username)"
done
echo "ボット @${BOT_NAME} を確認しました。"

# 許可するチャットIDの設定（空欄だと誰からのメッセージにも応答してしまう）
current_ids="$(sed -nE 's/^allowed_chat_ids *= *"(.*)".*/\1/p' "$CONFIG_FILE" | head -n1)"
if [[ -z "$current_ids" ]]; then
  # 実行中の Jarvis がメッセージを受け取ってしまわないよう、先に止める
  sudo systemctl stop "$SERVICE_NAME" 2>/dev/null || true
  chat_id=""
  while [[ -z "$chat_id" ]]; do
    echo
    echo "スマホの Telegram で @${BOT_NAME} を開き、「開始」を押してから何かメッセージ（例: こんにちは）を送ってください。"
    echo "（ボットのページ: https://t.me/${BOT_NAME} ）"
    read -rp "送ったら Enter を押してください: " _ < /dev/tty
    chat_id="$(curl -sS "https://api.telegram.org/bot$(get_secret TELEGRAM_BOT_TOKEN)/getUpdates" | python3 -c '
import json, sys
data = json.load(sys.stdin)
ids = [str(u["message"]["chat"]["id"]) for u in data.get("result", []) if "message" in u]
print(ids[-1] if ids else "")
')" || chat_id=""
    if [[ -z "$chat_id" ]]; then
      warn "@${BOT_NAME} へのメッセージがまだ届いていません。送ったボットの名前が @${BOT_NAME} か確認して、もう一度送ってください。"
    fi
  done
  sed -i -E "s/^allowed_chat_ids *= *\"\"/allowed_chat_ids = \"${chat_id}\"/" "$CONFIG_FILE"
  echo "チャットID ${chat_id} からのメッセージだけに応答するよう設定しました。"
else
  echo "許可するチャットIDは設定済みです: $current_ids"
fi

# ---------------------------------------------------------------- service
step "7/7 自動起動の設定（systemd）"
sudo tee "/etc/systemd/system/${SERVICE_NAME}.service" >/dev/null <<UNIT
[Unit]
Description=Personal Jarvis (OpenJarvis)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$USER
WorkingDirectory=$REPO_DIR
Environment=PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin
ExecStart=$REPO_DIR/personal/run.sh
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable "$SERVICE_NAME" >/dev/null 2>&1
sudo systemctl restart "$SERVICE_NAME"

sleep 5
if systemctl is-active --quiet "$SERVICE_NAME"; then
  printf '\n\033[1;32m完了！ スマホの Telegram からボットに話しかけてください。\033[0m\n'
else
  warn "起動に失敗した可能性があります。ログを確認してください:"
  echo "  journalctl -u $SERVICE_NAME -n 50 --no-pager"
fi
cat <<'TIPS'

よく使うコマンド:
  ログを見る      journalctl -u jarvis -f
  再起動          sudo systemctl restart jarvis
  停止            sudo systemctl stop jarvis
  最新版に更新    bash ~/OpenJarvis/personal/setup-server.sh
TIPS
