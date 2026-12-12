"""Import and audit the three Gate 3-1 fixed works from their original PoCs."""

import argparse
import json
from pathlib import Path

from archive import (EXTRACTOR_VERSION, MANIFEST_VERSION, archive_path, manifest_bytes,
                     object_ref, original_ref, publish, replay_inputs, response_inputs,
                     verify_original, work_path)
from cli import extract
from extract import pinned
from mediawiki import decode_json, require, sha256


FIXED = {
    "fr": (4122169, 13341551, 25021, "de49802411b7beee832b4b025f2dcc4eb6cfb58b0d90fd467f1fdc888b427195"),
    "de": (153990, 2365387, 38431, "9a52a2acfea0ecbf6fcf38d6fde3e5aa7045de5107d9e0f172604b60a642b5bc"),
    "ru": (566149, 5689599, 46805, "97edd62a67fe17ca6443f5ba58299b41a877fbf5374d93237affa71121d3a8fa"),
}


class Sources:
    def __init__(self):
        self.files = {}

    def read(self, path):
        data = path.read_bytes()
        previous = self.files.setdefault(path, sha256(data))
        require(sha256(data) == previous, f"source_changed:{path}")
        return data

    def json(self, path):
        return decode_json(self.read(path))

    def log(self, path):
        return [decode_json(line) for line in self.read(path).splitlines()]

    def verify(self):
        for path, digest in self.files.items():
            require(sha256(path.read_bytes()) == digest, f"source_changed:{path}")


def pin(old):
    keys = ("title", "pageid", "wikitext_sha256", "printed_page")
    return {key: old[key] for key in keys if key in old} | {"revid": old.get("revid", old.get("lastrevid"))}


def prepare(language, directory, sources, ru_poc=None, ru_cache=None):
    original = sources.read(directory / f"source-{language}.txt")
    candidate = sources.json(directory / "candidate.json")
    old = sources.json(directory / "manifest.json")
    roles = {}
    expected_hashes = {}
    forbidden = []
    caveats = None
    if language == "fr":
        names = old["api_artifacts"]
        log = {row["artifact"]: row["bytes"] for row in sources.log(directory / "requests.jsonl")
               if row["status"] == 200}
        roles = {"01-root-query.json": ["root"], "02-index-pages.json": ["index", "pages"],
                 "03-fixed-parse.json": ["render"]}
        root, index, pages = old["root"], old["index"], old["pages"]
    elif language == "de":
        log = {row["response_file"]: row["response_sha256"] for row in sources.log(directory / "requests.jsonl")
               if row["status"] == 200}
        expected_hashes = {row["response_file"]: row["response_sha256"] for row in old["responses"]}
        require(log == expected_hashes, "de_evidence_hash_mismatch")
        names = sorted(expected_hashes)
        roles = {"01-root.json": ["root"], "02-editions.json": ["pages"],
                 "03-provenance.json": ["index"], "04-fixed.json": ["render"]}
        root, index, pages = old["root"], old["index"], old["references"]
        forbidden = ["So erzählte mir mein Vater.", "Die Karawane hatte das Ende", "Das Märchen vom falschen Prinzen"]
    else:
        for name, digest in old["evidence"]["previous_hashes"].items():
            require(sha256(sources.read(ru_poc / name)) == digest, f"ru_poc_hash_mismatch:{name}")
        expected_hashes = {name + ".json": digest for name, digest in old["evidence"]["cached_response_hashes"].items()}
        log = {row["label"] + ".json": row["response_sha256"] for row in sources.log(ru_poc / "requests.jsonl")
               if row["status"] == 200}
        require(log == expected_hashes, "ru_evidence_hash_mismatch")
        names = sorted(expected_hashes)
        roles = {"01-index.json": ["index"], "02-scans.json": ["pages"], "04-edition.json": ["root"]}
        root, index, pages = candidate | {"title": candidate["page_title"]}, candidate["index"], candidate["scan_pages"]
        items = []
        for page in pages:
            ids = {key: page[key] for key in ("pageid", "revid")}
            if page["proofread_level"] == 3:
                items.append(ids | {"reason": "proofread_level_3"})
            if page["scan"] == 91:
                items.append(ids | {"reason": "isolated_soft_sign", "count": 1})
        require(len(items) == 35, "ru_caveat_set")
        caveats = {"root": {key: root[key] for key in ("pageid", "revid")},
                   "sha256": FIXED["ru"][3], "items": items}

    documents = []
    queries = {"root": [], "index": [], "pages": []}
    for name in names:
        raw = sources.read((ru_cache if language == "ru" else directory) / name)
        if language == "fr":
            require(len(raw) == log[name], f"fr_response_length:{name}")
        else:
            require(sha256(raw) == expected_hashes[name], f"response_hash_mismatch:{name}")
        response_roles = roles.get(name, ["evidence"])
        documents.append((object_ref(raw) | {"name": name, "roles": response_roles}, raw))
        for role in response_roles:
            if role in queries:
                queries[role].append(decode_json(raw))

    def qualified(old_pin, role):
        expected = pin(old_pin)
        raw, level = pinned(expected, queries[role])
        return expected | {"proofread_level": level, "wikitext_sha256": sha256(raw.encode("utf-8"))}

    original_data = original_ref(original)
    source_id, revision, chars, digest = FIXED[language]
    require((int(candidate["source_id"]), int(candidate["revision"])) == (source_id, revision) and
            (original_data["unicode_scalars"], original_data["sha256"]) == (chars, digest),
            "fixed_work_mismatch")
    manifest = {
        "manifest_version": MANIFEST_VERSION, "extractor_version": EXTRACTOR_VERSION,
        "source": f"wikisource-{language}", "source_language": language,
        "source_id": source_id, "revision": revision, "canonical_url": candidate["canonical_url"],
        "root": qualified(root, "root"), "index": qualified(index, "index"),
        "pages": [qualified(p, "pages") for p in pages], "original": original_data,
        "responses": [ref for ref, _ in documents], "approved_caveats": caveats,
    }
    pins = manifest | {"language": language, "sha256": digest}
    if caveats is None:
        pins.pop("approved_caveats")
    if forbidden:
        manifest["forbidden_markers"] = pins["forbidden_markers"] = forbidden
    raw, _ = extract(pins, *response_inputs(manifest, documents))
    require(raw == original, "fixed_original_mismatch")
    return manifest, documents + [(original_data, original)]


