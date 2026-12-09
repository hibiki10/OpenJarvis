#!/usr/bin/env bash
# ~/.config/openjarvis/secrets.env を読み込んで Jarvis サーバーを起動する。
set -euo pipefail

SECRETS_FILE="${HOME}/.config/openjarvis/secrets.env"

if [[ ! -f "${SECRETS_FILE}" ]]; then
  echo "secrets file not found: ${SECRETS_FILE}" >&2
  echo "cp personal/secrets.env.example ${SECRETS_FILE} して値を記入してください。" >&2
  exit 1
fi

set -a
# shellcheck disable=SC1090
source "${SECRETS_FILE}"
set +a

# リポジトリのルートで実行する
cd "$(dirname "$0")/.."
exec uv run jarvis serve "$@"
