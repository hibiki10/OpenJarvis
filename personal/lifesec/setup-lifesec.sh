#!/usr/bin/env bash
# 生活秘書機能の常駐部分を VM に入れる（何度実行しても安全）。
#   - jarvis-lifesec：記憶の管理画面（127.0.0.1:8003、tailscale serve の /memory。Funnel は使わない）
#   - jarvis-knowledge（1 時間ごと）：共通知識の取得と要約、取得状況とトークンの期限の記録
# 既存の設定ファイル（~/.openjarvis/lifesec.toml）とデータは変更しない。
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
PY="$REPO/.venv/bin/python"
PORT=8003
step() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
die() { printf '\033[1;31m%s\033[0m\n' "$*" >&2; exit 1; }
[[ -x "$PY" ]] || die "Python が見つかりません: $PY"

step "1/3 管理画面（systemd: jarvis-lifesec）"
sudo tee /etc/systemd/system/jarvis-lifesec.service >/dev/null <<UNIT
[Unit]
Description=Jarvis memory admin (personal/lifesec)
After=network-online.target

[Service]
User=${USER:-$(id -un)}
WorkingDirectory=$REPO
Environment=JARVIS_LIFESEC_PORT=$PORT
ExecStart=$PY -m personal.lifesec serve
Restart=on-failure
RestartSec=10
MemoryMax=120M

[Install]
WantedBy=multi-user.target
UNIT

step "2/3 共通知識の取得（systemd: jarvis-knowledge、1 時間ごと）"
sudo tee /etc/systemd/system/jarvis-knowledge.service >/dev/null <<UNIT
[Unit]
Description=Refresh JARVIS knowledge digest (read-only)

[Service]
Type=oneshot
User=${USER:-$(id -un)}
WorkingDirectory=$REPO
ExecStart=$PY -m personal.lifesec sync
UNIT
sudo tee /etc/systemd/system/jarvis-knowledge.timer >/dev/null <<'UNIT'
[Unit]
Description=Refresh JARVIS knowledge digest hourly

[Timer]
OnBootSec=5min
OnUnitActiveSec=1h

[Install]
WantedBy=timers.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now jarvis-lifesec jarvis-knowledge.timer
sudo systemctl restart jarvis-lifesec
sudo systemctl start jarvis-knowledge.service || true
sleep 2
systemctl is-active jarvis-lifesec >/dev/null || { sudo journalctl -u jarvis-lifesec -n 20 --no-pager; die "管理画面の起動に失敗しました"; }
curl -fsS "http://127.0.0.1:$PORT/memory/api/state" >/dev/null && echo "  管理画面 OK"

step "3/3 自分の端末から開けるようにする（tailscale serve /memory）"
sudo tailscale serve --bg --set-path /memory "http://127.0.0.1:$PORT/memory" >/dev/null
sudo tailscale serve status | sed 's/^/  /'
printf '\n\033[1;32m完了！\033[0m スマホで https://<VM の ts.net アドレス>/memory/ を開くと、記憶の管理画面が表示されます。\n'
