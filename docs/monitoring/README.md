# SmartBrief 監視・アラート導入

## Better Stack の登録値

Koichi が無料チームを作り、MFA を有効にする。すべての監視の正規通知先は Koichi の管理用メールアドレス。無料枠の3分間隔を使用し、Status Page は作成・紐づけとも行わない。

| 種別 | 表示名 | 登録値と有効化 |
| --- | --- | --- |
| キーワードモニター | Site | https://smartbrief.jp/ に `SmartBrief` が含まれることを確認。3分間隔、SSL 証明書の期限通知を有効化。 |
| HTTP モニター | API | https://api.smartbrief.jp/healthz に HTTP GET。3分間隔。第1段の通知試験中だけ有効にし、試験終了後は Paused。本番デプロイの承認後に有効化。 |
| ハートビート | Backup | 期待間隔1日、猶予1時間。 |
| ハートビート | Summary | 期待間隔3分、猶予10分。 |

Koichi が無料チーム画面で Outgoing Webhooks と Outgoing e-mails は利用不可と確認した。Better Stack の標準メールを正規通知とし、緊急 Discord への複写は Koichi 管理の Google Apps Script が SmartBrief サーバー外から5分周期で行う。緊急 Discord Webhook は GAS 側で Koichi が管理する。既存のバックアップ成功用 Discord は引き続き専用ノードから通知する。

無料枠は料金ページに「Free for personal projects」と明記されている。SmartBrief の課金開始時に申込規約を再確認し、有料枠への切替え要否を判断する。[Better Stack 料金](https://betterstack.com/pricing)

## 秘密 URL の保管先

| 変数 | 保管・反映 |
| --- | --- |
| `SB_HB_BACKUP_URL` | Koichi 管理の compose 用環境設定。n8n コンテナの環境に注入する。 |
| `SB_HB_SUMMARY_A_URL` | 同上。 |

compose の `.env` に記入した値がコンテナの環境にも渡るよう、Koichi がサービスの環境変数注入設定を確認し、コンテナに反映する。`.env` は Compose の変数展開元であり、それだけで全変数がコンテナへ渡るわけではない。送信サブワークフローは成功・失敗・手動・進行途中の実行データを保存しない。URL は送信処理の中で読み込み、親に返す入力・出力には含めない。送信例外は詳細を除いた固定メッセージにする。n8n の受信用ポート開放は不要。

## n8n の設定を反映する

1. Koichi の管理セッションで対象3フローの現行 JSON を取得し、安全な場所にロールバック用として保管する。ファイル名は任意。フロー ID は AutoBuckup by google drive が `ytghWPsO4Q6h72Lg`、要約自動作成A が `3tyjY3hkIuAeuxzi`、Bug Report が `FdgRGRdbTJ8V0pjC`。
2. 下記の最初のコマンドで送信フローを生成し、n8n に読み込んで保存する。送信フローの実際の ID を控え、同じ所有者のワークフローから呼べることと、Workflow Settings の保存4項目が無効になっていることを実画面で確認する。
3. 実際の送信フロー ID を使って残りを生成する。パッチは現行3フローの JSON を入力に取り、更新後の JSON を別ディレクトリに出す。既存のアクティブフローを新規フローとして複製するとスケジュールが重複するため、既存 ID のままノードと配線を更新し、呼び出し先の ID と既存 OAuth 資格情報の割当てを確認する。Bug Report の既存 Discord 分岐も比較する。[n8n の JSON 入出力](https://docs.n8n.io/workflows/export-import/)
4. zip の選択は現行ディレクトリ内の `all_databases_backup_*.zip` を使う。ファイル名は `all_databases_backup_YYYYMMDD_HHMMSS.zip`（ローカルの実名。Drive 上ではアップロード時に実行日のプレフィックスが付く）で、日付を日本時間の当日と照合し、サイズが正であるファイルを送信する。

2026-11-28 の本番適用で作成した送信フローの ID は `akmwvIo20JqyarX1`。API で成功・失敗・手動・進行途中の履歴保存がすべて無効であることを確認済み。

```powershell
node docs/monitoring/prepare-workflows.mjs sender billing-api/build/monitoring
node docs/monitoring/prepare-workflows.mjs patch billing-api/build/monitoring <sender-id> <backup-export> <summary-export> <bug-report-export>
node docs/monitoring/verify-workflows.mjs
```

## 確認する配線

- **バックアップ**。読み取り後に当日分の選別と正確なバイト数の取得を行う。Drive アップロード後に同じファイル ID を取得し、削除フラグとサイズを照合する。成功 ping は照合の正常側から既存 Discord と並行に分岐する。当日分ゼロ、0バイト、サイズ不一致は /fail 側に接続する。
- **要約A**。`Get Target Novel` に Always Output Data を設定し、`work_id` の有無で対象ゼロの正常側と既存処理へ分岐させる。対象ゼロと `Update MySQL` 完了は `要約完了 ping` に接続し、Execute Once を有効にする。`Error判定時` 完了は `要約失敗 ping` に接続する。
- **Bug Report**。既存の `Error Trigger → If → Discord` を維持し、追加経路で発生元 ID を絞り込む。既存のバックアップ成功 Discord ノードの失敗は、既存経路で報告し、バックアップ用の /fail は発火させない。

## 検証

1. Koichi がデプロイ前のモニター API を一時有効化し、現行の `401` を Better Stack が検知して、管理用メールと緊急 Discord に1回ずつ届くことを確認する。GAS の周期による数分の遅延を見込み、確認後は直ちに Paused に戻す。
2. 両ハートビートへテスト ping を送り、Better Stack に受信が表示されることを確認する。続けて /fail を送り、管理用メールと緊急 Discord に届くことを確認する。最後に成功 ping を送り、試験インシデントの復旧を確認する。[ハートビート](https://betterstack.com/docs/uptime/cron-and-heartbeat-monitor/)
3. ワークフロー JSON、Git 差分、n8n の実行履歴・ログを確認する。URL を出力せず、見つかった場合も値を報告に含めない。送信フローの Workflow Settings も照合する。
4. 本番デプロイ承認後、API を有効化して 200 を継続検知する。503 を作る試験は既存トラフィックへの影響を確認してから実施する。バックアップ実サイクルで Drive 検証後の ping、要約A の実サイクルで ping、承認済みの停止試験で猶予経過後のアラートを確認する。

要約A の選定は `LIMIT 1`、本文 `800〜15,000` 文字。分割ノード名は「10000字に分割」、実装は JavaScript の `chunkSize = 2000`（UTF-16 コード単位）で、1回あたり最大15チャンク。BMP の文字だけなら最大8チャンク。チャンク単位の明示 Wait は10秒で、最大計150秒。実行全体とモデル呼び出しに13分以内を保証する設定がなく、調査時の保存履歴511件に分割ノードへ到達した記録はなかった。対象付き実行は実サイクルで計測する。

長編処理に起因するアラートが出た場合は、既存コードを維持し、Better Stack の Summary ハートビートの猶予を15〜20分へ引き上げる。
