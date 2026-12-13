#!/usr/bin/env bash
# Jarvis サーバーを Tailscale につなぎ、スマホ用の画面（personal/ui）を
# 自分の端末だけから開ける HTTPS のアドレスで公開する。
# インターネットには公開しない（同じ Tailscale アカウントの端末だけが見られる）。
#
# サーバー上で実行する:
#   bash ~/OpenJarvis/personal/setup-tailscale.sh
#
# Cloud Shell から実行する場合:
#   gcloud compute ssh jarvis --zone=us-central1-a -- -t "cd ~/OpenJarvis && git pull --ff-only && bash personal/setup-tailscale.sh"
#
# 何度実行しても安全。
set -euo pipefail

REPO_DIR="${REPO_DIR:-$HOME/OpenJarvis}"
UI_DIR="$REPO_DIR/personal/ui"
JARVIS_URL="http://127.0.0.1:8000"
TS_HOSTNAME="${TS_HOSTNAME:-jarvis}"

step() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m%s\033[0m\n' "$*"; }

if [[ ! -f "$UI_DIR/index.html" ]]; then
  echo "画面のファイルが見つかりません: $UI_DIR/index.html（git pull を実行してください）" >&2
  exit 1
fi

step "1/4 Tailscale のインストール"
if ! command -v tailscale >/dev/null 2>&1; then
  curl -fsSL https://tailscale.com/install.sh | sh
else
  echo "インストール済みです: $(tailscale version | head -n1)"
fi

step "2/4 Tailscale へのログイン"
if sudo tailscale status >/dev/null 2>&1; then
  echo "ログイン済みです。"
else
  echo "下に表示される https://login.tailscale.com/... のアドレスをブラウザで開き、"
  echo "iPhone の Tailscale アプリと同じアカウントでログインしてください。"
  sudo tailscale up --hostname="$TS_HOSTNAME"
fi

step "3/4 画面と Jarvis をつなぐ（tailscale serve）"
echo "初めての場合、HTTPS を有効にするためのアドレスが表示されることがあります。"
echo "その場合は、ブラウザで開いて有効にしてください（無料）。"
# 画面のファイルを / で、Jarvis の API を /v1 で配信する（同じアドレスなのでブラウザの制限に掛からない）
sudo tailscale serve --bg --set-path / "$UI_DIR"
sudo tailscale serve --bg --set-path /v1 "$JARVIS_URL/v1"
sudo tailscale serve status

step "4/4 確認"
DNS_NAME="$(sudo tailscale status --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')"
if curl -fsS "$JARVIS_URL/v1/info" >/dev/null 2>&1; then
  echo "Jarvis は動いています。"
else
  warn "Jarvis の API に応答がありません。journalctl -u jarvis -n 50 --no-pager で確認してください。"
fi
printf '\n\033[1;32m完了！ iPhone の Safari で次のアドレスを開いてください:\033[0m\n'
echo "  https://${DNS_NAME}/"
echo "（iPhone の Tailscale アプリで接続をオンにしておく必要があります）"
