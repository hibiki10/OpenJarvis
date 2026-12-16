# 個人用 Jarvis セットアップ

OpenJarvis を個人アシスタントとして使うための設定ファイル一式です。
このリポジトリは公開されているため、**APIキー・トークン・個人情報はこのフォルダにコミットしないでください。**

| ファイル | 内容 |
| --- | --- |
| `config.example.toml` | 設定ファイルの例（cloud エンジン + gemini-3.5-flash-lite、記憶・Telegram 有効） |
| `SOUL.ja.md` | 日本語の人格設定（`~/.openjarvis/SOUL.md` にコピーして使う） |
| `secrets.env.example` | 秘密情報ファイルのひな形（キー名のみ） |
| `run.sh` | 秘密情報を読み込んで `uv run jarvis serve` を起動するスクリプト |
| `create-vm.sh` | Cloud Shell から無料枠のサーバーを作り、セットアップまで行うスクリプト |
| `setup-tailscale.sh` | サーバーを Tailscale につなぎ、スマホ用の画面を自分の端末だけに配信するスクリプト |
| `reverb/` | 外部の相談相手（リバーブ）への非同期依頼（GitHub の非公開リポジトリ経由・v2）。送信キュー・常駐サービス・スマホ画面 |
| `setup-tts.sh`・`tts/` | 画面の「AI 音声」用の読み上げサーバー（Gemini の音声生成） |
| `lifesec/` | 生活秘書機能（承認済みの共通知識・Google カレンダー・家計シートの読み取り、記憶の一覧と修正記録）。外部 AI への送信は既定でオフ |
| `briefing/` | 「おはよう」で天気とニュースを返す朝のブリーフィング（設定例 `briefing.example.toml`） |
| `ui/` | スマホ用の Jarvis 画面（ホログラム風 HUD。ホーム画面に追加して使う。音声入力・読み上げ対応） |
| `setup-server.sh` | クラウドのサーバーに一式をセットアップするスクリプト（スマホだけで始める場合） |
| `.gitignore` | 秘密情報・個人データの除外設定 |

## スマホだけで始める（Google Cloud の無料枠サーバー）

PCを使わず、スマホのブラウザと Telegram アプリだけでセットアップする手順です。
Jarvis は Google Cloud の無料枠のサーバー（e2-micro）で24時間動き、スマホの Telegram から話しかけます。
Jarvis が Telegram に自分からメッセージを取りに行く方式なので、ポート開放や外部公開の設定は不要です。

### 1. 事前準備（スマホ）
1. **Gemini の API キー**: ブラウザで Google AI Studio（aistudio.google.com）を開き、「Get API key」からキーを作成してコピーしておく。
2. **Telegram のボット**: Telegram アプリで `@BotFather` を開き、`/newbot` を送ってボットの名前を決める。表示されたトークンをコピーしておく。

### 2. サーバーを作る：かんたんな方法（Cloud Shell）
スマホでは Google Cloud の管理画面が重く、貼り付けもしにくいので、こちらがおすすめ。
1. Google Cloud（console.cloud.google.com）で請求先アカウント（クレジットカード）を登録し、`jarvis-server` という名前のプロジェクトを作っておく。
2. スマホのブラウザで次のリンクを開く（Cloud Shell が開き、このリポジトリが自動で取り込まれる）。
   https://shell.cloud.google.com/cloudshell/editor?cloudshell_git_repo=https%3A%2F%2Fgithub.com%2Fhibiki10%2FOpenJarvis&cloudshell_git_branch=main&show=terminal
3. リポジトリを「信頼する」かどうか聞かれたら、**「信頼する」を選ぶ**（信頼しないとエフェメラルモードになり、gcloud にログインされていないため失敗する）。「Cloud Shell の承認」が出たら「承認」を押す。
4. 黒い画面で次のとおり入力して Enter（貼り付け不要の短いコマンド）。
   ```bash
   bash personal/create-vm.sh
   ```
   無料枠の条件どおりのサーバー（us-central1-a / e2-micro / 標準永続ディスク 20GB）を作り、そのまま「3. セットアップスクリプトを実行する」の内容まで進む。

### 2'. サーバーを作る：管理画面で作る場合（スマホのブラウザ）
1. Google Cloud（console.cloud.google.com）にログインし、案内に従ってプロジェクトを作る。請求先アカウントの登録（クレジットカード）が必要。
   ページが崩れる場合は、ブラウザのメニューで「PC版サイト」に切り替える。
