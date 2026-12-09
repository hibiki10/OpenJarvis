# 個人用 Jarvis セットアップ

OpenJarvis を個人アシスタントとして使うための設定ファイル一式です。
このリポジトリは公開されているため、**APIキー・トークン・チャットID・個人情報はコミットしないでください**。

| ファイル | 用途 |
| --- | --- |
| `config.example.toml` | `~/.openjarvis/config.toml` の雛形（cloud エンジン + gemini-2.5-flash、Telegram、記憶あり） |
| `SOUL.ja.md` | 人格設定。`~/.openjarvis/SOUL.md` にコピーして使う |
| `secrets.env.example` | `~/.config/openjarvis/secrets.env` の雛形 |
| `run.sh` | secrets.env を読み込んで `uv run jarvis serve` を起動 |
| `.gitignore` | 秘密情報・個人データの誤コミット防止 |

## セットアップ手順

1. 依存関係をインストールする（リポジトリのルートで）

   ```bash
   uv sync
   ```

2. 設定ファイルと人格設定を配置する

   ```bash
   mkdir -p ~/.openjarvis
   cp personal/config.example.toml ~/.openjarvis/config.toml
   cp personal/SOUL.ja.md ~/.openjarvis/SOUL.md
   ```

3. 秘密情報ファイルを作成し、値を記入する

   ```bash
   mkdir -p ~/.config/openjarvis
   cp personal/secrets.env.example ~/.config/openjarvis/secrets.env
   chmod 600 ~/.config/openjarvis/secrets.env
   # エディタで GEMINI_API_KEY と TELEGRAM_BOT_TOKEN を記入
   ```

   - `GEMINI_API_KEY`: Google AI Studio で発行
   - `TELEGRAM_BOT_TOKEN`: Telegram の @BotFather で Bot を作成して取得

4. （推奨）自分以外が Bot を使えないよう、`~/.openjarvis/config.toml` の
   `[channel.telegram] allowed_chat_ids` に自分のチャットIDを記入する。
   この値はローカルの設定ファイルにのみ書き、リポジトリには書かないこと。

5. 起動する

   ```bash
   ./personal/run.sh
   ```

   サーバーは `127.0.0.1` のみで待ち受けます。Telegram で Bot に話しかけて動作を確認してください。

## PC への移行手順（ローカル LLM に切り替える）

1. 移行先の PC にリポジトリをクローンし、`uv sync` を実行する。
2. 旧環境の `~/.openjarvis` ディレクトリを丸ごとコピーする（設定・SOUL.md・記憶 `memory_facts.jsonl` などを含む）。

   ```bash
   # 例: 旧環境で
   tar czf openjarvis-home.tgz -C ~ .openjarvis
   # 新しい PC で
   tar xzf openjarvis-home.tgz -C ~
   ```

   `~/.config/openjarvis/secrets.env` も必要に応じて安全な方法でコピーする（チャットやリポジトリ経由で送らない）。
3. [Ollama](https://ollama.com) をインストールし、使うモデルを取得する（例: `ollama pull qwen3:8b`）。
4. `~/.openjarvis/config.toml` を編集してエンジンを ollama に変更する。

   ```toml
   [engine]
   default = "ollama"

   [intelligence]
   default_model = "qwen3:8b"   # pull したモデル名
   ```

   ローカル LLM のみで使う場合、`GEMINI_API_KEY` は不要です。
5. `./personal/run.sh` で起動する。

## 既知の制約

- **日本語の文書検索がヒットしない**: 文書検索（memory の sqlite バックエンド）は英語向けのトークン分割を前提としており、
  日本語の文書・クエリでは検索結果がほとんど返りません。会話から抽出される記憶（`memory_facts.jsonl`）とは別の機能です。
- **Telegram の音声メッセージは未対応**: テキストメッセージのみ処理されます。
- **Render の無料プランは不向き**: 一定時間アクセスがないとスリープし、ディスクも永続化されないため、
  常駐が前提の Telegram Bot や、記憶ファイル・DB の保存に向きません。常時起動の PC や有料プランを使ってください。
