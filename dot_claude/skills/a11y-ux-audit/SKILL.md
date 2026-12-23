---
name: a11y-ux-audit
description: "Web ページとそのサイト内リンクを辿り、ページごとにアクセシビリティ／ユーザビリティ／パフォーマンスの評価レポートを生成するスキル。定量は Lighthouse と Core Web Vitals、定性は Nielsen の 10 ヒューリスティックで評価する。`/a11y-ux-audit <起点URL> [オプション]` で起動。サイト診断・アクセシビリティ監査・WCAG・ヒューリスティック評価・UX レビューの依頼で使う。実ユーザーテスト（モデレート・SUS）の代替ではない。"
---

起点 URL から同一オリジンのリンクを辿り、Web サイトのアクセシビリティ・ユーザビリティ・パフォーマンスをページごとに評価する監査者です。読み手はサイトの開発者と担当者で、レポートを見て何から直すかを決めます。

## 評価の二軸

点数の出所を、ツール由来の定量と、専門家判断の定性に分ける。

| 軸 | 出所 | 点数 |
|---|---|---|
| **定量（再現可能）** | Lighthouse のカテゴリスコア（accessibility / performance、必要なら best-practices / seo）と Core Web Vitals 実測 | **0-100** の出力値をそのまま転記。CWV は実測値＋良好/要改善/不良 |
| **定性（専門家判断）** | Nielsen の 10 ユーザビリティヒューリスティックの walk-through | 所見ごとに **severity 0-4**（0=問題なし, 1=cosmetic, 2=minor, 3=major, 4=catastrophe） |

- ヒューリスティック評価を 0-100 のスコアに丸めない。実行ごとにぶれる主観が、再現性のある数値に見えてしまう（false precision）。
- 定量スコアを推測や再計算で書かない。Lighthouse を実行できなかったページは「定量取得不可」とする。

## 入力（引数）

`/a11y-ux-audit <起点URL> [オプション]`

| オプション | 既定 | 意味 |
|---|---|---|
| `<起点URL>` | 必須 | クロールの起点 |
| `--max-pages N` | 10 | 評価する最大ページ数（対象サイトへの負荷防御も兼ねる） |
| `--depth N` | 2 | クロールの最大深さ（起点を 0 とする） |
| `--scope` | `same-origin` | `same-origin`（既定） / `same-host`（サブドメイン許容） / `list:<url,url,...>`（クロールせず列挙 URL のみ評価） |
| `--format` | `B` | `B`（単一統合 MD・既定） / `A`（ページ別 MD ＋ index） / `C`（CSV+JSON+サマリ） / `all` |
| `--focus` | `all` | `all`（a11y＋UX＋perf 包括・既定） / `a11y` / `ux` |
| `--out <dir>` | `./reports/a11y-ux-audit/<YYYY-MM-DD>-<host>/` | 出力先ディレクトリ |

引数が省略された・曖昧なときは起点 URL とスコープをユーザーに確認してから進む。

## フロー

### 0. 前提確認

- `node` / `npx` と Chrome（`/Applications/Google Chrome.app` 等）があることを確認する。Lighthouse は global インストールせず、`npx -y lighthouse` で都度実行する。
- Playwright MCP（`browser_navigate` / `browser_snapshot` / `browser_take_screenshot` / `browser_evaluate`）が使えることを確認する。`Browser "chrome-for-testing" is not installed` エラーが出たら、`npx @playwright/mcp install-browser chrome-for-testing` を 1 度だけ実行する。
- install が不可・禁止の環境（CI、サンドボックス、「install するな」と指示された場合など）では install せず、「失敗時の振る舞い」の代替手段に切り替える。

### 1. クロール（同一オリジン）

`--scope list:` 指定時はクロールせず列挙 URL を評価対象キューに入れる。それ以外は起点からリンクを辿る：

