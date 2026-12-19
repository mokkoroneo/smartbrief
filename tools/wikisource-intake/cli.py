"""Extract an explicitly pinned work from saved MediaWiki API responses."""

import argparse
import json
from pathlib import Path

import extract_de
import extract_fr
import extract_fr_extended
import extract_ru
from archive import (EXTRACTOR_VERSION, FRENCH_EXTRACTOR_VERSION, TEMPLATE_EXTRACTOR_VERSION,
                     replay_inputs, supported_extractor)
from extract import french_title, pinned, validate_body
from mediawiki import load_json, require, sha256


EXTRACTORS = {"fr": extract_fr.extract, "de": extract_de.extract, "ru": extract_ru.extract}
FIXED_RENDER_EXTRACTORS = {"de": extract_de.extract_fixed, "ru": extract_ru.extract_fixed}


def extract(manifest, root_responses, index_responses, page_responses, rendered=None, *, checks=None):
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
    default = FRENCH_EXTRACTOR_VERSION if language == "fr" else EXTRACTOR_VERSION
    if rendered is not None and language in FIXED_RENDER_EXTRACTORS:
        default = TEMPLATE_EXTRACTOR_VERSION
    version = manifest.get("extractor_version", default)
    require(supported_extractor(version, language), "unsupported_extractor_version")
    extended = version == FRENCH_EXTRACTOR_VERSION
    if extended:
        pinned(index_pin, index_responses, normalize_title=french_title)
    else:
        pinned(index_pin, index_responses)
    pages = [pinned(pin, page_responses) for pin in page_pins]
    for pin, (_, quality) in zip(page_pins, pages):
        if "proofread_level" in pin:
            require(type(quality) is int and pin["proofread_level"] == quality, "proofread_level_mismatch")
    if rendered is not None:
        require(all(rendered[key] == root_pin[key] for key in ("title", "pageid", "revid")),
                "render_revision_mismatch")
    extended_evidence = {}
    if extended:
        checks = [] if checks is None else checks
        body = extract_fr_extended.extract(root, index_pin["title"], pages, manifest, rendered, checks)
        extended_evidence = {"extractor_version": FRENCH_EXTRACTOR_VERSION, "checks": checks}
    elif version == TEMPLATE_EXTRACTOR_VERSION:
        require(rendered is not None, "missing_render")
        require(rendered["wikitext"] == root, "render_revision_mismatch")
        body = FIXED_RENDER_EXTRACTORS[language](root, index_pin["title"], pages, manifest, rendered)
        extended_evidence = {"extractor_version": version}
    else:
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
                 "approved_caveats": caveats} | extended_evidence


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, help="local file or archive-relative POSIX path")
    parser.add_argument("--archive-root", type=Path)
    parser.add_argument("--root-response", type=Path, action="append")
    parser.add_argument("--index-response", type=Path, action="append")
    parser.add_argument("--page-response", type=Path, action="append")
    parser.add_argument("--render-response", type=Path)
    parser.add_argument("--output", required=True, type=Path, help="new output directory")
    args = parser.parse_args(argv)
    queries = (args.root_response, args.index_response, args.page_response)
    if args.archive_root:
        if any(queries) or args.render_response:
            parser.error("--archive-root uses responses from the archive manifest")
    elif not all(queries):
        parser.error("provide root, index and page responses, or use --archive-root")
    try:
        args.output.mkdir()
    except OSError as error:
        parser.exit(2, f"{error}\n")
    evidence = {"status": "quarantined"}
    checks = []
    try:
        if args.archive_root:
            manifest, inputs = replay_inputs(args.archive_root, args.manifest)
        else:
            manifest = load_json(Path(args.manifest))
            inputs = [[load_json(p) for p in paths] for paths in queries]
            inputs.append(load_json(args.render_response)["parse"] if args.render_response else None)
        evidence["language"] = manifest["language"]
        evidence["root"] = manifest["root"]
        raw, evidence = extract(manifest, *inputs, checks=checks)
        if args.archive_root:
            evidence["archive_manifest"] = args.manifest
        (args.output / "source.txt").write_bytes(raw)
    except (ValueError, KeyError, TypeError, OSError) as error:
        evidence["status"] = "quarantined"
        evidence["reason"] = str(error)
        if checks:
            evidence["checks"] = checks
    (args.output / "manifest.json").write_bytes(
        (json.dumps(evidence, ensure_ascii=True, indent=2) + "\n").encode("utf-8"))
    if evidence["status"] == "quarantined":
        parser.exit(2, f"Quarantined: {evidence['reason']}\n")


if __name__ == "__main__":
    main()
