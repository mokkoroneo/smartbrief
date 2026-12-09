# SmartBrief System Architecture (Public Overview)

**Version:** 2.2
**Last Updated:** 2026-12
**Status:** Production (Continuous Improvement)

> **Note**
> 本ドキュメントは、**SmartBrief（AI要約・翻訳読書プラットフォーム）** の技術アーキテクチャ概要です。
> 本番運用における**セキュリティ設計（Zero Trust / TLS・HSTS / CSP）**、**決済基盤（Stripe連携実装済み・有料プラン提供準備中）**、および **コンテンツ生産・AI検索パイプライン** の設計について記述します。

---

## 1. システム概要 (System Overview)

SmartBrief は、青空文庫および海外のパブリックドメイン古典を、AI要約・翻訳・意味検索で読める形に再編集した **個人開発の読書プラットフォーム** です。
非同期I/Oバックエンド、Go製のAI検索マイクロサービス、検証ゲートを備えたコンテンツ生産パイプライン、および決済・認証基盤を組み合わせて構築しています（※サブスクリプション決済基盤は実装済みですが、正式な有料プラン提供は現在準備中です）。

### 主な技術特性
- **High Performance:** Spring WebFlux (Non-blocking I/O) と Go 並列推論による応答性の確保
- **Curated Catalog UX:** 青空文庫の別版・連載の束ね表示や海外古典の専用書架により、一覧の重複を抑えて本文リーダーまで一貫して辿れる書架設計
- **Secure by Design:** Cloudflare Zero Trust によるオリジン遮蔽と、HttpOnly Cookie・CSP による多層防御
- **Separated Content Pipeline:** n8n オーケストレーション、Rust製前処理サービス（`text-prep`）、検証ゲートを分離したコンテンツ生産と非同期メール連携
- **Idempotent Payment Foundation:** Stripe Webhook の冪等性を担保したサブスクリプション基盤（提供準備中）

---

## 2. アーキテクチャ (High-Level Architecture)

システム全体は Docker Compose によってコンテナ化され、責任範囲ごとに明確に分離されたマイクロサービスアーキテクチャを採用しています。

### 2.1 システム構成図

```mermaid
graph TD
    %% アクセス層
    User((User)) -->|HTTPS / TLS 1.3| CF[Cloudflare Edge]
    CF -->|Zero Trust Tunnel| FE[React Frontend]
    FE -->|REST API / HttpOnly Cookie| BE[Spring Boot API]

    %% アプリケーションコア
    subgraph "Application Core (Docker)"
        BE -->|Async R2DBC| MySQL[("MySQL 8.0")]
        BE -->|Subscription Logic| Stripe[Stripe API]

        BE -->|Vector Search| SearchAPI[Go Search API]
        SearchAPI -->|Embedding| Ollama[Ollama / mxbai-embed-large]
        SearchAPI -->|Vector Store| Qdrant[(Qdrant Vector DB)]
        SearchAPI -->|Reasoning| Groq[Groq / Llama 3.1]

        BE -->|Async Mail Request| n8n_mail["n8n (Email Service)"]
        n8n_mail -->|OAuth2| Gmail[Gmail API]
    end

    %% コンテンツ生産パイプライン
    subgraph "Content Production Pipeline"
        n8n_batch[n8n Orchestrator] -->|1. Fetch & Deduplicate| Sources[青空文庫 / Project Gutenberg]
        n8n_batch -->|2. Deterministic Prep| TextPrep["Rust text-prep<br/>(HTTP Sidecar)"]
        n8n_batch -->|3. Summarize / Translate| LLMs["Local & Cloud LLMs"]
        n8n_batch -->|4. Validate & Upsert| MySQL
    end

    classDef container fill:#e1f5fe,stroke:#01579b,stroke-width:2px;
    classDef external fill:#fff3e0,stroke:#ff6f00,stroke-width:2px;
    class FE,BE,n8n_mail,n8n_batch,TextPrep,MySQL,SearchAPI,Qdrant,Ollama container;
    class User,Stripe,Sources,LLMs,Gmail,CF,Groq external;
```

---

## 3. バックエンド設計 (Backend Design)

**Tech Stack:** Java 21, Spring Boot 4.1 (WebFlux), Spring Security, R2DBC

### 3.1 リアクティブ・アーキテクチャ (High Performance)
I/O待ち（DBアクセス、外部APIコール）が頻発する読書・AI検索サービスの特性を考慮し、スレッドをブロックしない **Non-blocking I/O** アーキテクチャを採用しています。これにより、最小限のリソースで大量の同時リクエストを処理可能です。

### 3.2 認証・認可 (Identity & Access Management)
- **Stateless Authentication:**
  - JWT (JSON Web Token) を採用し、HttpOnly Cookie（`Secure` / `SameSite=Lax`）で管理するステートレスな認証基盤を構築。