2. メニュー →「Compute Engine」→「VM インスタンス」→「インスタンスを作成」。初回は API の有効化を求められるので有効にする。
3. **無料枠に収めるため、次のとおりに設定する**（違う値にすると課金される）。
   | 項目 | 設定値 |
   | --- | --- |
   | リージョン | `us-west1`、`us-central1`、`us-east1` のいずれか |
   | マシンタイプ | `e2-micro` |
   | ブートディスク | OS: Debian、ディスクの種類: **標準永続ディスク**、サイズ: 30GB 以下 |
   ファイアウォールの「HTTP / HTTPS トラフィックを許可」はチェック不要。
4. 「作成」を押し、起動したら一覧の「SSH」ボタンを押す。ブラウザ上に黒いコマンド画面が開く。

### 3. セットアップスクリプトを実行する（SSH 画面）
次の1行を貼り付けて Enter を押す。
```bash
curl -fsSL https://raw.githubusercontent.com/hibiki10/OpenJarvis/main/personal/setup-server.sh -o setup.sh && bash setup.sh
```
途中で次のことを聞かれる（入力したキーやトークンは画面に表示されない）。
1. Gemini の API キー → 貼り付けて Enter
2. Telegram ボットのトークン → 貼り付けて Enter
3. 「ボットにメッセージを送ってください」→ スマホの Telegram で自分のボットに「こんにちは」などを送り、SSH 画面に戻って Enter

最後に「完了！」と表示されたら、Telegram からボットに話しかける。
送ったチャットのIDが自動で `allowed_chat_ids` に登録され、**自分以外からのメッセージには応答しない**設定になる。

### よく使うコマンド（SSH 画面）
| やりたいこと | コマンド |
| --- | --- |
| ログを見る | `journalctl -u jarvis -f` |
| 再起動 | `sudo systemctl restart jarvis` |
| 停止 | `sudo systemctl stop jarvis` |
| 最新版に更新 | `bash ~/OpenJarvis/personal/setup-server.sh` |
| 人格設定を編集 | `nano ~/.openjarvis/SOUL.md` の後に再起動 |

サーバーは再起動されても Jarvis が自動で立ち上がります。

## スマホ用の画面で使う（Tailscale）

Telegram のほかに、ホーム画面に置ける専用の画面（`personal/ui/`）から話しかけられます。
画面は Tailscale（個人利用は無料）を通して、**同じ Tailscale アカウントの端末だけ**に配信され、インターネットには公開されません。

1. iPhone に Tailscale アプリを入れ、アカウントを作ってログインする（Google アカウントで可）。接続をオンにする。
2. Cloud Shell で次を実行する。
   ```bash
   gcloud compute ssh jarvis --zone=us-central1-a -- -t "cd ~/OpenJarvis && git pull --ff-only && bash personal/setup-tailscale.sh"
   ```
   途中で表示されるログイン用のアドレスと、HTTPS を有効にするアドレスをブラウザで開いて許可する。
3. 最後に表示される `https://jarvis.○○○.ts.net/` を iPhone の Safari で開き、共有ボタン →「ホーム画面に追加」。
4. 右上の「読み上げ」をオンにすると、返事を声で読み上げる。マイクボタンで話しかけられる（初回はマイクの許可が必要）。
5. 「⚙」の「続けて会話する」がオンなら、マイクを 1 回押すと返事のあと自動で聞き取りを再開する（もう一度マイクを押すか「終わり」で終了）。
6. 右上の「⚙」で声の種類・速さ・高さを変えられる。選べるのは iPhone に入っている日本語の声だけ（「設定」→「アクセシビリティ」→「読み上げコンテンツ」→「声」→「日本語」で追加できる）。

### AI 音声（Gemini の音声生成）を使う

「⚙」で「AI 音声」を選ぶと、Gemini の音声生成で読み上げる。使う前に、サーバー側で読み上げサーバーを用意する（Cloud Shell で 1 行）。

```
gcloud compute ssh jarvis --zone=us-central1-a -- -t "cd ~/OpenJarvis && git pull --ff-only && bash personal/setup-tts.sh"
```

