"""Russian ProofreadPage extraction of the diplomatic (ДО) variant."""

from html import unescape
import re

from extract import scan_range, template_names, templates, without_metadata
from extract_fixed import compare_render, expand, header, normalized, render_scope
from mediawiki import Rejected, require


ISOLATED_SOFT_SIGN = re.compile(r"(?<!\w)[ьЬ](?!\w)")
LEADING = re.compile(r"^\s*\{\{перенос2\|([^{}|]+)\|([^{}|]+)\}\}", re.I)
TRAILING = re.compile(r"\{\{перенос\|([^{}|]+)\|([^{}|]+)\}\}\s*$", re.I)


def variants(text, *, fixed=False):
    opening = r"\{\{(?:ВАР|вар|ВАР2)\|" if fixed else r"\{\{ВАР2\|"
    require(re.match(opening, text) and text.endswith("}}"), "invalid_var2")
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
    old, modern = text[separators[0] + 1:separators[1]], text[separators[1] + 1:-2]
    require(old.strip() and modern.strip(), "invalid_var2")
    return old, modern


def join_word(text, pending):
    leading = LEADING.match(text)
    trailing = TRAILING.search(text)
    require(pending == (leading.groups() if leading else None), "split_boundary_mismatch")
    require(not leading or not trailing or leading.end() <= trailing.start(), "split_boundary_mismatch")
    if trailing:
        require((not trailing.start() or text[trailing.start() - 1].isspace()) and
                re.fullmatch(r"[^\W\d_]+\u00ad?", trailing[1]) and
                re.fullmatch(r"[^\W\d_]+[.!?]?", trailing[2]), "invalid_split_word")
    text = text[leading.end() if leading else 0:trailing.start() if trailing else None]
    if leading:
        require(not text or not text[0].isalnum(), "invalid_split_word")
        text = leading[1].removesuffix("\u00ad") + leading[2] + text
    return text, trailing.groups() if trailing else None


METADATA = set("""
    НАЗВАНИЕ АВТОР ПЕРЕВОДЧИК ЯЗЫКОРИГИНАЛА СОДЕРЖАНИЕ ДАТАПУБЛИКАЦИИ
    ДАТАСОЗДАНИЯ ПРЕДЫДУЩИЙ СЛЕДУЮЩИЙ КАЧЕСТВО ЛИЦЕНЗИЯ ИСТОЧНИК РЕДАКЦИИ СТИЛЬ
""".split())


def header_spelling(fields):
    name, *args = fields
    key = name.casefold()
    letters = {"ъ": "ъ", "е": "ѣ", "и": "і", "и!": "І"}
    if key in letters and not args:
        return letters[key]
    if key == "едо" and args in ([], ["ъ.", ""], [".", ""], ["а", "о"]):
        return args[0] if args else "ДО"
    raise Rejected("invalid_header_spelling:" + name)


def fixed_range(root, index, manifest):
    require(re.search(r"/ДО(?:/|$)| \(ДО\)$", manifest["root"]["title"]), "not_diplomatic_edition")
    fields, rest = header(without_metadata(root), "Отексте", METADATA, inline=header_spelling)
    require(fields.get("АВТОР") and fields.get("НАЗВАНИЕ") and
            fields.get("ЛИЦЕНЗИЯ") in {"PD-old", "PD-old-70"}, "invalid_work_header")
    # Only the pages tag can occur inside the layout wrappers. Metadata and
    # category macros must never be accepted as part of a transcription.
    outer = re.fullmatch(
        r"""(?:(<div class=(?:'text'|"text")>)\s*)?(\{\{bc\|)?(<pages\b[^<>{}]*\/>)(?(2)\}\})"""
        r"\s*(?(1)</div>)\s*"
        r"(?:\{\{КатегорииСтатей\|[А-Яа-яЁё -]+(?:\|[А-Яа-яЁё -]+)?"
        r"(?:\|ТИП=журнал)?\|ВИД=(?:поэзия|проза)\}\}\s*)?"
        r"(?:\[\[Категория:[^{}\[\]|<>\n]+\]\]\s*)*", rest)
    require(outer, "unexpected_root_content")
    titles = [p["title"] for p in manifest["pages"]]
    attrs, first = scan_range(outer[3], "Страница", index, titles)
    require(set(attrs) == {"index", "from", "to"}, "unsupported_range")
    return first


