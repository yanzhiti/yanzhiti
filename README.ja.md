<p align="center">
  <img src=".github/assets/logo.png" alt="YANZHITI" width="128" />
</p>

<h1 align="center">YANZHITI（衍智体）</h1>

<p align="center">
  <a href="https://github.com/yanzhiti/yanzhiti"><img src="https://img.shields.io/badge/GitHub-yanzhiti%2Fyanzhiti-black?logo=github" alt="GitHub"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT--NC-blue" alt="MIT-NC License"></a>
  <a href="CONTRIBUTING.md"><img src="https://img.shields.io/badge/PRs-welcome-brightgreen" alt="PRs Welcome"></a>
  <a href="SECURITY.md"><img src="https://img.shields.io/badge/Security-policy-grey" alt="Security"></a>
</p>


<p align="center">
  <b>自分のソースコードを書き換え、進化し続ける AI ネイティブ・デスクトップ・ワークステーション</b><br/>
  ローカルモデル · 統一推論ゲートウェイ · マルチモーダル Agent · 知識ベースと記憶 · RSI 自己進化エンジン
</p>

<p align="center">
  <a href="./README.md">中文</a> · <a href="./README.en.md">English</a> · <b>日本語</b> · <a href="./README.ru.md">Русский</a> · <a href="./README.vi.md">Tiếng Việt</a> · <a href="./README.es.md">Español</a> · <a href="./README.fr.md">Français</a> · <a href="./README.de.md">Deutsch</a>
</p>

<p align="center">
  <a href="https://github.com/yanzhiti">GitHub Org</a> ·
  <a href="https://github.com/yanzhiti/yanzhiti">Repository</a> ·
  <a href="LICENSE">MIT-NC License</a> ·
  <a href="./docs/OPEN_SOURCE_GROWTH.md">オープンソース成長計画</a>
</p>


> **自分のソースコードを書き換えられる AI — ただし毎回、機械ゲート・チェックポイント・ロールバックを通す。**
>
> 90秒自己進化デモをオフラインで再現：`python scripts/onboard.py`
>
> [5分クイックスタート](./docs/5_MINUTE_QUICKSTART.md) · [90秒 Demo](./docs/DEMO_90S.md) · [Good First Issues](./docs/GOOD_FIRST_ISSUES.md) · [自己進化チャレンジ](./docs/SELF_EVOLUTION_CHALLENGE.md)

---

## 「衍」の意味

**衍（えん）** は、水が流れ広がり続けるさまを表す漢字です。『易経』の「**大衍之数五十、其用四十有九**」（大衍の数は五十、その用いるは四十九）は、限られた規則から無限の変化を推演することを示しています。

**YANZHITI（衍智体）** の狙いは、単なる質問応答アシスタントではありません。

> **時間・計算資源・フィードバックを与えれば、AI は自分のソースコードを読み、改善を提案し、検証し、自らを書き換え、新しい機能を育て続けられる。**

次世代の AI ソフトウェアは、より綺麗なチャット画面ではなく、**自ら進化するソフトウェア生命体**だと私たちは考えています。YANZHITI はその構想を、実行可能・監査可能・ロールバック可能な実システムとして実装しました。

---

## ✨ 特徴・差別化

### 1. 本物のソースコード自己進化（RSI）
- 観察 → 反省 → 提案 → 検証 → 採用/ロールバック の閉ループ。
- プロンプトや記憶だけでなく、**ソースコード自体を安全に改変**し、新機能を生み出します。
- 実フィットネス、回帰テスト、held-out 検証、ペア検証、チェックポイント、自動ロールバック。
- 配線チェックにより「動かないデモコード」を防止。失敗ブランチも系統として追跡可能。
- 既定は保守的で、制御可能な自己進化を重視します。

### 2. ローカル優先のフル AI ワークベンチ
- モデルハブ、ダウンロード管理、llama.cpp / vLLM / SGLang / MLX の4推論エンジン。
- OpenAI 互換の統一ゲートウェイ。ローカルモデルと20社以上のクラウド事業者を共存。
- Agent（Chat / Agent / Plan / Goal）＋ 音声 / 画像 / 動画 / OCR / 翻訳 / 同時通訳 / CAD / メール / ワークフロー。
- ローカル RAG 知識ベース、共有長期記憶、Skills、MCP プラグイン市場、自動化。

