"""German SeitePR extraction, including labelled shared-page boundaries."""

import re

from extract import section, template_names, templates, without_metadata
from mediawiki import require


def extract(root, index, pages, manifest, rendered):
    if rendered is not None:
        require(rendered["wikitext"] == root, "render_revision_mismatch")
    root = without_metadata(root)
    template_names(root, {"navigation2", "textdaten", "blocksatzstart", "blocksatzend",
                          "references", "sortierung", "seitepr"})
    refs = re.findall(r"\{\{SeitePR\|(\d+)\|([^|}]+)(?:\|([^}]+))?\}\}", root)
    require(refs and len(refs) == len(re.findall(r"\{\{\s*SeitePR\b", root, re.I)), "invalid_reference")
    titles = ["Seite:" + name.replace("_", " ") for _, name, _ in refs]
    require(titles == [p["title"] for p in manifest["pages"]], "reference_order")

    segments = []
    printed = []
    for (number, _, label), (raw, quality) in zip(refs, pages, strict=True):
        require(quality == 4 and re.search(r'<pagequality\s+level="4"', raw), "proofread_level")
        text = without_metadata(raw)
        if label:
            text = section(text, label)
        require(not re.search(r"<section\b|\[\[|<gallery\b|<img\b", text, re.I), "adjacent_work_or_markup")
        template_names(text, {"seite", "linecentersize", "right", "center"})
        printed.append(int(number))

        def replace(fields):
            name, *args = fields
            if name == "Seite" and len(args) == 1 and args[0].isdigit():
                printed.append(int(args[0]))
                return ""
            if name == "LineCenterSize" and len(args) == 3 and args[2].strip("'.") == manifest["root"]["title"]:
                return ""
            if name == "right" and len(args) == 1:
                return "\n" + args[0]
            if name == "center" and args == ["*"]:
                return ""
            raise ValueError(f"unexpected_body_template:{name}")

        segments.append(templates(text.strip(), replace))

    require(printed == list(range(printed[0], printed[-1] + 1)), "printed_page_order")
    text = " ".join(segments)
    text = re.sub(r"<ref>[^<]+</ref>", "", text)
    text = re.sub(r"<poem>(.*?)</poem>", r"\n\n\1\n\n", text, flags=re.S)
    text = re.sub(r"''([^'\n]+)''", r"\1", text)
    require(not re.search(r"''|[<>{}\[\]]|&(?:#\w+|[a-z]+);", text, re.I), "unhandled_body_markup")
    require(not re.search(r"(?<!\w)(?:[^\W\d_][ \t]+){3,}[^\W\d_](?!\w)", text), "split_letters")
    blocks = re.split(r"\n\s*\n", text.strip())
    return "\n\n".join("\n".join(re.sub(r"[ \t]+", " ", line).strip()
                                 for line in block.split("\n")) for block in blocks) + "\n"