- 最初に短い文を 1 回だけ音声にして、使えるか確認する。使えなければ止まり、画面は iPhone の声のまま使える。
- 音声モデルは、API のモデル一覧から自動で選ぶ（`JARVIS_TTS_MODEL` で固定もできる）。
- 既定では本文だけを送る（話し方の指示を付けると、指示の文まで読み上げられることがあったため）。付けたい場合は `JARVIS_TTS_STYLE` に短い英語で指定する。
- 返事は文字を少しずつ受け取りながら表示し（ストリーミング）、1 文目が届いた時点でその文の音声づくりを始める。2 文目以降も届きしだい順番に音声にして続けて読み上げる。
- 画面右下の `1ST`（最初の文字まで）・`END`（返事が全部届くまで）・`VOX`（声が出始めるまで）で、どこに時間がかかっているかを確認できる。
- 返事を速くするには、サーバーの `~/.openjarvis/config.toml` の `[server]` に `agent = "simple"` を書く（`config.example.toml` 参照）。既定の `orchestrator` は道具を使うためにモデルを何度も呼ぶので遅く、返事も最後にまとめて届く。
- 読み上げサーバーは `127.0.0.1:8001` だけで待ち受け、`tailscale serve` の `/tts` 経由で自分の端末からだけ届く。
- 料金：課金を設定していない API キーなら請求は発生しない（無料枠を超えるとエラーになり、iPhone の声に切り替わる）。無料枠では送った文章が Google の改善に使われる場合がある。

できないこと：「Hey Jarvis」のような常時待ち受けは、iPhone の制限でできない（画面を開いてマイクボタンを押す）。

## リバーブへの非同期依頼（v2）

外部の相談相手（リバーブ）に、GitHub の**非公開の通信専用リポジトリ**を郵便受けにして依頼を送り、回答を受け取る。即時応答（チャット・Telegram）とは別の常駐サービスで、既存の Jarvis には手を入れない。

- 依頼：ドラフト PR（タイトル `JARVIS-REVERB-v2 <request_id>`、本文は JSON 1 個）。回答：その PR へのコメント（JSON 1 件）。
- 送信キュー：SQLite（`~/.openjarvis/reverb.db`、request_id は UNIQUE）。送信担当は 1 つだけで、古い順・未解決は 1 件まで・PR 作成は 31 分以上の間隔。
- 結果が分からない送信は、同じブランチの PR を探して照合する（PR を増やさない。照合できるまで後続も止める）。
- 回答は投稿者の数値 ID・request_id・nonce・status・answer の型をすべて照合した 1 件だけを採用。一致が複数なら異常として停止。5 分で「保留」表示（自動再送はしない）、24 時間でタイムアウトとして停止。
- 回答は表示と読み上げだけ。承認が必要な操作（予定・記憶・送信・購入・削除・変更）は何も実行しない。
- 送らないもの：個人情報・秘密・未公開の情報・URL・コード。画面とサーバーの両方で、URL・メール・電話番号・鍵らしき文字列などを含む依頼を受け付けない。
- 送信モード（`BRIDGE_SEND_MODE`）：`off`（既定。何も送らない）／`accept`（受け入れ試験の依頼だけ）／`on`（本番）。

### メイン会話からの利用（`personal/ui`）

メインの画面（`/`）からも、同じキュー（`/reverb/api/requests`、`source=chat`）に依頼できる。通信は上の常駐サービスがすべて行い、31 分間隔などの制限もそのまま守る。

- 明示的な依頼：「リバーブに聞いて、〜」「〜をリバーブで調べて」「リバーブに分析して、〜」。Gemini には送らず、質問の文章だけをキューに入れる（調べて→調査、分析して→分析、それ以外→相談）。内容が短すぎる・ないときは聞き返す。
- 自動判断：比較・調査・根拠・メリットとデメリットなどを求める長めの質問のときだけ、普段の返事のあとに「リバーブに頼みますか？」と提案する。送るのはボタンを押したときだけ。あいさつ・天気・予定・記憶などの日常会話では提案しない（⚙ の設定で提案をオフにできる）。
- 送らないもの：会話の履歴・予定・記憶は送らない。URL・メール・電話番号・鍵らしき文字列や、「私の予定」「削除して」など個人データや実行を伴う依頼は、送る前に止める（サーバー側でも同じ確認をする）。
- 回答待ちの間も普段どおり会話できる。左下の計器 `REVERB` に「回答待ち」「送信 ○分後」などを表示し、受け付け時には送信見込み時刻（31 分間隔の理由つき）を返事で伝える。
- 回答が届くと、会話に「REVERB」の吹き出しで表示し、知らせ音のあと読み上げる（読み上げ OFF のときは音だけ）。話している最中や聞き取り中は、終わるまで待ってから知らせる。

