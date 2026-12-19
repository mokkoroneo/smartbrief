"""Russian ProofreadPage extraction of the diplomatic (ДО) variant."""

from html import unescape
import re
from urllib.parse import unquote

from extract import scan_range, template_names, templates, without_metadata
from extract_fixed import compare_render, expand, header, is_ornament, normalized, render_scope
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
                re.fullmatch(r"[^\W\d_]+[,.!?]?", trailing[2]), "invalid_split_word")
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
    letters = {"ъ": "ъ", "е": "ѣ", "и": "і", "и!": "І", "ф!": "Ѳ"}
    if key in letters and not args:
        return letters[key]
    if key == "едо" and args in ([], ["ъ.", ""], [".", ""], ["а", "о"]):
        return args[0] if args else "ДО"
    raise Rejected("invalid_header_spelling:" + name)


def variant_range(root):
    fields, rest = header(root, "Отексте", METADATA, transform=lambda key, value: expand(value, header_spelling))
    require(fields.get("АВТОР") and fields.get("НАЗВАНИЕ") and
            fields.get("ЛИЦЕНЗИЯ") in {"PD-old", "PD-old-70"}, "invalid_work_header")
    # Only the pages tag can occur inside the layout wrappers. Metadata and
    # category macros must never be accepted as part of a transcription.
    outer = re.fullmatch(
        r"""(?:(<div class=(?:'text'|"text")>)\s*)?(\{\{bc\|)?(<pages\b[^<>{}]*/>)(?(2)\}\})"""
        r"\s*(?(1)</div>)\s*"
        r"(?:\{\{КатегорииСтатей\|[А-Яа-яЁё -]+(?:\|[А-Яа-яЁё -]+)?"
        r"(?:\|ТИП=журнал)?\|ВИД=(?:поэзия|проза)(?:\|СОРТИРОВКА=([A-Za-z]+!))?\}\}\s*)?"
        r"(?:\[\[Категория:[^{}\[\]|<>\n]+\]\]\s*)*", rest)
    require(outer, "unexpected_root_content")
    require(not outer[4] or fields["НАЗВАНИЕ"].endswith(outer[4] + "]]"), "invalid_sort_title")
    return outer[3]


def article_range(root):
    fields, rest = header(root, "Остатье", {"КАЧЕСТВО"})
    require(fields == {"КАЧЕСТВО": "3"}, "invalid_article_header")
    outer = re.fullmatch(
        r'<div class="text">\s*(<pages\b[^<>{}]*/>)\s*</div>\s*'
        r"\{\{\^\|1em\}\}\s*\{\{PD-old\}\}\s*"
        r"\{\{КатегорииСтатей\|[А-Яа-яЁё -]+\u200e?\|ТИП=журнал\|ВИД=проза\}\}\s*", rest)
    require(outer, "unexpected_root_content")
    return outer[1]


def fixed_range(root, index, manifest):
    require(re.search(r"/ДО(?:/|$)| \(ДО\)$", manifest["root"]["title"]), "not_diplomatic_edition")
    root = without_metadata(root).strip()
    article = root.startswith("{{Остатье\n")
    tag = article_range(root) if article else variant_range(root)
    titles = [p["title"] for p in manifest["pages"]]
    attrs, first = scan_range(tag, "Страница", index, titles)
    require(set(attrs) == {"index", "from", "to"}, "unsupported_range")
    return first, article


def printed_quote(args, corrections):
    require(len(args) == 3 and args[2] == "О1", "invalid_correction")
    printed, corrected = args[:2]
    require(printed != corrected and all(re.fullmatch(r"[«»А-Яа-яЁёѢѣІі ,.!?]+", item)
                                         for item in (printed, corrected)), "invalid_correction")
    readings = [re.sub("[«»]", "", item) for item in (printed, corrected)]
    require(readings[0] == readings[1] and any(c.isalpha() for c in readings[0]), "non_quote_correction")
    corrections.append((printed, corrected))
    return printed


def typeset(fields, modern, corrections):
    name, *args = fields
    key = name.casefold()
    if corrections is not None:
        if key == "опечатка":
            return printed_quote(args, corrections)
        if key == "акут" and not args:
            return "\u0301"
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


def article_pages(fragments, title):
    """A single, already diplomatic text with two centered headings and a signature."""
    start = re.match(
        r'<div align="center" style="margin-top: 10ex; margin-bottom: 1ex; font-weight: bold; font-size: 200%;">'
        r'\{\{razr\|([^{}|\n]+)\}\}\.</div>\s+'
        r'<div align="center" style="margin-top: 1ex; margin-bottom: 2ex; font-weight: bold;">'
        r'\{\{razr\|ПОВЕСТЬ\}\}\.</div>\s+', fragments[0])
    require(start and start[1] == title.upper(), "invalid_article_heading")
    fragments[0] = start[1] + ".\n\nПОВЕСТЬ.\n\n" + fragments[0][start.end():]
    signature = re.search(r"\n\n\{\{br\|\{\{sc\|([А-ЯЁ]\. [А-Яа-яЁёІіѣ]+[.])\}\}\}\}\Z", fragments[-1])
    require(signature, "invalid_article_signature")
    fragments[-1] = fragments[-1][:signature.start()] + "\n\n" + signature[1]
    return [re.sub(r"^<br />(?=\n\n)", "", fragment) for fragment in fragments]