- **Robust Verification Flow:**
  - 仮登録 → 認証トークン発行 → メール到達確認（Verify） → 本登録 の厳格なフローを実装。
  - `is_verified` フラグによるログイン制御と、トークン有効期限管理により不正アカウントを排除。
- **Role-Based Access Control (RBAC):**
  - エンドポイントレベルで `FREE` / `PREMIUM` の権限分離を実装（正式な有料プラン提供は準備中）。
  - API Gateway 層（Spring Security）で認証不要パス（Webhook等）と認証必須パスをホワイトリスト形式で管理。

### 3.3 データモデル設計 (Data Modeling)
**Spring Data R2DBC** を用いた非同期データアクセス層を構築。

- **User:** 認証情報、サブスクリプション状態、Stripe Customer ID に加え、無料会員の「本日分の閲覧回数」（`daily_view_count` / `last_view_date`）を条件付きアトミック UPDATE で一元管理。
- **Work:** 翻訳本文（完訳・超訳）、要約・考察メタデータ、作品・作者ポストカード画像参照を格納。青空文庫の底本・表記違いや連載各話については、出典を保持したまま代表作品へ束ねて提示するための関連情報を管理。
- **UserBookHistory:**
  - ユーザーごとの閲覧履歴を管理（日次カウンター更新と同一トランザクションで記録）。
  - **重複排除ロジック:** 直近60秒以内の同一書籍への連続アクセス時は閲覧回数の消費・履歴記録をスキップし、閲覧権限の不正消費を防止。

### 3.4 決済・サブスクリプション連携 (Payment Integration)
※ 決済・契約管理基盤は実装済みですが、正式な有料プランの提供は現在準備中です。

- **Stripe Integration:**
  - Checkout Session によるセキュアなカード情報入力。
  - Billing Portal によるユーザー主導の契約変更・解約フロー。
- **Idempotency (冪等性):**
  - Stripe Webhook では、`checkout.session.completed` で Premium プランを有効化し、`invoice.paid`（継続更新）で請求書明細の最も遅い期間終了日時まで有効期限を延長する。既存の有効期限の方が遅い場合はその期限を維持する。両イベントとも、イベントIDの重複排除（`processed_stripe_events` への `INSERT IGNORE`）と契約情報の更新を同一トランザクションで行う。
  - ネットワーク遅延等によるWebhook多重送信時も、重複適用されない堅牢なロジックを確立。

---

## 4. フロントエンド設計 (Frontend Design)

**Tech Stack:** React 19, TypeScript 5.9, React Router v7, Zustand 5, Vite (rolldown-vite), CSS（global）+ theme.ts

### 4.1 UX & 書架表示の最適化
- **Optimistic UI:** データのロード完了を待たずにスケルトンスクリーンを表示し、体感待ち時間を軽減。
- **Parallel Data Fetching:** ダッシュボード表示時に「ランキング」「新着」「履歴」等のAPIを並列リクエスト（`Promise.all`）し、初期描画時間を短縮。
- **書架整理と読書導線:**
  - 青空文庫の別版・連載を代表カード1件へ集約して一覧の重複を抑え、海外翻訳作品へ直接進める「海外名作・翻訳書架」や3Dページフリップリーダーを提供。
  - 作品・作者ごとのポストカード画像は WebP 形式で CDN 配信し、画像欠損時のフォールバックと共有用 OGP メタ情報を整備。
- **Access Control & Preview UI（有料プラン準備中）:**
  - 無料会員の1日あたり閲覧上限（10回）到達時には案内付きロック画面を表示し、詳細画面では本文の一部をグラデーション表示するプレビュー（ティーザー）UIをアクセス制御機能として実装済み。

### 4.2 API / 通知の統一 (Consistency)

- **API Client:** `apiClient` によりAPIアクセスを統一（`/api/v1`、`{ ok, status, data, message }` の共通フォーマットで返却）。
- **Toast通知:** 成功/失敗/認証切れ（401）などのメッセージ表示をトーストに集約し、画面ごとの実装差を抑制。
- **JWTの取り扱い:** `authToken` はサーバーから **HttpOnly Cookie**（`Secure` / `SameSite=Lax`）として発行し、フロントエンドの `authStore` はトークンを保持せずブラウザの Cookie 自動送信により認証。
- **状態同期:** 認証状態は `/api/v1/auth/me` の応答に基づいて `authStore` 上のユーザー情報のみを更新し、画面遷移時の不整合を抑止。