### 設定（VM の `~/.config/openjarvis/bridge.env`、本人だけ読める）

| キー | 内容 |
| --- | --- |
| `BRIDGE_GITHUB_TOKEN` | fine-grained トークン。対象は通信専用リポジトリ 1 つだけ、権限は Contents と Pull requests の読み書き（Metadata は自動） |
| `BRIDGE_REPO` | 通信専用リポジトリ（owner/name） |
| `BRIDGE_ANSWER_AUTHOR_ID` | 回答を投稿するアカウントの数値 ID |
| `BRIDGE_SEND_MODE` | `off` / `accept` / `on` |

### 入れ方（既存の `~/OpenJarvis` とは別の場所に置く）

```
git clone -q --depth 1 --filter=blob:none --sparse https://github.com/<このフォーク> ~/jarvis-reverb
git -C ~/jarvis-reverb sparse-checkout set personal/reverb
BRIDGE_REPO_IN=<owner/name> BRIDGE_AUTHOR_IN=<数値ID> bash ~/jarvis-reverb/personal/reverb/setup-reverb.sh
```

スマホでは `https://<VM の ts.net アドレス>/reverb/` を開く（ホーム画面に追加できる）。状況の確認は VM で `python3 ~/jarvis-reverb/personal/reverb/reverb.py status`（`bridge.env` を読み込んで実行）。

### テスト

```
python3 -m unittest personal/reverb/test_reverb.py -v
```

仮の GitHub（`fake_github.py`）だけを使い、本物には送らない。

## 生活秘書機能（`personal/lifesec`、試験段階）
利用者の状況（予定・予算・目標や開発の進捗）を踏まえた回答のための部品です。**外部 AI（Gemini）へ送る項目は、既定ですべてオフ**です。設定の `[send]` を個別にオンにするまで、会話には何も付けません。

| コマンド（`uv run python -m personal.lifesec …`） | 内容 |
| --- | --- |
| `status` | 設定と、Gemini に送る項目のオン・オフ |
| `knowledge [--write]` | 承認済みの共通知識（`main` ブランチだけ）から要約を作る。許可リストのファイルだけを使い、秘密情報らしい行は除く。各部分に情報源（ファイル・コミット・更新日）を付ける |
| `scopes` | VM のアクセススコープが読み取り専用か確認（書き込みの権限があれば止まる） |
| `calendar` / `budget` | 予定・予算の集計値を表示（サーバーの中だけで表示） |
| `inspect` | 家計シートのシート名と先頭の数行を表示（読む範囲を決めるため）。Google スプレッドシートと Excel（.xlsx）のどちらにも対応。Excel は保存されている計算結果を読み、日付は通し番号のまま |
| `registry` | 記憶の一覧（情報源・更新日時・信頼度）と、重複・矛盾の候補 |
| `hide` / `unhide` / `correct` | 記憶の非表示・修正を **追記だけ** で記録（`~/.openjarvis/lifesec/overrides.jsonl`）。元のデータは変えない |
| `preview <質問>` | その質問で Gemini に何が送られるかを、送らずに表示 |
| `formulas [範囲]` | 家計ファイル（Excel）の数式だけを表示（集計期間などの仕組みを調べるため。値は表示しない） |
| `sync` | 共通知識を取得して要約を作り直し、成功・失敗を `~/.openjarvis/lifesec/sync_status.json` に記録（1 時間ごとのタイマーが使う） |
| `tokens` | GitHub トークン（共通知識の読み取り・リバーブ連携）の期限を確認。残り 14 日を切ると知らせる |
| `serve` | 記憶の管理画面（`127.0.0.1:8003/memory/`） |