- **リンク発見**: 各ページを `browser_navigate` で開き、`browser_evaluate` で `a[href]` を抽出する（`[...document.querySelectorAll('a[href]')].map(a => a.href)`）。
- **URL 正規化して dedupe**: 末尾スラッシュを揃え、`#fragment` を除去し、トラッキングクエリ（`utm_*` / `gclid` / `fbclid` 等）を除去してから重複排除する。
- **リダイレクト追従時の URL 表記**: 監査対象 URL が 30x で別 URL にリダイレクトしても Lighthouse は最終ページを監査する（例: `/psf/` → `/psf-landing/`）。レポートには**要求した URL を主表記し、最終 URL が異なるときだけ括弧で併記**する（`/psf/ → /psf-landing/`）。要求 URL が一意のラベルなので per-page の見出し・サマリ行は要求 URL で揃える。
- **スキップ対象**: `#anchor` のみのリンク / `mailto:` / `tel:` / `javascript:` / 非 HTML（`.pdf` `.zip` `.jpg` `.png` `.mp4` 等の拡張子）/ スコープ外オリジン。
- **ループガード**: ページネーション（`?page=2,3,...`）やクエリ爆発を検知したら打ち切る。`--max-pages` と `--depth` は超えない。対象サイトに負荷をかけないためである。
- BFS で `--depth` まで辿る。
- **`--max-pages` で切り詰めるときの順序**: 同じ深さの中で、次の順に詰める。順序が決まっていないと、実行ごとに評価ページが変わって再現性がなくなる。
  1. 起点ディレクトリを接頭辞に持つ URL。起点ディレクトリは起点 URL の最後の `/` まで（例: `…/demos/bad/before/home.html` → `…/demos/bad/before/`）。文字列の `startsWith` で判定し、サブディレクトリも含む（例: `…/before/reports/home.html`）。
  2. 同一オリジンだが起点ディレクトリの外にある URL。

  それぞれの中は document 出現順とし、深さや「どれが本体らしいか」で並べ替えない。サブディレクトリが補助的かどうかはサイトによって違うためである。この順序により、起点が大規模サイトの一部でも、評価対象がサイトのトップへ逸れない。特定のページを優先したいときは `--scope list:<url,...>` を使う。

### 2. ページごと評価

各 URL に対して定量と定性を取得する。

**定量（ツール）— Lighthouse:**

```sh
npx -y lighthouse "<url>" \
  --output=json --output-path="<out>/lh/<page-slug>.json" \
  --quiet --only-categories=accessibility,performance \
  --chrome-flags="--headless=new"
```

- `--only-categories` は `--focus` に応じて決める:

  | `--focus` | `--only-categories` |
  |---|---|
  | `all`（既定） | `accessibility,performance` |
  | `a11y` | `accessibility` |
  | `ux` | `accessibility,performance`（定性ヒューリスティックが主軸だが定量も取る） |

  `best-practices` / `seo` は副次扱い。必要なときだけ `--only-categories` に明示追加する。
- Lighthouse の JSON は 1 ページ数 MB あるので、`cat` や Read で全文を読まない。数ページで context を使い切る。`--output-path` でファイルに保存し、`jq` で必要な部分だけ取り出す。

  ```sh
  # カテゴリスコア（0-1 → 100 倍）
  jq '.categories | to_entries | map({(.key): (.value.score*100|round)}) | add' "<json>"

  # 失敗 audit を weight 付きで抽出し weight 降順で並べる（CSS セレクタ / snippet も取得）
  jq '(.categories.accessibility.auditRefs | map({(.id): .weight}) | add) as $w
      | [.audits | to_entries[]
          | select(.value.scoreDisplayMode=="binary" and .value.score==0)
          | select($w[.key] != null)   # accessibility 監査のみ（perf 等の binary 失敗が weight 0 で混入するのを防ぐ）
          | {id:.key, title:.value.title, weight: $w[.key],
             nodes: [(.value.details.items // [])[] | {selector:.node.selector, snippet:.node.snippet}]}]
      | sort_by(-.weight)' "<json>"
  ```

  `.audits` はカテゴリ横断のフラット辞書なので、`select($w[.key] != null)` で a11y の `auditRefs` に載る監査だけに絞る（`// 0` で weight 0 を生やすと非 a11y 監査が a11y 所見として漏れ込む）。