### 4.3 Security Implementation
- **XSS対策:** React の自動エスケープ機構に加え、フロントエンド配信層（Nginx）で自ドメインを軸に、必要な外部フォント・画像配信・アクセス解析のみ許可する Content Security Policy (CSP) を適用し、スクリプト実行元を制限。
- **機密情報の保護:** LocalStorage にはパスワードや JWT 等の機密情報を保存せず、認証トークンは HttpOnly Cookie で管理。

---

## 5. コンテンツ生産 & 非同期連携パイプライン (Content & Workflow Pipeline)

**Tech Stack:** n8n, Rust (`text-prep`), Local & Cloud LLMs, Gmail API (OAuth2)

### 5.1 コンテンツ生産パイプライン (Content Production Pipeline)
作品の取り込み・整形・生成・品質検証は、n8n をオーケストレーション層として各工程の責務を分離しています。

1. **Candidate Selection & Deduplication:** 青空文庫および Project Gutenberg 等のパブリックドメイン作品を候補化し、既存蔵書との重複を除外して取り込み対象を選定。
2. **Deterministic Preprocessing (`text-prep`):** ルビや注記処理など決定論的なテキスト整形は、Rust製の前処理サービス（`text-prep` HTTPサイドカー）へ切り出し、LLMによる生成処理と責務を分離。
3. **Hybrid AI Generation:** 要約・考察・翻訳（作品長に応じた完訳／超訳の切り替え）は、コストと処理特性に応じてローカル実行環境とクラウドAIを使い分けて実行。青空文庫の要約は標準プロンプトと優先度付きバッチで段階的に品質改善・更新し、全件を無差別に再生成しない運用を採用。
4. **Validation Gate & Upsert:** 生成結果はそのまま公開せず、スキーマ・見出し構造・長文生成特有の末尾欠落などを検証してから MySQL へ格納。

### 5.2 疎結合なメッセージング (Decoupled Messaging)
メール配信などの外部通信を伴う副作用処理は、メインのAPIサーバーから切り離し、n8n の Webhook へオフロードしています。
- **Gmail API (OAuth2):** バックエンドからのHTTPリクエストをトリガーに、認証メールやパスワードリセットメールを非同期配信。

---

## 6. セキュリティとインフラ (Security & Infrastructure)

本番運用（Production）を前提とした**多層防御 (Defense in Depth)** を実装しています。

### 6.1 ネットワークセキュリティ
- **Cloudflare Zero Trust (Tunnel):**
  - オリジンサーバーのインバウンドポート（80/443含む全ポート）を物理的に閉鎖。
  - Cloudflare エッジ経由のトラフィックのみを許可し、DDoS攻撃やポートスキャンを無効化。

### 6.2 通信セキュリティ
- **TLS 1.3 & HSTS:**
  - Cloudflare エッジにおける **TLS 1.3** の適用。
  - **HSTS (HTTP Strict Transport Security)** ヘッダの付与による HTTPS 通信の強制とダウングレード攻撃の抑止。

### 6.3 アプリケーションセキュリティ
- **Environment Isolation:** APIキーやDBパスワードはすべて環境変数（`.env`）で注入し、コードベースから完全に分離。
- **Security Headers:**
  - `Content-Security-Policy`: 自ドメインを軸に、必要な外部フォント・画像配信・アクセス解析のみ許可するCSPを適用（XSS対策）
  - `X-Content-Type-Options: nosniff`: MIMEスニフィング防止
  - `X-Frame-Options: SAMEORIGIN`: クリックジャッキング防止

- **Rate Limiting:** 認証系エンドポイント（ログイン／登録／パスワードリセット／認証メール再送）に対し、実IP（CF-Connecting-IP）基準で10回/分の制限をアプリ層（WebFilter）で実施。超過時は 429 と `Retry-After` ヘッダを返却。

- **Account Enumeration Protection:** パスワードリセット／認証メール再送は、登録の有無やアカウント状態にかかわらず同一のステータス・本文を返し、メールアドレスの存在を秘匿。

---

### 付録: 開発・運用と品質ゲート

- **Development Process:** 設計・実装・監査の役割を分離し、作業範囲・不変条件・検証条件を明文化したタスク仕様書（ブリーフ）単位で変更を管理
- **CI & Vulnerability Gate:** GitHub Actions による自動検証（テスト・静的解析・ビルド・脆弱性ゲート）を運用。新規CVE検出時は機能変更PRと分離して修正し、ロックファイルの手編集合成を禁止
- **Deployment:** マージ工程と本番反映を分離し、安全確認を伴う Docker Compose 手動デプロイで運用
- **Monitoring:** Better Stack による外形監視と Discord 通知、Cloudflare Analytics、Docker Container Logs

---

*このドキュメントは外部公開用に構成された技術概要です。内部的なIPアドレス、認証キー、詳細なAPI仕様については、非公開の内部ドキュメントを参照してください。*