### 安全のための作り
- **Google は読み取り専用：** VM に付けた専用のサービスアカウントのトークン（メタデータサーバー）を使います。鍵ファイルは置きません。スコープは `calendar.readonly`・`spreadsheets.readonly`・`drive.readonly`（Excel 形式のファイルを読むため）だけにし、書き込みの権限が付いていたら使わずに止まります。読むのは、利用者が「閲覧のみ」で共有したカレンダーとシートだけです。
- **必要な分だけ：** 予定は件名と日時だけを受け取ります（説明・参加者・場所は受け取りません）。家計シートは、設定で指定したセル（集計値）だけを読みます。
- **質問に応じて付ける：** 予定の質問には予定だけ、予算の質問には予算だけを付けます。日常会話には何も付けません。
- **設定（`~/.openjarvis/lifesec.toml`）はサーバーにだけ置く：** カレンダー ID・シート ID は個人情報なので、リポジトリには置きません。ひな形は `lifesec/lifesec.example.toml` です。

- **未入力は推測しない：** 空欄のセルは「未入力」として渡し、数値を補わないよう指示します。集計対象月（`budget.month_cell`）が今月と違えば、そのことも伝えます。
- **共通知識の鮮度：** 最新の取得に失敗している、または 26 時間以上更新がないときは、その旨を要約に添えます。

### 会話への組み込み
本体の差し込み口（`personal/hooks.py` の `rewrite_user_message`）から `context.augment(質問)` を呼びます。記憶の検索と抽出には、差し替える前の元の質問を使います。

### 記憶の管理画面（`/memory/`）
- メイン画面の「MEMORY 管理」から開きます。Tailscale の中だけで開ける場所に置き、外部には公開しません。
- 覚えた事実・USER.md・MEMORY.md・共通知識の一覧（情報源・更新日時）と、重複・矛盾の候補を表示します。
- 覚えた事実は「修正」「非表示」「元に戻す」ができます。操作は `overrides.jsonl` への **追記** だけで、元のデータは消しません。会話に使う記憶にも、非表示・修正が反映されます（本体の `routes.py` の 1 か所から `personal/hooks.py` を呼ぶ）。
- 共通知識の取得状況、トークンの期限、AI 音声のその日の利用回数も表示します。
- 設置：`bash personal/lifesec/setup-lifesec.sh`

## 朝のブリーフィング（「おはよう」）

スマホ用の画面や Telegram で「おはよう」「おはようございます、ジャービス」などと話しかけると、
普通の会話の代わりに、次の内容をまとめて返す（`personal/briefing/`）。

- 設定した地点ごとの今日の天気・気温・降水確率（気象庁の予報データ、キー不要）
- ニュースの見出し（既定は NHK の主要ニュース 3 件）
- 最後に短い締めの一言

### 設定（地点は自分のサーバーにだけ書く）
```bash
cp ~/OpenJarvis/personal/briefing/briefing.example.toml ~/.openjarvis/briefing.toml
nano ~/.openjarvis/briefing.toml   # 地点の名前とコードを書き換える
sudo systemctl restart jarvis
```
- 地点のコード（府県予報区・一次細分区域・気温の地点）は、ひな形のコメントにある気象庁のデータで確認する。
- 設定ファイルがない場合は、天気の代わりに「地点が設定されていません」と伝える。

### 仕組みと注意
- 話しかけたときにデータを取りに行くため、返事までふだんより数秒長くかかる（同じデータは 10 分間使い回す）。
- 取得に失敗した項目は「取得できませんでした」と伝え、ほかの項目はそのまま返す。
- 気象庁の予報 JSON は正式に仕様が公開されたものではないため、形式が変わったら `morning.py` の修正が必要。
- `personal/run.sh` がリポジトリのルートを `PYTHONPATH` に加えて、本体から `personal.briefing` を読み込む。本体側の変更は `server/routes.py`（画面）と `system/core.py`（Telegram）の数行だけ。
- テスト：`python3 -m pytest personal/briefing/test_morning.py`

## セットアップ手順（PC で動かす場合）

1. リポジトリを取得し、依存関係を入れる。
   ```bash
   git clone https://github.com/hibiki10/OpenJarvis.git
   cd OpenJarvis
   uv sync --extra server --extra inference-google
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
4. Telegram の許可チャットIDを設定する（**空欄のままだと誰からのメッセージにも応答する**ので必ず設定する）。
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
Google Cloud のサーバーで動かしていた場合は、サーバーの `~/.openjarvis` をPCにコピーし、移行後にサーバー側の Jarvis を止めてください（`sudo systemctl disable --now jarvis`）。同じボットを2か所で動かすと、メッセージの取り合いになります。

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
