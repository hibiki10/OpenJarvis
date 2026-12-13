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

# 設定ファイルの default_model を起動時のモデルとして明示的に渡す。
# jarvis serve は、エンジンが知っている一覧にないモデル名（新しいモデルなど）を
# 「使えない」と判断して一覧の先頭のモデルに切り替えてしまうため。
# --model を引数で指定した場合はそちらを優先する。
CONFIG_FILE="${OPENJARVIS_HOME:-${HOME}/.openjarvis}/config.toml"
MODEL_ARGS=()
if [[ " $* " != *" --model "* && " $* " != *" -m "* && -f "${CONFIG_FILE}" ]]; then
  MODEL="$(sed -nE 's/^default_model *= *"([^"]+)".*/\1/p' "${CONFIG_FILE}" | head -n1)"
  if [[ -n "${MODEL}" ]]; then
    MODEL_ARGS=(--model "${MODEL}")
  fi
fi

# フォーク独自の機能（personal/briefing など）を読み込めるよう、リポジトリのルートを PYTHONPATH に加える
export PYTHONPATH="$(pwd)${PYTHONPATH:+:${PYTHONPATH}}"

# API サーバーと Gemini（cloud エンジン）用の追加パッケージも含めて起動する
exec "${UV}" run --extra server --extra inference-google jarvis serve "${MODEL_ARGS[@]}" "$@"