def migrate(args):
    sources = Sources()
    staged = {}
    manifests = []
    refs = 0
    for lang in FIXED:
        manifest, documents = prepare(lang, getattr(args, lang), sources, args.ru_poc, args.ru_cache)
        for ref, data in documents:
            require(staged.setdefault(ref["path"], data) == data, "archive_duplicate_conflict")
        refs += len(documents)
        relative = work_path(manifest["source"], manifest["source_id"], manifest["revision"])
        manifests.append((relative, manifest_bytes(manifest)))
    sources.verify()
    for relative, data in [*staged.items(), *manifests]:
        current = archive_path(args.archive_root, relative)
        if current.exists():
            require(current.read_bytes() == data, f"archive_conflict:{relative}")
    fresh = sum(publish(args.archive_root, relative, data) for relative, data in staged.items())
    report = []
    for relative, data in manifests:
        publish(args.archive_root, relative, data)
        pins, inputs = replay_inputs(args.archive_root, relative)
        raw, _ = extract(pins, *inputs)
        verify_original(args.archive_root, pins["original"], raw)
        report.append({"path": relative, "sha256": sha256(data),
                       "unicode_scalars": len(raw.decode("utf-8")), "original_sha256": sha256(raw)})
    sources.verify()
    return {"objects": len(staged), "object_bytes": sum(map(len, staged.values())),
            "manifest_bytes": sum(len(data) for _, data in manifests),
            "deduplicated_references": refs - len(staged), "objects_added": fresh,
            "existing_objects_reused": len(staged) - fresh, "manifests": report,
            "source_hashes_unchanged": {str(path): digest for path, digest in sources.files.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("archive-root", "fr", "de", "ru", "ru-poc", "ru-cache"):
        parser.add_argument("--" + option, type=Path, required=True)
    try:
        print(json.dumps(migrate(parser.parse_args()), ensure_ascii=True, indent=2))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    main()
