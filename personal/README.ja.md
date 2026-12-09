# 個人用 Jarvis セットアップ

OpenJarvis を個人アシスタントとして使うための設定ファイル一式です。
このリポジトリは公開されているため、**APIキー・トークン・個人情報はこのフォルダにコミットしないでください。**

| ファイル | 内容 |
| --- | --- |
| `config.example.toml` | 設定ファイルの例（cloud エンジン + gemini-2.5-flash、記憶・Telegram 有効） |
| `SOUL.ja.md` | 日本語の人格設定（`~/.openjarvis/SOUL.md` にコピーして使う） |
| `secrets.env.example` | 秘密情報ファイルのひな形（キー名のみ） |
| `run.sh` | 秘密情報を読み込んで `uv run jarvis serve` を起動するスクリプト |
| `.gitignore` | 秘密情報・個人データの除外設定 |

## セットアップ手順

1. リポジトリを取得し、依存関係を入れる。
   ```bash
   git clone https://github.com/hibiki10/OpenJarvis.git
   cd OpenJarvis
   uv sync
   ```
2. 設定ファイルと人格設定をコピーする。
   ```bash
   mkdir -p ~/.openjarvis
   cp personal/config.example.toml ~/.openjarvis/config.toml
   cp personal/SOUL.ja.md ~/.openjarvis/SOUL.md
   ```
3. 秘密情報ファイルを作成し、値を記入する（リポジトリの外に置く）。
   ```bash
   mkdir -p ~/.config/openjarvis
   cp personal/secrets.env.example ~/.config/openjarvis/secrets.env
   chmod 600 ~/.config/openjarvis/secrets.env
   # エディタで GEMINI_API_KEY と TELEGRAM_BOT_TOKEN を記入
   ```
   - `GEMINI_API_KEY`: Google AI Studio で発行
   - `TELEGRAM_BOT_TOKEN`: Telegram の @BotFather でボットを作成して取得
4. Telegram の許可チャットIDを設定する。
   ボットに一度メッセージを送り、自分のチャットIDを確認したうえで、
   `~/.openjarvis/config.toml` の `[channel.telegram] allowed_chat_ids` に記入する
   （リポジトリ内の例ファイルには書かない）。
5. 起動する。
   ```bash
   ./personal/run.sh
   ```
   サーバーは `127.0.0.1` で待ち受けます（外部には公開されません）。

## PCへの移行手順

クラウド（Gemini）からローカルPCの Ollama に移行する場合の手順です。

1. 移行先PCに OpenJarvis と [Ollama](https://ollama.com) をインストールし、使うモデルを取得する。
   ```bash
   ollama pull <モデル名>
   ```
2. 旧環境の `~/.openjarvis` を丸ごと移行先PCにコピーする（設定・人格設定・記憶・DBが含まれる）。
   ```bash
   # 例: 旧環境から実行
   rsync -av ~/.openjarvis/ <移行先PC>:~/.openjarvis/
   ```
   `~/.config/openjarvis/secrets.env` も必要に応じて別途コピーする。
3. 移行先の `~/.openjarvis/config.toml` でエンジンを ollama に変更する。
   ```toml
   [engine]
   default = "ollama"

   [intelligence]
   default_model = "<モデル名>"
   ```
4. `./personal/run.sh` で起動し、Telegram から応答と記憶が引き継がれていることを確認する。

## 既知の制約

- **日本語の文書検索がヒットしない**: 現状の文書検索（メモリ検索）は日本語のテキストではうまくヒットしないことがあります。
- **Telegram の音声メッセージは未対応**: テキストメッセージのみ処理されます。
- **Render の無料プランは不向き**: スリープによる停止や、再起動でディスク上の記憶（`memory_facts.jsonl` や `*.db`）が消えるため、常駐する個人アシスタントには向きません。