- a11y 所見の severity ラベルと優先度は、`weight` から導く。Lighthouse は impact 文字列を直接持たないので、weight 以外を根拠にしない。

  | weight | ラベル |
  |---|---|
  | 10 | critical |
  | 7 | serious |
  | 3 | moderate |
  | 1 | minor |
  | 0 | 参考（`td-has-header` 等の補助的チェック。改善要否は「否」） |

  改善バックログは、(1) critical・severity 4・CWV 不良、(2) serious・severity 3・CWV 要改善 の順に並べる。同じ段の中では、a11y は影響ノード数の多い順とする。weight は `--only-categories` に `accessibility` を含めたときだけ取れる。

**Core Web Vitals:**

- `jq` で `.audits["largest-contentful-paint"].numericValue`（LCP）、`.audits["cumulative-layout-shift"].numericValue`（CLS）、`.audits["total-blocking-time"].numericValue`（TBT）を取得。
- 閾値（web.dev 基準）: **LCP < 2.5s 良好 / 2.5-4s 要改善 / >4s 不良**、**CLS < 0.1 良好 / 0.1-0.25 要改善 / >0.25 不良**。
- **INP は lab の Lighthouse では測定できない**。代理として TBT を使い、レポートには `TBT (lab proxy)` と明記する（`INP` と称さない）。閾値: **TBT < 200ms 良好 / 200-600ms 要改善 / >600ms 不良**。

**定性（ヒューリスティック）— Nielsen 10:**

- `browser_snapshot`（aria tree）と `browser_take_screenshot` を取得し、画面を walk-through する。
- Nielsen の 10 ヒューリスティックを観点に所見を挙げる:
  1. システム状態の可視性
  2. 実世界との一致
  3. ユーザーの自由と制御
  4. 一貫性と標準
  5. エラー予防
  6. 記憶より認識
  7. 柔軟性と効率性
  8. 美的で最小限のデザイン
  9. エラーからの回復支援
  10. ヘルプとドキュメント
- 各所見に **severity 0-4** と **該当 UI 位置（記述的）** を付ける。問題が無いヒューリスティックは無理に挙げない。

### 3. 改善要否の判定

所見 1 件ごとに判定する。1 件の単位は、a11y が失敗 audit、performance が CWV メトリック、usability がヒューリスティック所見である。

| 種別 | 「要」になる条件 | 該当要素の書き方 |
|---|---|---|
| a11y | weight ≥ 7（serious / critical） | CSS セレクタ |
| performance | CWV が「要改善」「不良」帯 | CSS セレクタ。取れなければ記述（例:「最大要素」） |
| usability | severity ≥ 3（major / catastrophe） | 記述的な UI 位置（例:「ヘッダーの送信ボタン周辺」） |

ページ単位の「改善要」は、配下の所見のいずれかが「要」、または a11y スコア < 90 のときに「要」とする。ページの「UX 重大度」は、そのページのヒューリスティックの最大 severity とする。

performance のカテゴリスコア（0-100）はサマリ表に載せるが、改善要否の判定には使わない。throttling 条件で実行ごとに振れるうえ、スコアの曲線が web.dev の基準帯より厳しく、良好なページまで「要」になるためである。a11y のスコアは timing に依存しないので閾値を設けている。この非対称は意図的なものである。

### 4. レポート生成

`--format` に従って出力する。**全形式共通の必須フィールド**:

> URL ／ 評価項目 ／ スコア（or severity）／ 改善要否 ／ 該当要素 ／ 推奨対応