def typeset(fields, modern):
    name, *args = fields
    key = name.casefold()
    if key == "fsp" and not args:
        return "\u2007"
    if modern and key == "ё" and not args:
        return "ё"
    if key == "---" and args == ["3em", "1em"]:
        return "\n\n"
    if key == "indent" and len(args) == 2 and args[0] in {"1.6", "2"}:
        args = args[1:]
    elif key not in {"c", "xl", "razr", "razr2", "sc"}:
        raise Rejected("unknown_or_invalid_template:" + name)
    require(len(args) == 1 and args[0].strip() and not re.search(r"[<>=\n]", args[0]),
            "invalid_wrapper:" + name)
    return "\n\n" + args[0] + "\n\n" if key == "c" else args[0]


def verse(text):
    # bc/s and bc/e span the entire poem, sometimes closing outside ВАР2.
    match = re.fullmatch(
        r"(?:__NOEDITSECTION__\s+)?=== ([^=\n]+) ===\s*\{\{\^\}\}\s*\{\{bc/s\}\}\s*"
        r"<poem>(.*?)</poem>\s*"
        r"(?:\{\{br\|<small>(\{\{razr\|\{\{sc\|[^{}|\n]+\}\}\}\})</small>\}\}\s*)?"
        r"\{\{bc/e\}\}", text, re.S)
    require(match, "invalid_poem_layout")
    title, content, signature = match.groups()
    stanzas = re.split(r"</poem>\s*<br />\s*<poem>", content)
    require(all(s.strip() for s in stanzas), "empty_poem")
    return "\n\n".join([title, *stanzas, signature or ""])


def transcription(fragments, *, modern):
    pending, parts = None, []
    for fragment in fragments:
        text, pending = join_word(fragment, pending)
        if parts:
            parts.append("\n\n" if re.match(r"\s*\n\s*\n", text) else " ")
        parts.append(text.strip())
    require(pending is None, "split_boundary_mismatch")
    text = "".join(parts)
    if "<poem>" in text:
        text = verse(text)
    text = expand(text, lambda fields: typeset(fields, modern), {("c", "xl"), ("razr", "sc")})
    text = re.sub(r"('{2,3})([^'\n]+)\1", r"\2", text)
    require(not re.search(r"''|__|[<>{}\[\]|=]|&(?:#\w+|[a-z]+);|\u00ad", text, re.I),
            "unhandled_body_markup")
    require(not ISOLATED_SOFT_SIGN.search(text), "isolated_soft_sign")
    return normalized(text)


def check_render(html, body, first, pages, rules):
    scope = render_scope(html, lambda e: e.has_class("prp-pages-output"))
    markers = list(scope.find(lambda e: e.has_class("pagenumber")))
    require(len(markers) == len(pages), "render_page_order")
    for i, (marker, page) in enumerate(zip(markers, pages)):
        require(marker.attrs.get("data-page-name") == page["title"] and
                marker.attrs.get("data-page-index") == str(first + i) and
                marker.attrs.get("data-page-quality") == str(page["proofread_level"]) and
                marker.text() == "[" + marker.attrs.get("data-page-number", "") + "]",
                "render_page_order")
    separators = list(scope.find(lambda e: e.tag == "hr"))
    require(len(separators) == rules and all(e.has_class("hr-custom") for e in separators),
            "render_separator_mismatch")

    def omit(node):
        return (node.has_class("pagenumber") or
                (node.tag == "style" and "data-mw-deduplicate" in node.attrs) or
                (node.tag == "link" and node.attrs.get("rel") == "mw-deduplicated-inline-style"))

    compare_render(scope, body, omit)


def extract_fixed(root, index, pages, manifest, rendered):
    first = fixed_range(root, index, manifest)
    old, modern, caveats = [], [], []
    for (raw, quality), pin in zip(pages, manifest["pages"], strict=True):
        require(quality in {3, 4} and re.match(rf'\s*<noinclude>\s*<pagequality\s+level="{quality}"', raw),
                "proofread_level")
        if quality == 3:
            caveats.append({"pageid": pin["pageid"], "revid": pin["revid"], "reason": "proofread_level_3"})
        text = without_metadata(raw).strip()
        suffix = "{{bc/e}}" if text.endswith("{{bc/e}}") else ""
        left, right = variants(text.removesuffix(suffix).rstrip(), fixed=True)
        old.append(left + suffix)
        modern.append(right + suffix)
    # Parse both branches so ignored parameters cannot hide an unsupported
    # transclusion. Only the pre-reform reading is compared and published.
    transcription(modern, modern=True)
    body = transcription(old, modern=False)
    check_render(rendered["text"], body, first, manifest["pages"], sum(s.count("{{---|") for s in old))
    return body, caveats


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
        old, _ = variants(without_metadata(raw).strip())
        text, pending = join_word(old, pending)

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
