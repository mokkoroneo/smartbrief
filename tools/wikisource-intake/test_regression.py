"""Replay the three archived PoCs when WIKISOURCE_FIXTURE_ROOT is set."""

import json
import os
from pathlib import Path
import tempfile
import unittest

from cli import main
from mediawiki import load_json, sha256


FIXTURE_ROOT = os.getenv("WIKISOURCE_FIXTURE_ROOT")
EXPECTED = {
    "fr": (25021, "de49802411b7beee832b4b025f2dcc4eb6cfb58b0d90fd467f1fdc888b427195"),
    "de": (38431, "9a52a2acfea0ecbf6fcf38d6fde3e5aa7045de5107d9e0f172604b60a642b5bc"),
    "ru": (46805, "97edd62a67fe17ca6443f5ba58299b41a877fbf5374d93237affa71121d3a8fa"),
}


def pin(old):
    return {"title": old["title"], "pageid": old["pageid"],
            "revid": old.get("revid", old.get("lastrevid"))}


@unittest.skipUnless(FIXTURE_ROOT, "set WIKISOURCE_FIXTURE_ROOT to replay the saved PoCs")
class RegressionTest(unittest.TestCase):
    def replay(self, language, manifest, root, index, pages, render=None):
        chars, digest = EXPECTED[language]
        manifest.update(language=language, sha256=digest)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            pinned_manifest = tmp / "pinned.json"
            pinned_manifest.write_text(json.dumps(manifest), encoding="utf-8")
            out = tmp / "out"
            args = ["--manifest", str(pinned_manifest), "--root-response", str(root),
                    "--index-response", str(index), "--page-response", str(pages), "--output", str(out)]
            if render:
                args += ["--render-response", str(render)]
            main(args)
            evidence = load_json(out / "manifest.json")
            raw = (out / "source.txt").read_bytes()
            self.assertEqual((len(raw.decode("utf-8")), sha256(raw)), (chars, digest))
            self.assertEqual((evidence["unicode_scalars"], evidence["sha256"]), (chars, digest))

    def test_67140_fr(self):
        directory = Path(FIXTURE_ROOT) / "wikisource-fr-poc-20261212"
        old = load_json(directory / "manifest.json")
        pages = [pin(p) | {"printed_page": p["printed_page"]} for p in old["pages"]]
        self.replay("fr", {"root": pin(old["root"]), "index": pin(old["index"]), "pages": pages},
                    directory / "01-root-query.json", directory / "02-index-pages.json",
                    directory / "02-index-pages.json", directory / "03-fixed-parse.json")

    def test_67141_de(self):
        directory = Path(FIXTURE_ROOT) / "wikisource-de-poc2-20261212"
        old = load_json(directory / "manifest.json")
        self.replay("de", {"root": pin(old["root"]), "index": pin(old["index"]),
                           "pages": [pin(p) for p in old["references"]],
                           "forbidden_markers": ["So erzählte mir mein Vater.",
                                                 "Die Karawane hatte das Ende",
                                                 "Das Märchen vom falschen Prinzen"]},
                    directory / "01-root.json", directory / "03-provenance.json",
                    directory / "02-editions.json", directory / "04-fixed.json")

    def test_67142_ru(self):
        directory = Path(FIXTURE_ROOT) / "wikisource-ru-poc3-adopted-20261212"
        cache = Path(os.getenv("WIKISOURCE_RU_CACHE", Path(tempfile.gettempdir()) / "wikisource-ru-poc3-20261212"))
        old = load_json(directory / "manifest.json")
        for label, digest in old["evidence"]["cached_response_hashes"].items():
            self.assertEqual(sha256((cache / (label + ".json")).read_bytes()), digest)
        candidate = old["candidate"]
        root = pin(candidate | {"title": candidate["page_title"]})
        source_pages = candidate["scan_pages"]
        pages = [pin(p) | {"wikitext_sha256": p["wikitext_sha256"]} for p in source_pages]
        items = []
        for p in source_pages:
            ids = {key: p[key] for key in ("pageid", "revid")}
            if p["proofread_level"] == 3:
                items.append(ids | {"reason": "proofread_level_3"})
            if p["scan"] == 91:
                items.append(ids | {"reason": "isolated_soft_sign", "count": 1})
        self.replay("ru", {"root": root, "index": pin(candidate["index"]) |
                           {"wikitext_sha256": candidate["index"]["wikitext_sha256"]},
                           "pages": pages, "approved_caveats": {
                               "root": {key: root[key] for key in ("pageid", "revid")},
                               "sha256": EXPECTED["ru"][1], "items": items}},
                    cache / "04-edition.json", cache / "01-index.json", cache / "02-scans.json")