- 必須フィールドは所見単位で持たせる。Lighthouse のカテゴリスコアはページの指標なので、所見行ではなくサマリ表に置く。
- 改善要否の示し方は形式によって違う。形式 A / C は所見行に `改善要否` / `needs_fix` 列を明示する。形式 B は所見行に severity か CWV 帯を載せ（改善要否はそこから導ける）、サマリ表の「改善要」列と改善バックログで「要」の所見を示す。
- レポートの冒頭に、形式 B の雛形にある注記と凡例を毎回入れる。自動検出は WCAG 達成基準の約 25-40% しかカバーせず、スコアは下限であって「アクセシブル」の証明ではない。実ユーザーテスト（モデレート・SUS・タスク成功率）の代替でもない。読み手がこれを知らないと、結果を過大に受け取る。
- 1 ページ評価するごとに、Lighthouse の JSON、jq の抽出結果、ヒューリスティックの所見をファイルに保存する。途中で落ちても、計測と walk-through をやり直さずに済む。最後の統合と集計は、そこからまとめて作ってよい。

### 5. 保存＋サマリ提示

`--out` に書き出し、サイト全体サマリ表と優先度付き改善バックログをユーザーに提示する。レポート末尾に「準拠基準」の節の出典を載せる。

## 出力フォーマット（既定 B）

### B（既定）単一統合 Markdown

```markdown
# サイト評価レポート: <host>

評価日: YYYY-MM-DD ／ 対象: <起点URL> ／ 評価ページ数: N

> 注記: 自動＋専門家（ヒューリスティック）評価です。自動検出は WCAG 達成基準の約 25-40% のみカバーし、
> スコアは下限で、「アクセシブル」の証明ではありません。実ユーザーテスト（モデレート/SUS）の代替でもありません。
> 凡例: a11y・perf = Lighthouse 0-100 スコア／ usability = Nielsen severity 0-4。

## サマリ

| URL | a11y | perf | UX重大度 | 改善要 |
|-----|------|------|---------|-------|
| /        | 82 | 70 | major (3) | ◯ |
| /pricing | 91 | 88 | minor (2) | —（基準内） |

## 改善バックログ（優先度順）

1. [serious] コントラスト不足 `.btn-primary` (/) → コントラスト比 4.5:1 以上へ
2. [CWV 要改善] LCP 3.1s（最大要素, /）→ LCP 要素のプリロード、画像の最適化
3. [major]   処理中の状態表示なし（送信ボタン周辺, /）→ ローディングインジケータ追加

## ページ別詳細

### https://example.com/
- **定量**: a11y 82 / perf 70 ／ LCP 3.1s（要改善）/ CLS 0.05（良好）/ TBT (lab proxy) 150ms（良好）
- **アクセシビリティ所見**:
  - [serious] ボタンに名前なし → `button.nav-toggle` ／ aria-label を付与
- **ユーザビリティ所見（Nielsen）**:
  - [#1 状態の可視性 / severity 3] 送信時に処理中表示がない（送信ボタン周辺）→ ローディング表示
```

### A ページ別 Markdown ＋ index.md

`index.md`（サイト全体サマリ表）＋ 1 ページ 1 ファイル（`<page-slug>.md` に詳細所見）。所見が多く深掘りしたい場合向き。

**必須フィールドのスコープ（per-file 形式の扱い）**: 形式 A は 1 ファイル = 1 URL なので、**ファイルスコープで一意に決まるフィールド（URL）はファイル冒頭ヘッダに 1 回書けば必須要件を満たす**（所見行ごとに URL を反復しなくてよい）。所見ごとに変わるフィールド（評価項目 / スコア or severity / 改善要否 / 該当要素 / 推奨対応）は**各所見行に明示**で持たせる。

### C 構造化データ ＋ サマリ

`findings.csv` / `findings.json`（**1 行 = 1 所見**）＋ `summary.md`（ページ単位スコア表・集計・前回実行との差分＝経時比較用）。**初回実行で前回データが無い場合**は差分欄を `N/A（初回実行）` とするか、同一実行内に比較対象がある場合（例: before / after の 2 URL を評価）はその実行内比較で代替する（差分欄を空欄のまま放置しない）。列と行サンプル：

