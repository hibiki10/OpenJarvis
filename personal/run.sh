#!/usr/bin/env bash
# 秘密情報を読み込んで Jarvis サーバーを起動する。
set -euo pipefail

SECRETS_FILE="${HOME}/.config/openjarvis/secrets.env"

if [[ ! -f "${SECRETS_FILE}" ]]; then
  echo "secrets.env が見つかりません: ${SECRETS_FILE}" >&2
  echo "personal/secrets.env.example をコピーして値を記入してください。" >&2
  exit 1
fi

set -a
# shellcheck disable=SC1090
source "${SECRETS_FILE}"
set +a

# リポジトリのルートで実行する
cd "$(dirname "$0")/.."

# systemd から起動された場合など、PATH に uv が無いときに備える
UV="$(command -v uv || echo "${HOME}/.local/bin/uv")"

# API サーバーと Gemini（cloud エンジン）用の追加パッケージも含めて起動する
exec "${UV}" run --extra server --extra inference-google jarvis serve "$@"
