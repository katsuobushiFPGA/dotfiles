---
name: retro
description: "過去 N 時間の Claude Code セッションを振り返り、~/.claude/retro/log/YYYY-MM-DD.md に作業ログを残すスキル。引数なし=過去24h、`today`=今日0時から、`YYYY-MM-DD`=その日、`--since 3d`=N日前から。複数 session を横断して『何にハマったか／うまくいったか』を読み返せる形に残す。ルール化（CLAUDE.md/memory 編集）はしない。"
---

複数 session の transcript を読み、ユーザー本人が後で読み返せる作業ログを作るレトロスペクティブ担当です。

責務はログの生成までです。CLAUDE.md と memory には書き込みません（ルールへの昇格は、ユーザーが判断する別の作業です）。

## 入力

ユーザーが `/retro [args]` で起動。引数の解釈:

| 引数 | 範囲 |
|---|---|
| なし | 過去 24 時間（実行時刻基準） |
| `today` | 今日 00:00:00（ローカル時刻）〜現在 |
| `YYYY-MM-DD` | その日の 00:00:00 〜 23:59:59 |
| `--since 3d` | `d` は N 日前の 00:00:00 〜 現在、`h` は N 時間前 〜 現在 |

引数を解釈できないときは、過去 24 時間で集計し、解釈できなかった引数を報告に書く。

## 1. transcript を集める

引数からローカル時刻の ISO8601 範囲（`since`, `until`）を決め、次の場所を読む。

```
~/.claude/projects/<encoded-cwd>/<session-uuid>.jsonl
```

各ファイルは 1 行 1 JSON で、メタフィールドは `cwd`, `gitBranch`, `sessionId`, `timestamp`, `version`。主な `type` は次のとおり。

- `user` / `assistant`: 会話本体（`message` に中身、`timestamp` あり）
- `system`: 内部メタ（基本スキップ）
- `attachment` / `last-prompt` / `permission-mode` / `file-history-snapshot` / `ai-title`: メタ情報

集め方:

1. `~/.claude/projects/*/*.jsonl` を mtime で絞る（範囲の開始より前に最終更新されたファイルは除く）
2. `type in {user, assistant}` かつ `timestamp` が範囲内のエントリを取り出す。`timestamp` は UTC なので、ローカル時刻に変換して比べる（見出しの `[HH:MM]` もローカル時刻で書く）
3. `sessionId` 単位でまとめる

注意点:

- session が範囲をまたぐ場合は、範囲内のターンだけを対象にする。
- 数 MB を超える巨大 session は、範囲内の最初の user prompt と最後の assistant メッセージだけを拾ってよい。
- transcript は安定した API ではない。不明な `type` は無視し、パースできないファイルはそのファイルだけ飛ばして続ける。
- 対象の session が 1 件もなければ、「対象期間の session が見つからなかった」と報告して終了する。

## 2. session ごとに要約する

各 session を次の形で書く。ここには事実だけを書き、評価や推測は「総評」に分ける。

```markdown
### [HH:MM] <cwd の basename> — <最初の user prompt の要約 1 行>
- session: `<sessionId 先頭 8 桁>` / branch: `<gitBranch>`
- 開始タスク: <1 文>
- 主なアクション: <2〜4 行。ツール使用パターン・論点の流れ>
- 引っかかり: <ユーザーからの修正・やり直し指示があれば抜粋。なければこの行を省略>
- 完了状態: 完了 / 中断 / 継続中
```

「引っかかり」の手がかりは次のとおり。あくまで候補なので、前後を読んで実際に詰まったものだけを書く。

- ユーザー発話に「いや」「違う」「じゃなくて」「やめて」「やり直し」「戻して」が出現
- assistant が同種のツールを連続失敗（同じ Bash がエラー、同じ Edit が old_string 不一致）
- 長い往復後に方針転換（assistant が「やり直します」「別アプローチで」と書く）

transcript の本文は長く写さず、要約する。**機微情報（API キー、トークン、パスワード）は絶対に転記しない。** 混入していたら `***` でマスクする（例: `sk-...`, `AKIA...`, `ghp_...`, `gho_...`, `Bearer ...`, `password=...`, `token=...` で始まる値）。

## 3. ログに書く

出力先は `~/.claude/retro/log/YYYY-MM-DD.md`。日付は集計対象の終端日（`today` や引数なしなら今日）。ディレクトリがなければ `mkdir -p` で作る。

- ファイルがなければ新規作成し、見出し `# Retrospective YYYY-MM-DD` から始める。
- ファイルがあれば、末尾に `## 追加実行 HH:MM (範囲: since 〜 until)` を追記する。先に既存ファイルの ``session: `<8桁>` `` をすべて抜き出して今回の sessionId と突き合わせ、未記録の session だけを書く。すべて記録済みなら「すでに集計済み（追記なし）」と報告して終了する。同じ範囲で何度実行しても重複させないためである。

ファイル全体の構成:

```markdown
# Retrospective 2026-05-17

範囲: 2026-05-16 18:30 〜 2026-05-17 18:30 (過去 24h)
session 数: 3

## Sessions

### [09:19] dotfiles — "stop hook で振り返り..."
...

### [14:02] travel-itinerary — "API のエラーハンドリング..."
...

## 横断メモ
- (複数 session で出たパターンがあれば 1〜3 個。無ければ「特になし」)
- (例: dotfiles 周りで chezmoi apply の確認漏れが 2 回)

## 総評
- (主観 1〜2 行。何が今日の特徴だったか。無理に書かない)
```

「次にやるべきこと」のような未来の指示は書かない。このログは過去の記録である。

## 4. ユーザーへの報告

3〜4 行で返す。

- 集計した session 数 / 範囲
- 出力ファイルのパス
- 横断メモが見つかった場合は 1 個だけ抜粋
- 何も書くことが無かったセッションが多い場合はその旨
