#!/usr/bin/env bash
# Jarvis 画面の「AI 音声」（Gemini の音声生成）を使えるようにする。
# 読み上げサーバー（personal/tts/tts_server.py）を systemd で常駐させ、
# tailscale serve で /tts に割り当てる（自分の端末だけから届く。インターネットには公開しない）。
#
# Cloud Shell から実行する:
#   gcloud compute ssh jarvis --zone=us-central1-a -- -t "cd ~/OpenJarvis && git pull --ff-only && bash personal/setup-tts.sh"
#
# 何度実行しても安全。
set -euo pipefail

REPO_DIR="${REPO_DIR:-$HOME/OpenJarvis}"
SECRETS_FILE="$HOME/.config/openjarvis/secrets.env"
TTS_PORT=8001

step() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m%s\033[0m\n' "$*"; }

[[ -f "$REPO_DIR/personal/tts/tts_server.py" ]] || { echo "tts_server.py が見つかりません（git pull を実行してください）" >&2; exit 1; }
[[ -f "$SECRETS_FILE" ]] || { echo "secrets.env が見つかりません: $SECRETS_FILE（先に setup-server.sh を実行してください）" >&2; exit 1; }

step "1/3 音声生成が使えるか確認（短い文を 1 回だけ音声にします）"
set -a; source "$SECRETS_FILE"; set +a
if ! python3 "$REPO_DIR/personal/tts/tts_server.py" --check; then
  warn "音声生成を使えませんでした。上の error の内容を確認してください。"
  warn "（無料枠で使えないモデルの場合などは、iPhone の声のまま使えます）"
  exit 1
fi

step "2/3 読み上げサーバーの常駐（systemd）"
sudo tee /etc/systemd/system/jarvis-tts.service >/dev/null <<UNIT
[Unit]
Description=Jarvis TTS (Gemini speech generation)
After=network-online.target
Wants=network-online.target

[Service]
User=$USER
EnvironmentFile=$SECRETS_FILE
Environment=JARVIS_TTS_PORT=$TTS_PORT
ExecStart=/usr/bin/python3 $REPO_DIR/personal/tts/tts_server.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now jarvis-tts
sudo systemctl restart jarvis-tts
for _ in $(seq 1 15); do
  curl -fsS "http://127.0.0.1:$TTS_PORT/tts/health" >/dev/null 2>&1 && break
  sleep 1
done
curl -sS "http://127.0.0.1:$TTS_PORT/tts/health"; echo

step "3/3 画面から届くようにする（tailscale serve /tts）"
sudo tailscale serve --bg --set-path /tts "http://127.0.0.1:$TTS_PORT/tts"
sudo tailscale serve status

printf '\n\033[1;32m完了！\033[0m Jarvis の画面を開き直し、右上の「⚙」で「AI 音声」を選んでください。\n'
