"""Russian ProofreadPage extraction of the diplomatic (ДО) variant."""

from html import unescape
import re

from extract import scan_range, template_names, templates, without_metadata
from mediawiki import require


ISOLATED_SOFT_SIGN = re.compile(r"(?<!\w)[ьЬ](?!\w)")
LEADING = re.compile(r"^\s*\{\{перенос2\|([^{}|]+)\|([^{}|]+)\}\}", re.I)
TRAILING = re.compile(r"\{\{перенос\|([^{}|]+)\|([^{}|]+)\}\}\s*$", re.I)


def variant(text):
    require(text.startswith("{{ВАР2|") and text.endswith("}}"), "invalid_var2")
    depth = 0
    separators = []
    for match in re.finditer(r"\{\{|\}\}|\|", text[2:-2]):
        if match[0] == "{{":
            depth += 1
        elif match[0] == "}}":
            depth -= 1
            require(depth >= 0, "invalid_var2")
        elif depth == 0:
            separators.append(match.start() + 2)
    require(depth == 0 and len(separators) == 2, "invalid_var2")
    return text[separators[0] + 1:separators[1]]


def extract(root, index, pages, manifest, rendered):
    root = without_metadata(root)
    template_names(root, {"отексте", "ъ", "едо", "^", "примечания", "категориистатей"})
    attrs, _ = scan_range(root, "Страница", index, [p["title"] for p in manifest["pages"]])
    require(set(attrs) == {"index", "from", "to"}, "unsupported_range")

    caveats = []
    pieces = []
    pending = None
    for offset, ((raw, quality), pin) in enumerate(zip(pages, manifest["pages"], strict=True)):
        require(quality in {3, 4}, "proofread_level")
        identity = {"pageid": pin["pageid"], "revid": pin["revid"]}
        if quality == 3:
            caveats.append(identity | {"reason": "proofread_level_3"})
        text = variant(without_metadata(raw).strip())
        leading = LEADING.match(text)
        trailing = TRAILING.search(text)
        require(pending == (leading.groups() if leading else None), "split_boundary_mismatch")
        pending = trailing.groups() if trailing else None
        require(not leading or not trailing or leading.end() <= trailing.start(), "split_boundary_mismatch")
        text = text[leading.end() if leading else 0:trailing.start() if trailing else None]
        if leading:
            text = "".join(leading.groups()) + text

        heading = r"(?m)^====\s*([0-9]+\.?)\s*====[ \t]*$"
        if offset == 0 and re.search(r"(?m)^====\s*1\.?\s*====\s*\n", text):
            front, text = re.split(r"(?m)^====\s*1\.?\s*====\s*\n", text, maxsplit=1)
            if front.strip():
                template_names(front, {"razr2", "^", "br"})
                require(re.fullmatch(r"\s*__NOEDITSECTION__\s*=== \{\{razr2\|[^{}\n]+\}\}\. ===\s*"
                                     r"\{\{\^\|\d+em\}\}\s*<center><small>'''[^'\n]+'''"
                                     r"<ref>(?:(?!</ref>).)*</ref></small></center>\s*", front, re.S),
                        "unexpected_front_matter")
            text = "1.\n\n" + text
        else:
            text = re.sub(heading, r"\1", text)
        require(not re.search(r"<ref\b|\[\[|<gallery|<section\b", text, re.I), "adjacent_work_or_markup")
        template_names(text, {"razr", "razr2", "right2", "indent-em", "опечатка", "о1", "^", "=", "акут", "гравис"})

        def replace(fields):
            name, *args = fields
            key = name.strip().casefold()
            if key in {"razr", "razr2", "right2"} and len(args) == 1:
                return args[0]
            if key == "indent-em" and len(args) in {1, 2}:
                return args[1] if len(args) == 2 else ""
            if key == "опечатка" and len(args) == 3 and args[2] == "О1":
                return args[0]
            if key == "о1" and len(args) == 2:
                return args[0]
            if key == "^" and len(args) == 1 and re.fullmatch(r"\d+(?:\.\d+)?em", args[0]):
                return ""
            signs = {"^": "", "=": "=", "акут": "\u0301", "гравис": "\u0300"}
            require(key in signs and not args, f"unexpected_body_template:{name}")
            return signs[key]

        text = templates(text, replace)
        text = re.sub(r"</?(?:div|center|small)(?:\s[^<>]*)?>", "", text)
        text = unescape(re.sub(r"'{2,}", "", text)).replace("\u00ad", "")
        require(not re.search(r"[<>{}\[\]|=]", text), "unhandled_body_markup")
        count = len(ISOLATED_SOFT_SIGN.findall(text))
        if count:
            caveats.append(identity | {"reason": "isolated_soft_sign", "count": count})
        pieces.append(text)
    require(pending is None, "split_boundary_mismatch")

    whole = ""
    for text in pieces:
        if whole:
            whole = whole.rstrip() + ("\n\n" if re.match(r"\s*\n\s*\n", text) else " ")
        whole += text.lstrip()
    whole = re.sub(r"(?m)[ \t]+$", "", whole)
    whole = re.sub(r"\n{3,}", "\n\n", whole).strip() + "\n"
    require(len(ISOLATED_SOFT_SIGN.findall(whole)) == sum(c.get("count", 0) for c in caveats),
            "isolated_soft_sign_at_boundary")
    return whole, caveats
