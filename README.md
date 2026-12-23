# dotfiles

WSL / Mac 対応のdotfiles。[chezmoi](https://www.chezmoi.io/) で管理し、[mise](https://mise.jdx.dev/) でツールのバージョンを管理する。

## セットアップ

### 1. このリポジトリをclone

```bash
git clone <このリポジトリのURL> ~/dotfiles
```

### 2. bootstrap.shを実行

```bash
cd ~/dotfiles
bash bootstrap.sh
```

以下が `bootstrap.sh` 内で自動インストールされる：

| ツール | WSL | Mac |
|---|---|---|
| zsh | apt でインストール | 標準搭載（Homebrew がなければ先にインストール） |
| chezmoi | ✅ | ✅ |
| mise | ✅ | ✅ |
| oh-my-zsh | ✅ | ✅ |
| Powerlevel10k | ✅ | ✅ |
| zsh-syntax-highlighting | ✅ | ✅ |
| TPM (tmux plugin manager) | ✅ | ✅ |
| JetBrainsMono Nerd Font | ✅ | ✅ |
| Neovim (最新版) | GitHub Releases から取得 | Brewfile (`brew "neovim"`) |
| apm (Agent Package Manager) | GitHub Releases から `~/.local/bin/apm` に展開 | Brewfile (`brew "microsoft/apm/apm"`) |
| Docker | apt でインストール（`docker compose` プラグイン含む） | Brewfile (`cask "docker-desktop"`)。`docker compose`/`buildx` 等のプラグインを `~/.docker/cli-plugins` にリンク |
| Brewfile 経由パッケージ（cmux 等） | — | ✅ |
| Serena Agent（`uv tool install serena-agent`、uv 自体は mise 管理） | ✅ | ✅ |
| Claude Code 本体（`claude`、mise の aqua backend で管理） | ✅ | ✅ |
| Claude Code MCP（chrome-devtools, playwright, serena, context7） | ✅ | ✅ |
| Playwright Chromium | ✅ | ✅ |

その他の CLI ツール（ripgrep, fzf, bat, eza, jq, shellcheck, gh, ghq, lazygit, difit, git-wt, uv, awscli など）は mise が管理する。詳細は [`dot_config/mise/config.toml.tmpl`](dot_config/mise/config.toml.tmpl) を参照。

### 3. chezmoiで設定を反映

```bash
chezmoi init --source ~/dotfiles
chezmoi apply
```

### 4. デフォルトシェルをzshに変更

```bash
chsh -s $(which zsh)
```

### 5. プロンプトの設定

Powerlevel10k のプロンプトを設定する：

```bash
p10k configure
```

## 更新

dotfiles や各ツールを最新化するときは `mise run update` を使う。

```bash
mise run update
```

以下を順番に実行する：

1. `git pull` — dotfiles リポジトリを最新化
2. `chezmoi apply` — 設定ファイルをホームディレクトリに反映
3. `mise upgrade` — mise 管理ツールを一括アップグレード
4. `npx skills experimental_install` — `npx skills` 管理のスキルを再インストール
5. `~/.local/bin/apm install -g` — apm 管理のスキルを再インストール（WSL では Atom 製 `apm` との衝突を避けるためフルパス推奨。Mac は `apm install -g` で OK）
6. `uv tool upgrade serena-agent` — Serena MCP（LSP ベースの意味解析ツール）を最新化
7. `npx playwright install chromium` — Playwright MCP 用ブラウザを最新化

### dotfiles だけ反映したい場合

ツールのアップグレードは不要で、設定ファイルだけ反映したいときは：

```bash
git pull
chezmoi apply
```

## タスクランナー（mise tasks）

mise の task 機能でよく使う操作をまとめている。

| コマンド | 内容 |
|---|---|
| `mise run init` | 初回セットアップ（bootstrap.sh を実行） |
| `bash scripts/check` / `mise run check` | dotfiles の静的チェック（エージェント定義の frontmatter 検証を含む） |
| `bash scripts/update` / `mise run update` | dotfiles・ツール一括アップデート |

## 管理対象のファイル

| dotfilesのパス | 展開先 |
|---|---|
| `dot_zshrc.tmpl` | `~/.zshrc` |
| `dot_zprofile` | `~/.zprofile` |
| `dot_gitconfig.tmpl` | `~/.gitconfig` |
| `dot_oh-my-zsh/custom/` | `~/.oh-my-zsh/custom/` |
| `dot_agents/dot_skill-lock.json` | `~/.agents/.skill-lock.json`（`npx skills` 経由のスキル ロック） |
| `dot_apm/apm.yml` | `~/.apm/apm.yml`（apm のマニフェスト） |
| `dot_apm/apm.lock.yaml` | `~/.apm/apm.lock.yaml`（apm のロックファイル） |
| `dot_config/mise/config.toml.tmpl` | `~/.config/mise/config.toml` |
| `dot_config/nvim/` | `~/.config/nvim/` |
| `dot_config/tmux/` | `~/.config/tmux/`（tmux.conf／cheatsheet／concepts／nvim-cheatsheet。`plugins/` は除外） |
| `dot_config/cmux/cheatsheet.txt` | `~/.config/cmux/cheatsheet.txt` |
| `dot_config/git/ignore` | `~/.config/git/ignore` |
| `dot_config/homebrew/Brewfile` | `~/.config/homebrew/Brewfile`（Macのみ参照） |
| `dot_claude/settings.json` | `~/.claude/settings.json`（環境ごとに変える項目は `~/.claude/settings.local.json` に切り出してリポジトリ管理外にする） |
| `dot_claude/CLAUDE.md` | `~/.claude/CLAUDE.md` |
| `dot_claude/hooks/` | `~/.claude/hooks/` |
| `dot_claude/agents/` | `~/.claude/agents/` |
| `dot_claude/skills/` | `~/.claude/skills/` |
| `private_Library/private_Application Support/` | `~/Library/Application Support/`（Macのみ） |

## OS差分

`dot_zshrc.tmpl` はchezmoiのテンプレート機能でOS別に設定を切り替える。

**WSL のみ適用：**
- Google Cloud SDK
- `LIBGL_ALWAYS_SOFTWARE=1`
- opencode / go の PATH

**Mac のみ適用：**
- Homebrew の初期化（Apple Silicon / Intel 両対応）

## Claude Code フック

`dot_claude/hooks/` に Claude Code の PostToolUse / Stop フックを管理している。

| フック | 役割 |
|---|---|
| `difit-on-commit.sh` | `git commit` を含むコマンド実行後、セッション全差分を difit で表示 |
| `difit-on-stop.sh` | セッション終了時、変更があれば差分を difit で表示 |
| `difit-open.sh` | difit を cmux 内蔵ブラウザ（または WSL フォールバック）で開く共通スクリプト |
| `mark-file-changed.sh` | ツール使用時にセッションフラグとセッション開始 HEAD を記録 |
| `doc-sync-check.sh` | dotfiles リポジトリで `dot_*` / `bootstrap.sh` をコミットしたのに README/CLAUDE.md が未更新なら警告 |

## Claude Code エージェント

`dot_claude/agents/` に自作エージェント（code-reviewer, doc-reviewer, dev-cycle, programmer, test-debugger, tutor, quiz-master, mock-interviewer など）を管理している。

一覧・使い分け・追加手順は [`dot_claude/agents/README.md`](dot_claude/agents/README.md) を参照。

## Claude Code スキル

`dot_claude/skills/` に自作スキルを置く。`chezmoi apply` で `~/.claude/skills/` にデプロイされる。

| スキル | 役割 |
|---|---|
| `dev-cycle` | programmer ＋ code-reviewer のサイクルを最大3回回す開発フロー |
| `js-debug` | JS/TS/Next.js のランタイム不具合を Playwright 等で再現・観測して原因特定 |
| `a11y-ux-audit` | サイトのリンクを辿り、ページごとに a11y/ユーザビリティ/パフォーマンスを評価（Lighthouse＋Nielsen ヒューリスティック）してレポート生成 |
| `po-align` | PO から受け取った要件・仕様を WHY→HOW→FEASIBILITY の3軸でインタビューし、開発着手前の認識合わせドキュメントを生成 |
| `retro` | 過去 N 時間の Claude Code セッションを横断で振り返り、作業ログを `~/.claude/retro/log/` に記録 |
| `work-persona` | Claude Code の利用ログ（プロンプト履歴＋会話本文）を集計し、仕事の人物像を 8 軸で評価したレポートを Artifact に出す。集計は `scripts/collect.py`（標準ライブラリのみ、`python3 -m unittest` でテスト） |
| `code-overview` | Claude が書いたコードの変更差分を分析し、アーキテクチャ・注目実装ポイントをまとめたレビュー用 HTML をプロジェクトルートに出力 |
| `implementation-review` | ブランチ差分を解析し、変更の意図・影響範囲・主要コードの解説・処理フロー図をまとめたレビュアー向け HTML を生成 |
| `fix-loop` | self-review / check-tests / code-review などのチェック系スキルを収束まで回すループ。設計判断不要な指摘だけ直し、判断が要るものは最後に選択肢付きレポートで問う（PR 番号指定で worktree 実行） |

外部リポジトリからインストールするスキルは 2 系統で管理している：

- **`npx skills` 系**: `~/.agents/.skill-lock.json`（chezmoi 管理）→ `~/.agents/skills/<name>/` を `~/.claude/skills/<name>` にシンボリックリンク
- **apm 系**: `~/.apm/apm.yml` + `~/.apm/apm.lock.yaml`（chezmoi 管理）→ `~/.apm/apm_modules/` から `~/.claude/skills/<name>` に直接デプロイ。`mizchi/skills/*` などはこちらで入れる

それぞれの運用と自作スキル追加手順は [`dot_claude/CLAUDE.md`](dot_claude/CLAUDE.md) を参照。

## 手動セットアップ

### Chrome 拡張

以下は手動でインストールする：

| 拡張 | リンク |
|---|---|
| React Developer Tools | https://chromewebstore.google.com/detail/react-developer-tools/fmkadmapgofadopljbjfkapdkoienihi |

## ユーティリティスクリプト

`bin/` 配下のスクリプトは chezmoi のデプロイ対象外で、リポジトリのまま使う。`dot_zshrc.tmpl` の WSL ブロックで `$HOME/dotfiles/bin` を PATH に追加しているため、シェルから直接呼べる。

| スクリプト | 用途 |
|---|---|
| `bin/claude-notify` | Claude Code の作業完了などを WSL では PowerShell の MessageBox、Mac では通知センターで知らせる小物。`claude-notify "メッセージ"` で呼ぶ |
| `bin/chezmoi` | bootstrap.sh が初回に取得する chezmoi バイナリ置き場（`.gitignore` 対象） |

## ドキュメント

`docs/` 配下に技術調査メモなどを置いている。

| ファイル | 内容 |
|---|---|
| [`docs/apm-evaluation.md`](docs/apm-evaluation.md) | APM（Agent Package Manager）調査メモ |
