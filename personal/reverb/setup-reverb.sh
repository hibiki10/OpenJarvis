#!/usr/bin/env bash
# リバーブ連携（v2）の常駐サービスを VM に入れる。既存の Jarvis（~/OpenJarvis・jarvis・jarvis-tts）には触れない。
#
#   - このディレクトリ（専用のチェックアウト）から reverb.py を systemd の jarvis-reverb として動かす
#   - 127.0.0.1:8002 だけで待ち受け、tailscale serve の /reverb で自分の端末にだけ見せる（Funnel は使わない）
#   - 設定は ~/.config/openjarvis/bridge.env（本人だけ読める。トークンはここにだけ置く）
#   - 送信モードの既定は off（何も送らない）。既存の設定値は上書きしない
#
# 使い方（VM 上）: BRIDGE_REPO_IN=owner/name BRIDGE_AUTHOR_IN=数値ID bash setup-reverb.sh
# 何度実行しても安全。
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ENV_FILE="$HOME/.config/openjarvis/bridge.env"
PORT=8002

step() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
die() { printf '\033[1;31m%s\033[0m\n' "$*" >&2; exit 1; }

[[ -f "$HERE/reverb.py" ]] || die "reverb.py が見つかりません"
[[ -f "$ENV_FILE" ]] && grep -q '^BRIDGE_GITHUB_TOKEN=' "$ENV_FILE" || die "トークンがありません: $ENV_FILE（第0段階の手順で保存してください）"

step "1/4 設定（$ENV_FILE）"
setkey() {  # 値が未設定のときだけ書く（上書きしない）
  local k="$1" v="$2"
  if ! grep -q "^$k=" "$ENV_FILE"; then printf '%s=%s\n' "$k" "$v" >> "$ENV_FILE"; echo "  $k を追加"; fi
}
[[ -n "${BRIDGE_REPO_IN:-}" ]] && setkey BRIDGE_REPO "$BRIDGE_REPO_IN"
[[ -n "${BRIDGE_AUTHOR_IN:-}" ]] && setkey BRIDGE_ANSWER_AUTHOR_ID "$BRIDGE_AUTHOR_IN"
setkey BRIDGE_SEND_MODE off
setkey BRIDGE_PORT "$PORT"
chmod 600 "$ENV_FILE"
grep -E '^BRIDGE_(REPO|ANSWER_AUTHOR_ID|SEND_MODE|PORT)=' "$ENV_FILE" | sed 's/^/  /'

step "2/4 読み取りの確認（GitHub には何も書きません）"
( set -a; source "$ENV_FILE"; set +a; python3 "$HERE/reverb.py" check )

step "3/4 常駐（systemd: jarvis-reverb）"
sudo tee /etc/systemd/system/jarvis-reverb.service >/dev/null <<UNIT
[Unit]
Description=Jarvis Reverb bridge (v2 async requests)
After=network-online.target
Wants=network-online.target

[Service]
User=${USER:-$(id -un)}
EnvironmentFile=$ENV_FILE
ExecStart=/usr/bin/python3 $HERE/reverb.py serve
Restart=on-failure
RestartSec=10
MemoryMax=120M

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now jarvis-reverb
sudo systemctl restart jarvis-reverb
sleep 2
systemctl is-active jarvis-reverb >/dev/null || { sudo journalctl -u jarvis-reverb -n 20 --no-pager; die "起動に失敗しました"; }
curl -fsS "http://127.0.0.1:$PORT/reverb/api/requests" >/dev/null && echo "  API OK"

step "4/4 自分の端末から開けるようにする（tailscale serve /reverb）"
sudo tailscale serve --bg --set-path /reverb "http://127.0.0.1:$PORT/reverb" >/dev/null
sudo tailscale serve status | sed 's/^/  /'
printf '\n\033[1;32m完了！\033[0m スマホで https://<VM の ts.net アドレス>/reverb/ を開くと、依頼の状況を確認できます。\n'
printf '送信モードは %s です（off のあいだは何も送りません）。\n' "$(grep '^BRIDGE_SEND_MODE=' "$ENV_FILE" | cut -d= -f2)"