def numbered_poem(text, title):
    """One labelled poem. The numeral and the verse have separate ВАР2 calls."""
    match = re.fullmatch(
        r"__NOEDITSECTION__\s+==== <center><big>\{\{ВАР2\|([IVX]+)\.\|\1\}\}</big><br />"
        r"\{\{razr\|([A-Z]+!)\}\}</center> ====\s+\{\{\^\|1em\}\}\s+\{\{bc/s\}\}\s+"
        r"<section begin=(p\d+) /><poem>(\{\{ВАР2\|.*\}\})</poem><section end=\3 />\s+"
        r'\{\{bc/e\}\}\s+\{\{\^\|0\.6em\}\}\s+<div style="text-align: center;">'
        r"\[\[Файл:Разделитель 01\.svg\|50px\]\]</div>", text, re.S)
    require(match and match[1] + ". " + match[2] == title.upper(), "invalid_numbered_poem")
    heading = match[1] + ".\n" + match[2] + "\n\n"
    indent = re.compile(r"(?m)^\{\{indent-em\|1\.2\}\}")
    (old, count), (modern, other) = [indent.subn("", part) for part in variants(match[4])]
    require(count == other and count > 0, "invalid_poem_indent")
    return heading + old, heading + modern, count


def transcription(fragments, *, modern, corrections=None):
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
    if corrections is not None:
        text = re.sub(r"(?<!\n)\n(?!\n)", " ", text)
    text = expand(text, lambda fields: typeset(fields, modern, corrections), {("c", "xl"), ("razr", "sc")})
    text = text.replace("&nbsp;", "\u00a0")
    text = re.sub(r"('{2,3})([^'\n]+)\1", r"\2", text)
    require(not re.search(r"''|__|[<>{}\[\]|=]|&(?:#\w+|[a-z]+);|\u00ad", text, re.I),
            "unhandled_body_markup")
    require(not ISOLATED_SOFT_SIGN.search(text), "isolated_soft_sign")
    return normalized(text)


def printed_readings(scope, corrections):
    spans = list(scope.find(lambda e: e.has_class("error2")))
    require(len(spans) == len(corrections), "correction_count_mismatch")
    readings = {}
    for span, (printed, corrected) in zip(spans, corrections):
        require(span.tag == "span" and span.children == [corrected] and
                span.attrs.get("title") == f"Исправлена очевидная опечатка (было: {printed})",
                "correction_render_mismatch")
        readings[span] = printed
    return readings


def poem_ornament(scope, indents):
    links = list(scope.find(lambda e: e.has_class("mw-file-description")))
    require(len(links) == 1 and links[0].tag == "a" and not links[0].text() and
            unquote(links[0].attrs.get("href", "")) == "/wiki/Файл:Разделитель_01.svg", "invalid_poem_rule")
    images = list(links[0].find(lambda e: True))
    require(len(images) == 1 and not images[0].attrs.get("alt") and
            is_ornament(images[0], "Разделитель_01.svg", 60, 50, 6), "invalid_poem_rule")
    spaces = list(scope.find(lambda e: e.tag == "span" and e.attrs.get("style") == "margin-left:1.2em"))
    require(len(spaces) == indents and all(e.children == ["\u200e"] for e in spaces), "invalid_poem_indent")
    return {links[0], *spaces}


def check_render(html, body, first, pages, rules, corrections, indents):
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
    ornament = poem_ornament(scope, indents) if indents is not None else set()

    def omit(node):
        return (node in ornament or node.has_class("pagenumber") or
                (node.tag == "style" and "data-mw-deduplicate" in node.attrs) or
                (node.tag == "link" and node.attrs.get("rel") == "mw-deduplicated-inline-style"))

    compare_render(scope, body, omit, readings=printed_readings(scope, corrections),
                   extra_tags={"h4", "center", "big"} if ornament else ())


def extract_fixed(root, index, pages, manifest, rendered):
    first, article = fixed_range(root, index, manifest)
    title = manifest["root"]["title"].rsplit("/", 1)[-1]
    old, modern, caveats, corrections = [], [], [], []
    indents = None
    for (raw, quality), pin in zip(pages, manifest["pages"], strict=True):
        require(quality in {3, 4} and re.match(rf'\s*<noinclude>\s*<pagequality\s+level="{quality}"', raw),
                "proofread_level")
        if quality == 3:
            caveats.append({"pageid": pin["pageid"], "revid": pin["revid"], "reason": "proofread_level_3"})
        text = without_metadata(raw).strip()
        if article:
            old.append(text)
            continue
        if len(pages) == 1 and text.startswith("__NOEDITSECTION__"):
            left, right, indents = numbered_poem(text, title)
            old.append(left)
            modern.append(right)
            continue
        suffix = "{{bc/e}}" if text.endswith("{{bc/e}}") else ""
        left, right = variants(text.removesuffix(suffix).rstrip(), fixed=True)
        old.append(left + suffix)
        modern.append(right + suffix)
    # Parse both branches so ignored parameters cannot hide an unsupported
    # transclusion. Only the pre-reform reading is compared and published.
    if article:
        old = article_pages(old, title)
    else:
        transcription(modern, modern=True)
    body = transcription(old, modern=False, corrections=corrections if article else None)
    check_render(rendered["text"], body, first, manifest["pages"], sum(s.count("{{---|") for s in old),
                 corrections, indents)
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