### 3. デスクトップとバックエンドを一つの OSS に
- デスクトップ UI、推論サービス、Agent、ゲートウェイ、知識ベース、RSI エンジンを1つの MIT-NC プロジェクトに統合。
- 製品としてそのまま使え、各部品だけを切り出して再利用することも可能です。

---

## 🆚 他との違い

| 形態 | 一般的なもの | YANZHITI の違い |
|---|---|---|
| チャットクライアント | 外部 API を呼ぶだけの UI | ローカル推論 + ゲートウェイ + Agent + 内蔵アプリ |
| 単機能アシスタント | チャットや画像など1機能 | マルチモーダル制作・業務・知識・RSI を備えたワークベンチ |
| Agent フレームワーク | 開発者向けライブラリ | すぐ使えるデスクトップ製品 + 拡張可能なバックエンド |
| クラウド優先 | データを事業者に預ける | ローカル優先・オフライン対応・モデルと記憶を端末に保持 |
| 自動コーディングツール | 単発のコード生成 | 自己進化ループ + 機械検証 + 系統/ロールバック + 配線保証 |

**一言で：** オープンソースでローカル優先、自分のソースコードを検証可能かつ安全に書き換え、新機能を育てられる AI ネイティブ・デスクトップシステム。

---

## 🚀 主な機能

- **モデルと推論**：ModelScope / HuggingFace 検索、ダウンロード、4エンジン統一、OpenAI 互換ゲートウェイ、20+ クラウドプリセット。
- **Agent と内蔵アプリ**：Chat / Agent / Plan / Goal、音声通話、TTS/ASR、画像・動画生成、同時通訳、翻訳、OCR、CAD。
- **知識と記憶**：BM25 + ベクトル検索のローカル RAG、共有記憶、文書引用、Skills、MCP、ワークフロー、メール。
- **RSI 自己進化エンジン**（`backend/auto_evolve`）：フィードバック、失敗台帳、自己修復、feature foundry、検証ゲート、フィットネス判定、系統・ロールバック、メタ学習、アーキテクチャ探索、Rust `rsi_kernel`。

## 🧭 構成

```text
YANZHITI/
├─ backend/        # FastAPI バックエンド、auto_evolve、rsi_kernel
├─ desktop/        # Electrobun デスクトップアプリ
├─ contracts/      # API / 設定契約
├─ scripts/        # 検証 / CI ゲート
├─ tests/          # クロススタック・CI テスト
├─ docs/           # ドキュメント、スクリーンショット、成長計画
├─ reports/        # 監査・マイルストーン記録
└─ LICENSE         # MIT-NC
```

## ⚡ クイックスタート

```bash
cd desktop/apps/studio
bun install --frozen-lockfile
bun run dev
```

```powershell
cd backend
python ..\scripts\setup-merged-runtime.py
python run_backend.py app --host 127.0.0.1 --port 8655
```

ヘルスチェック：`GET /api/healthz`、`GET /api/rsi/status`（既定ポート 8655）。

テスト：`cd desktop/apps/studio; bun test --isolate --timeout 60000`。

## 🛡️ 自己進化の安全原則

1. **機械判定優先** — モデルの自己評価は参考情報。採用は実際の検証と回帰ゲートを通す。
2. **ロールバック可能** — チェックポイントと系統記録を持ち、失敗時は自動で戻す。
3. **実配線** — 新機能は本番呼び出し経路から参照されることを確認。
4. **境界付き** — 予算・クールダウン・権限・サーキットブレーカー。既定は保守的。
5. **ローカル優先** — 鍵・データ・モデルは端末に。本物の資格情報はコミットしない。

## 🌍 オープンソース・コミュニティ

- ライセンス：**MIT-NC**。
- 募集分野：モデル/エンジン対応、MCP/Skills、RSI ゲートとベンチマーク、デスクトップ UX、多言語ドキュメント。
- 成長計画：[`docs/OPEN_SOURCE_GROWTH.md`](./docs/OPEN_SOURCE_GROWTH.md)。

<p align="center">
  <b>衍 — 水が流れ、次々と新しくなる。</b><br/>
  <a href="https://github.com/yanzhiti">github.com/yanzhiti</a>
</p>
