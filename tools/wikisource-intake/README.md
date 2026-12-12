# Wikisource intake

Python 標準ライブラリで、版を固定した仏・独・露の Wikisource API 保存応答から本文を抽出する。成功時は UTF-8 BOM なし・LF の `source.txt` と検疫結果の `manifest.json` が出力される。検疫時は終了コード 2 と理由付きの `manifest.json` が出力される。

```powershell
python -B tools/wikisource-intake/cli.py --manifest pins.json --root-response root.json --index-response index.json --page-response pages.json --render-response parse.json --output new-output-directory
```

入力マニフェストには `language`（`fr`、`de`、`ru`）、`root`、`index`、本文参照順の `pages` を指定する。各版指定には `title`、`pageid`、`revid` を必須とし、`wikitext_sha256` で保存ウィキテキストも固定できる。`sha256` は抽出後の期待ハッシュ、`forbidden_markers` は対象作品に固有の混入検査文字列で、いずれも省略できる。

保存応答は MediaWiki `action=query` の `formatversion=2` で、各ページの版・本文（main slot）と、本文参照ページの校正レベルを含める。応答ファイルオプションは区分ごとに複数指定できる。仏語には固定ルートの `action=parse` 応答（`text` と `wikitext` を含む）が必要。CLI は指定ファイルを読み取る。MediaWiki HTTP クライアントは取得処理から個別に利用する。

露語で校正レベル 3 や孤立軟音符がある版を承認する場合は、`approved_caveats` に `root`（`pageid` と `revid`）、抽出本文の `sha256`、参照順の `items` を指定する。`items` の各項目は該当頁の `pageid`、`revid`、理由（`proofread_level_3` または `isolated_soft_sign`）を持つ。後者は `count` も必要。

## オフライン試験

```powershell
$env:WIKISOURCE_FIXTURE_ROOT = (Resolve-Path ..).Path
python -B -m unittest discover -s tools/wikisource-intake -v
```

`WIKISOURCE_FIXTURE_ROOT` は仏・独の PoC と露語採用 PoC の各ディレクトリの親を指す。露語の生応答は既定の `$env:TEMP\wikisource-ru-poc3-20261212`、または `WIKISOURCE_RU_CACHE` の指定先を参照する。この環境変数 `WIKISOURCE_FIXTURE_ROOT` を省略した場合、保存応答を使う3件の回帰はスキップされる。
