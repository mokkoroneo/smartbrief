"""Read and publish immutable Wikisource archive entries."""

import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit

from extract import french_title, pinned, validate_body
from mediawiki import decode_json, require, sha256


MANIFEST_VERSION = 1
EXTRACTOR_VERSION = "gate3-1"
FRENCH_EXTRACTOR_VERSION = "gate3-2a2"
TEMPLATE_EXTRACTOR_VERSION = "gate3-3-templates"
ROLES = frozenset({"root", "index", "pages", "render", "evidence"})


def supported_extractor(version, language):
    return (version == EXTRACTOR_VERSION or
            (version == FRENCH_EXTRACTOR_VERSION and language == "fr") or
            (version == TEMPLATE_EXTRACTOR_VERSION and language in {"de", "ru"}))


def object_ref(data):
    digest = sha256(data)
    return {"path": f"objects/sha256/{digest[:2]}/{digest}", "bytes": len(data), "sha256": digest}


def work_path(source, source_id, revision):
    require(source in {"wikisource-fr", "wikisource-de", "wikisource-ru"}, "archive_source")
    require(all(type(i) is int and i > 0 for i in (source_id, revision)), "archive_identity")
    return f"works/{source}/{source_id}/{revision}/manifest.json"


def archive_path(root, relative):
    path = root
    require(not path.is_symlink() and not path.is_junction(), "archive_link")
    for part in relative.split("/"):
        require(re.fullmatch(r"[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)*", part), "archive_path")
        path = path / part
        require(not path.is_symlink() and not path.is_junction(), "archive_link")
    return path


def publish(root, relative, data):
    """Stage and verify on the destination volume, then publish without clobbering."""
    target = archive_path(root, relative)

    def check_existing():
        current = target.read_bytes()
        require(current == data and sha256(current) == sha256(data), f"archive_conflict:{relative}")

    if target.exists():
        check_existing()
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".pending-", dir=target.parent) as pending:
        staged = Path(pending) / target.name
        with staged.open("xb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        require(sha256(staged.read_bytes()) == sha256(data), f"archive_stage_hash:{relative}")
        try:
            if os.name == "nt":
                staged.rename(target)  # Windows rename fails if the destination exists.
            else:
                os.link(staged, target)  # POSIX rename would overwrite a concurrent publisher.
        except FileExistsError:
            check_existing()
            return False
    return True


def read_object(root, ref):
    digest = ref["sha256"]
    require(re.fullmatch("[0-9a-f]{64}", digest) is not None and
            ref["path"] == f"objects/sha256/{digest[:2]}/{digest}", "archive_object_path")
    data = archive_path(root, ref["path"]).read_bytes()
    require(object_ref(data) == {k: ref[k] for k in ("path", "bytes", "sha256")},
            f"archive_object_integrity:{ref['path']}")
    return data


def response_inputs(manifest, responses):
    inputs = {role: [] for role in ROLES - {"evidence"}}
    for ref, raw in responses:
        roles = ref["roles"]
        require(isinstance(roles, list) and roles and set(roles) <= ROLES and
                len(set(roles)) == len(roles), "archive_response_roles")
        data = decode_json(raw)
        for role in roles:
            if role != "evidence":
                inputs[role].append(data["parse"] if role == "render" else data)
    require(all(inputs[k] for k in ("root", "index", "pages")) and len(inputs["render"]) <= 1,
            "archive_response_inputs")
    for role, pins in (("root", [manifest["root"]]), ("index", [manifest["index"]]),
                       ("pages", manifest["pages"])):
        for pin in pins:
            if role == "index" and manifest["extractor_version"] == FRENCH_EXTRACTOR_VERSION:
                _, quality = pinned(pin, inputs[role], normalize_title=french_title)
            else:
                _, quality = pinned(pin, inputs[role])
            require(pin["proofread_level"] == quality and (role != "pages" or type(quality) is int),
                    "archive_proofread_level")
    return [inputs["root"], inputs["index"], inputs["pages"], next(iter(inputs["render"]), None)]


def replay_inputs(root, relative, *, raw_manifest=None):
    path = archive_path(root, relative)
    data = path.read_bytes() if raw_manifest is None else raw_manifest
    manifest = decode_json(data)
    require(data.endswith(b"\n") and b"\r" not in data and
            manifest["manifest_version"] == MANIFEST_VERSION and
            supported_extractor(manifest["extractor_version"], manifest["source_language"]),
            "archive_manifest_version_or_encoding")
    language = manifest["source_language"]
    source = manifest["source"]
    parsed_url = urlsplit(manifest["canonical_url"])
    require(source == f"wikisource-{language}" and parsed_url.scheme == "https" and
            parsed_url.netloc == f"{language}.wikisource.org" and parsed_url.path.startswith("/wiki/"),
            "archive_canonical_url")
    require(relative == work_path(source, manifest["source_id"], manifest["revision"]) and
            manifest["source_id"] == manifest["root"]["pageid"] and
            manifest["revision"] == manifest["root"]["revid"], "archive_identity")
    original = manifest["original"]
    inputs = response_inputs(manifest, [(ref, read_object(root, ref)) for ref in manifest["responses"]])
    pins = manifest | {"language": language, "sha256": original["sha256"]}
    if pins.get("approved_caveats") is None:
        pins.pop("approved_caveats", None)
    return pins, inputs


def verify_original(root, original, extracted):
    body = read_object(root, original)
    require(body == extracted and len(body.decode("utf-8")) == original["unicode_scalars"],
            "archive_original_mismatch")


def manifest_bytes(manifest):
    return (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def original_ref(raw):
    text = raw.decode("utf-8")
    validate_body(text)
    return object_ref(raw) | {"unicode_scalars": len(text)}
