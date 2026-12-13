"""Pinned revisions and shared restrictions for ProofreadPage transcriptions."""

import re
from html.parser import HTMLParser

from mediawiki import require, sha256, validate_chars


def pinned(expected, responses, *, normalize_title=lambda title: title):
    require(type(expected["pageid"]) is int and expected["pageid"] > 0 and
            type(expected["revid"]) is int and expected["revid"] > 0, "invalid_pin")
    rows = [p for result in responses for p in result["query"]["pages"]
            if "title" in p and normalize_title(p["title"]) == normalize_title(expected["title"])]
    require(rows and not ({"missing", "invalid"} & rows[0].keys()), "missing_page")
    require(len(rows) == 1, "duplicate_page")
    page = rows[0]
    revisions = page.get("revisions", [])
    require(len(revisions) == 1, "missing_or_duplicate_revision")
    revision, = revisions
    require(page["pageid"] == expected["pageid"] and revision["revid"] == expected["revid"] and
            page.get("lastrevid", revision["revid"]) == revision["revid"], "revision_mismatch")
    raw = revision["slots"]["main"]["content"]
    validate_chars(raw)
    if "wikitext_sha256" in expected:
        require(sha256(raw.encode()) == expected["wikitext_sha256"], "revision_hash_mismatch")
    return raw, page.get("proofread", {}).get("quality")


def without_metadata(text):
    return re.sub(r"<!--.*?-->|<noinclude>.*?</noinclude>", "", text, flags=re.S)


def template_names(text, allowed):
    # Check nested names too, including inside omitted editorial templates.
    names = re.findall(r"\{\{\s*([^{}|:\n]+?)(?=\s*[|}:])", text)
    require(len(names) == text.count("{{") == text.count("}}"), "invalid_template_markup")
    for name in names:
        require(name.strip().casefold() in allowed, f"unknown_template:{name.strip()}")


def templates(text, replace):
    inner = re.compile(r"\{\{([^{}]*)\}\}")
    while inner.search(text):
        text = inner.sub(lambda m: replace(m[1].split("|")), text)
    require("{{" not in text and "}}" not in text, "invalid_template_markup")
    return text


def attributes(tag):
    class TagParser(HTMLParser):
        def handle_startendtag(self, name, pairs):
            require(len(dict(pairs)) == len(pairs), "duplicate_attribute")
            self.result = dict(pairs)

    parser = TagParser()
    parser.feed(tag)
    parser.close()
    require(hasattr(parser, "result"), "invalid_reference")
    return parser.result


def french_title(title):
    return title.replace("_", " ")


def scan_range(root, prefix, index, titles, *, normalize_title=lambda title: title):
    tags = re.findall(r"<pages\b.*?/>", root, re.S | re.I)
    require(len(tags) == 1, "missing_or_duplicate_range")
    tag = tags[0][:-2].rstrip()
    if prefix == "Page":
        # ProofreadPage accepts this legacy unclosed, trailing author link.
        tag = re.sub(r'\sauteur="\[\[[^"<>\[\]]+\]\]$', "", tag)
    attrs = attributes(tag + " />")
    first, last = int(attrs["from"]), int(attrs["to"])
    require(first > 0 and last - first + 1 == len(titles), "reference_range_mismatch")
    name = attrs["index"]
    if prefix == "Page":
        require(normalize_title(index) == normalize_title(f"Livre:{name}"), "index_mismatch")
    else:
        require(index.endswith(":" + name), "index_mismatch")
    require([normalize_title(title) for title in titles] ==
            [normalize_title(f"{prefix}:{name}/{n}") for n in range(first, last + 1)],
            "reference_range_mismatch")
    return attrs, first


def section(text, label):
    value = rf"""(?:"{re.escape(label)}"|'{re.escape(label)}'|{re.escape(label)})"""
    starts = list(re.finditer(rf"<section\s+begin\s*=\s*{value}\s*/>", text))
    ends = list(re.finditer(rf"<section\s+end\s*=\s*{value}\s*/>", text))
    require(len(starts) == len(ends) == 1 and starts[0].end() < ends[0].start(), "section_boundary")
    text = text[starts[0].end():ends[0].start()]
    require(not re.search(r"<section\b", text, re.I), "adjacent_work")
    return text


def validate_body(body, forbidden=()):
    validate_chars(body)
    require(body.strip(), "empty_body")
    require(len(body) < 55_000, "character_limit")
    require(not any(marker in body for marker in forbidden), "adjacent_work")
    return body.encode("utf-8")