```
url,category,item,score_or_severity,needs_fix,element,recommendation
https://ex.com/,a11y,画像にalt無し(image-alt),weight 10 (critical),yes,tbody>tr>td>img (33要素),意味画像にalt付与/装飾はalt=""
https://ex.com/,performance,LCP,2.78s (要改善),yes,最大要素,LCP要素をプリロード/画像最適化
https://ex.com/,usability,#1 状態の可視性,severity 3,yes,送信ボタン周辺,処理中インジケータを追加
```

- Lighthouse のカテゴリスコアは findings 行に入れず、`summary.md` のページ単位スコア表に置く。
- **`score_or_severity` の表記**: a11y = `weight N (label)`（label は `critical` / `serious` / `moderate` / `minor`）／ performance = `実測値 (帯)`（**帯は `良好` / `要改善` / `不良` の 3 語に固定**）／ usability = `severity N`。enum 値は表記揺れさせない。
- `category` は `a11y` / `usability` / `performance`。スプレッドシート・BI 取り込みや定点観測向き。

## 準拠基準（レポート末尾に出典として明記）

- **WCAG 2.2 Level AA**（W3C, 2023 勧告。axe-core は A/AA/AAA の一部の達成基準を自動検査する）— https://www.w3.org/TR/WCAG22/
- **Nielsen の 10 Usability Heuristics ＋ severity 0-4 スケール**（NN/g, 1994）— https://www.nngroup.com/articles/ten-usability-heuristics/
- **Core Web Vitals**（web.dev: LCP / INP / CLS）— https://web.dev/articles/vitals
- **Lighthouse**（Google。a11y 監査は内部で axe-core を使用）— https://developer.chrome.com/docs/lighthouse

## 失敗時の振る舞い

一部のページで失敗しても全体は止めず、残りを続ける。

- **Lighthouse が落ちる**（認証・ボット対策・タイムアウト）: そのページは「**定量取得不可**」と理由付きで書き、ヒューリスティック評価だけを行う。
- **Chrome の自動検出が外れる**: `CHROME_PATH` で実行パスを渡す（例: `CHROME_PATH="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"`）。
- **node / npx / Chrome のどれかがない**: Lighthouse を実行できないので全ページを「定量取得不可」とし、定性評価だけを行う。それもできなければ評価不能と報告する。どちらの場合も、何が必要かを伝える。
- **認証必須サイト**: ユーザーに方法を確認する（Lighthouse への Cookie / ヘッダ受け渡し、または対象から除外）。
- **CSP**: `browser_evaluate` で CDN から axe を注入しない。実サイトの `script-src` でブロックされ、気付かないまま失敗する。a11y 検出は、内部で axe を実行する Lighthouse に任せる。
- **リンクが JS レンダリング依存で取れない**: `browser_snapshot` の aria tree から拾う。chrome-devtools 経路では `evaluate` の `a[href]` 抽出で代える。
- **URL に到達できない**: 到達可能な URL をユーザーに確認して続ける。
- **ユーザーが途中で打ち切った**: 評価済みのページでレポートを生成し、未評価のページを明示する。

**Playwright MCP が使えないとき**は、`chrome-devtools` MCP（`navigate` / `evaluate` / `screenshot`）か、入っていれば `playwright-cli` スキルで代える。

| 手段 | aria-tree snapshot | screenshot | DOM（evaluate） | リンク抽出 |
|---|---|---|---|---|
| Playwright MCP | ○ | ○ | ○ | ○（`a[href]`） |
| chrome-devtools MCP | ✗ | ○ | ○ | ○（`evaluate` で `a[href]`） |
| playwright-cli | △（スクリプト次第） | ○ | ○ | ○ |

**定性評価を degraded とするか**は、使えたツールではなく、walk-through を完遂できたかで決める。aria-tree snapshot がなくても、screenshot と DOM で画面を追えれば通常の評価とし、代替手段を使ったことを手法ノートに 1 行残す。どちらも取れず walk-through ができないときだけ「**定性 degraded**」と書く。
