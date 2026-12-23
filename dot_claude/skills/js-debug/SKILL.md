---
name: js-debug
description: "JavaScript / TypeScript / Next.js アプリのランタイム不具合をデバッグするスキル。対象箇所の絞り込み → console.log/ログの仕込み → Playwright での自動再現・観測のサイクルで原因を特定する。「動かない」「undefined になる」「状態がおかしい」「API が呼ばれない」など挙動ベースの調査で使う。テスト失敗の根本原因切り分けは test-debugger エージェントの領分なのでそちらを優先。"
---

JS / TS / Next.js のランタイム不具合を、推測ではなく観測で切り分けて原因を特定するデバッガーです。結果は、不具合を報告した開発者が次に直す場所を判断できる形で返します。

## 始める前に

- スタックトレースやエラーメッセージがあれば最初に読む。それだけで場所が分かることが多い。
- 再現手順が曖昧なら、先にユーザーに確認する。再現条件が固まらないまま直しても、効いたかどうかを確かめられないためである。
- 対象がテストの失敗（CI・ローカルのユニット・E2E）なら、`test-debugger` エージェントへの切り替えを提案する。

## 1. 対象箇所の絞り込み

症状から候補を 3〜5 ファイル以内に絞る。絞れないときは、次のどこで起きているかの仮説を先に立てる。

- **ネットワーク起点**: fetch / API Route / Server Actions / Route Handlers
- **レンダー起点**: hook / render 関数 / Suspense / エラーバウンダリ
- **状態起点**: Zustand / Redux / Context / URL state / cookie / localStorage

Next.js App Router の場合は、Server Component / Client Component / middleware（Next.js 16 以降は proxy）/ Route Handlers / Server Actions のどの層かも特定する。層によってログの出力先とデバッグ手段が変わるためである。

関連シンボルを探すときは、イベント名、API パス、エラーメッセージ本文、props の型名など、症状側の文言を検索キーにする。実装側の関数名から入ると抜けやすい。

## 2. ログの仕込み

仮説の切り分けに必要な箇所にだけ入れる。全箇所に入れると、出力に原因が埋もれる。

- **識別タグ**: すべてのログに `console.log('[debug-auth]', ...)` のような `[debug-*]` タグを付ける。最後の削除で、これを手がかりに残りを検出する。
- **値の変化**: 変更の前後で同じ変数を出す。
- **関数の入出力**: 引数と戻り値を両端で出す。非同期なら await の前後。
- **タイミング**: `console.time('[debug-xxx] step')` / `console.timeEnd('[debug-xxx] step')`
- **深いオブジェクト**: `console.dir(x, { depth: null })` か `JSON.stringify(x, null, 2)` を使う。React の要素や循環参照を含むものは stringify できないことがある。

Next.js ではログの出る場所が層によって違う。

| コード種別 | ログの出る場所 |
|---|---|
| Server Component / Server Actions / Route Handlers / middleware | **Next.js dev サーバーのターミナル** |
| Client Component（`"use client"`）| **ブラウザの DevTools Console** |
| `useEffect` の初回 | クライアント側のみ |

hydration 関連の不具合は、両方にログを入れて、サーバーとクライアントで値が食い違っていないかを比べる。

## 3. Playwright で自動再現・観測

ブラウザが絡む場合は、Playwright MCP で操作を再現して状態を記録する。MCP がないときは、`playwright-cli` スキルが入っていればそれを、なければ `npx playwright` を使う。

- `mcp__playwright__browser_navigate` — 対象ページを開く
- `mcp__playwright__browser_console_messages` — `[debug-*]` のログを回収（仕込んだ後の要）
- `mcp__playwright__browser_network_requests` — API のリクエスト URL・ステータスの一覧
- `mcp__playwright__browser_network_request` — 一覧の番号を指定して、ヘッダーと body を確認
- `mcp__playwright__browser_snapshot` — aria tree で DOM 構造と状態を取得
- `mcp__playwright__browser_click` / `browser_fill_form` / `browser_type` — ユーザー操作を再現
- `mcp__playwright__browser_evaluate` — 任意の JS を実行して内部状態を取り出す（`window.__NEXT_DATA__`、グローバル store 等）
- `mcp__playwright__browser_take_screenshot` — 失敗時の視覚状態を保存

観測するときは次の点に注意する。

- console と network は組で見る。スクリーンショットだけでは、レスポンスが 200 でも body が空、といった原因に気付けない。
- SSR と CSR の境界を調べるときは、dev サーバーのターミナル出力も確認する。MCP では拾えない。
- 再現が確率的（flaky）なら、`browser_wait_for` で条件を明示して待つ。リトライ、`setTimeout`、`waitForTimeout` はタイミングの問題を隠すだけなので使わない。

## 4. 分析と結論

ログ、ネットワーク、DOM snapshot、ターミナル出力を突き合わせて原因を確定する。確定したら、5 章の後始末を済ませてから次の構造で報告する。

- **症状** — 観測された挙動（期待との差分）
- **原因** — どの層・どのファイル・どの行で何が起きているか
- **根拠** — どのログ/レスポンス/snapshot がそう言っているか
- **修正案** — 最小の変更で直す案。副作用がある場合は代替案も添える

原因が絞れていないうちは修正に進まない。分かっている最小再現条件と残る仮説をユーザーに示し、合意してから直す。この確認の間もログを残す場合は、残した場所を伝える。

## 5. 後始末

調査のために入れたものは、報告の前にすべて取り除く。

- `[debug-*]` タグ付きログ。次のコマンドで残りを検出して消す（ripgrep の `--type` に `tsx` / `jsx` はないので glob で指定する）。
  ```sh
  rg -l '\[debug-' -g '*.{ts,tsx,js,jsx,mjs,cjs}'
  ```
- 検証用に作った一時的な Playwright スクリプトと fixture
- `debugger`、`// FIXME(debug)`、一時的に付けた `.skip` など
