# Wikisource intake

Python 標準ライブラリで、版を固定した仏・独・露の Wikisource API 保存応答から本文を抽出する。成功時は UTF-8 BOM なし・LF の `source.txt` と検疫結果の `manifest.json` が出力される。検疫時は終了コード 2 と理由付きの `manifest.json` が出力される。

```powershell
python -B tools/wikisource-intake/cli.py --manifest pins.json --root-response root.json --index-response index.json --page-response pages.json --render-response parse.json --output new-output-directory
```

入力マニフェストには `language`（`fr`、`de`、`ru`）、`root`、`index`、本文参照順の `pages` を指定する。各版指定には `title`、`pageid`、`revid` を必須とし、`wikitext_sha256` で保存ウィキテキストも固定できる。`sha256` は抽出後の期待ハッシュ、`forbidden_markers` は対象作品に固有の混入検査文字列で、いずれも省略できる。

保存応答は MediaWiki `action=query` の `formatversion=2` で、各ページの版・本文（main slot）と、本文参照ページの校正レベルを含める。応答ファイルオプションは区分ごとに複数指定できる。仏語には固定ルートの `action=parse` 応答（`text` と `wikitext` を含む）が必要。CLI は指定ファイルを読み取る。MediaWiki HTTP クライアントは取得処理から個別に利用する。

仏語の新規抽出は `gate3-2a2` を使用する。固定ウィキテキストと集成レンダーを照合し、見出し、詩行と連、原印刷形を採用した訂正を本文に反映する。検疫ログの `checks` に校正レベル3の頁検査、空頁、改頁語と訂正の照合を記録する。既存の `gate3-1` アーカイブは記録された抽出器バージョンで再現できる。アーカイブに入っていない旧形式の仏語入力を再現する場合は、pins に `"extractor_version": "gate3-1"` を指定する。

露語で校正レベル 3 や孤立軟音符がある版を承認する場合は、`approved_caveats` に `root`（`pageid` と `revid`）、抽出本文の `sha256`、参照順の `items` を指定する。`items` の各項目は該当頁の `pageid`、`revid`、理由（`proofread_level_3` または `isolated_soft_sign`）を持つ。後者は `count` も必要。

## オフライン試験

```powershell
$env:WIKISOURCE_ARCHIVE_ROOT = 'C:\n8n_data\aozora_data\wikisource_artifacts'
python -B -m unittest discover -s tools/wikisource-intake -v
```

`WIKISOURCE_ARCHIVE_ROOT` 未設定時は固定回帰3件をスキップする。固定回帰はアーカイブのマニフェストと保存応答から抽出し、保存原文オブジェクトにも照合する。

単体の再抽出はアーカイブルートと POSIX 形式の相対マニフェストパスを指定する。

```powershell
python -B tools/wikisource-intake/cli.py --archive-root $env:WIKISOURCE_ARCHIVE_ROOT --manifest works/wikisource-fr/4122169/13341551/manifest.json --output fr-extracted
```

初回移行の入力指定は `python -B tools/wikisource-intake/migrate_archive.py --help` を参照。移行時は対象原文・生応答・参照証跡のハッシュを前後で確認する。アーカイブの既存ファイルは同じ内容なら再利用し、内容が異なる場合は中断する。訂正版は別のrevisionで追加する。
