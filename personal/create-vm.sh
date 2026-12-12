#!/usr/bin/env bash
# Cloud Shell から実行する: 無料枠のサーバー（e2-micro）を作り、Jarvis をセットアップする。
#
#   bash personal/create-vm.sh
#
# 作るサーバー: us-central1-a / e2-micro / 標準永続ディスク 20GB / Debian 12
# （Google Cloud の無料枠の条件どおり。スナップショットのスケジュールは付けない）
# 何度実行しても安全（サーバーが既にあれば作らずにセットアップだけ行う）。
set -euo pipefail

PROJECT_NAME="${PROJECT_NAME:-jarvis-server}"
VM_NAME="${VM_NAME:-jarvis}"
ZONE="${ZONE:-us-central1-a}"
SETUP_URL="https://raw.githubusercontent.com/hibiki10/OpenJarvis/main/personal/setup-server.sh"

step() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }

step "1/3 プロジェクト「${PROJECT_NAME}」を選択"
PROJECT_ID="$(gcloud projects list --filter="name=${PROJECT_NAME}" --format="value(projectId)" | head -n1)"
if [[ -z "${PROJECT_ID}" ]]; then
  echo "プロジェクト「${PROJECT_NAME}」が見つかりません。Google Cloud で作成済みか確認してください。" >&2
  exit 1
fi
gcloud config set project "${PROJECT_ID}" >/dev/null
echo "プロジェクトID: ${PROJECT_ID}"
gcloud services enable compute.googleapis.com

step "2/3 サーバー「${VM_NAME}」の作成（無料枠: e2-micro / 標準ディスク 20GB）"
if gcloud compute instances describe "${VM_NAME}" --zone="${ZONE}" >/dev/null 2>&1; then
  echo "サーバー「${VM_NAME}」は作成済みです。"
else
  gcloud compute instances create "${VM_NAME}" \
    --zone="${ZONE}" \
    --machine-type=e2-micro \
    --image-family=debian-12 \
    --image-project=debian-cloud \
    --boot-disk-size=20GB \
    --boot-disk-type=pd-standard
fi

step "3/3 サーバーに接続して Jarvis をセットアップ"
echo "サーバーの起動を待っています（1〜2分）..."
for i in $(seq 1 12); do
  if gcloud compute ssh "${VM_NAME}" --zone="${ZONE}" --quiet --command="true" >/dev/null 2>&1; then
    break
  fi
  sleep 10
done
gcloud compute ssh "${VM_NAME}" --zone="${ZONE}" --quiet -- -t \
  "curl -fsSL ${SETUP_URL} -o setup.sh && bash setup.sh"
