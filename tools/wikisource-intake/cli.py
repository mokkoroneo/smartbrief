"""Extract an explicitly pinned work from saved MediaWiki API responses."""

import argparse
import json
from pathlib import Path

import extract_de
import extract_fr
import extract_ru
from extract import pinned, validate_body
from mediawiki import load_json, require, sha256


EXTRACTORS = {"fr": extract_fr.extract, "de": extract_de.extract, "ru": extract_ru.extract}


def extract(manifest, root_responses, index_responses, page_responses, rendered=None):
    language = manifest["language"]
    module = EXTRACTORS[language]
    root_pin, index_pin, page_pins = manifest["root"], manifest["index"], manifest["pages"]
    pins = [root_pin, index_pin, *page_pins]
    for field in ("title", "pageid"):
        require(len({p[field] for p in pins}) == len(pins), "duplicate_page")
    require(page_pins, "missing_page")
    require(all("error" not in data for data in [*root_responses, *index_responses, *page_responses]),
            "mediawiki_error")
    root, _ = pinned(root_pin, root_responses)
    pinned(index_pin, index_responses)
    pages = [pinned(pin, page_responses) for pin in page_pins]
    if rendered is not None:
        require(all(rendered[key] == root_pin[key] for key in ("title", "pageid", "revid")),
                "render_revision_mismatch")
    body = module(root, index_pin["title"], pages, manifest, rendered)
    caveats = []
    if language == "ru":
        body, caveats = body
    raw = validate_body(body, manifest.get("forbidden_markers", []))
    digest = sha256(raw)
    if caveats or "approved_caveats" in manifest:
        require(manifest.get("approved_caveats") == {
            "root": {key: root_pin[key] for key in ("pageid", "revid")},
            "sha256": digest,
            "items": caveats,
        }, "unapproved_caveat")
    if "sha256" in manifest:
        require(digest == manifest["sha256"], "body_hash_mismatch")
    return raw, {"status": "extracted", "language": language, "root": root_pin, "index": index_pin,
                 "pages": page_pins, "unicode_scalars": len(body), "sha256": digest,
                 "approved_caveats": caveats}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--root-response", required=True, type=Path, action="append")
    parser.add_argument("--index-response", required=True, type=Path, action="append")
    parser.add_argument("--page-response", required=True, type=Path, action="append")
    parser.add_argument("--render-response", type=Path)
    parser.add_argument("--output", required=True, type=Path, help="new output directory")
    args = parser.parse_args(argv)
    try:
        args.output.mkdir()
    except OSError as error:
        parser.exit(2, f"{error}\n")
    evidence = {"status": "quarantined"}
    try:
        manifest = load_json(args.manifest)
        evidence["language"] = manifest["language"]
        evidence["root"] = manifest["root"]
        raw, evidence = extract(manifest, [load_json(p) for p in args.root_response],
                                [load_json(p) for p in args.index_response],
                                [load_json(p) for p in args.page_response],
                                load_json(args.render_response)["parse"] if args.render_response else None)
        (args.output / "source.txt").write_bytes(raw)
    except (ValueError, KeyError, TypeError, OSError) as error:
        evidence["status"] = "quarantined"
        evidence["reason"] = str(error)
    (args.output / "manifest.json").write_bytes(
        (json.dumps(evidence, ensure_ascii=True, indent=2) + "\n").encode("utf-8"))
    if evidence["status"] == "quarantined":
        parser.exit(2, f"Quarantined: {evidence['reason']}\n")


if __name__ == "__main__":
    main()
