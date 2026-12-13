"""Compare French ProofreadPage transcriptions with their fixed aggregate render."""

from html import unescape
import re
import unicodedata

from extract import french_title, scan_range, section, templates, without_metadata
from extract_fr import Element, RenderedPage
from mediawiki import Rejected, require, validate_chars


SPLIT = r"\{\{\s*tiret(2?)\s*\|([^{}|]+)\|([^{}|]+)\}\}"
WORD_PART = re.compile(r"[^\W\d_]+(?:[’'-][^\W\d_]+)*", re.UNICODE)
DIV = re.compile(r'<div(?:\s+style="[^"<>]*")?\s*>', re.I)
BREAK = re.compile(r"<br\s*/?>", re.I)
POEM = re.compile(r"<poem>(.*?)</poem>", re.I | re.S)


def space(text):
    return " ".join(text.split())


def render_line(text):
    return re.sub(r" +", " ", text).strip(" ")


def validate_root(root):
    def metadata(fields):
        require(len(fields) == 2 and fields[0].strip().casefold() == "textquality" and
                re.fullmatch(r"\d{1,3}%?", fields[1].strip()), "unknown_root_template:" + fields[0])
        return ""

    text = templates(without_metadata(root), metadata)
    text = re.sub(r"<pages\b.*?/>", "", text, count=1, flags=re.I | re.S)
    text = re.sub(r"\[\[Catégorie:[^\[\]\n]+\]\]", "", text)
    require(not text.strip(), "unexpected_root_content")


def page_body(raw, quality, title, checks):
    text = without_metadata(raw)
    if quality == 0:
        # A pinned page with an explicit header and no transcluded content can be blank.
        empty = not text.strip() and bool(re.match(
            r'\s*<noinclude>\s*<pagequality\s+level="0"(?:\s+user="[^"<>]*")?\s*/>', raw))
        checks.append({"kind": "blank_page", "page": title, "pinned_empty": empty})
        require(empty, "nonempty_or_unconfirmed_level_zero:" + title)
        return ""
    require(type(quality) is int and quality in {3, 4}, "proofread_level")
    require(text.strip(), "empty_proofread_page:" + title)
    if quality == 3:
        anomalies = [f"U+{ord(c):04X}" for c in sorted(set(text))
                     if unicodedata.category(c) == "Cf"]
        anomalies += re.findall(r"(?<=\w) {4,}(?=\w)", text)
        anomalies += re.findall(r"\w\n\w", text)
        checks.append({"kind": "proofread_level_3", "page": title, "anomalies": anomalies})
        require(not anomalies, "level_three_anomaly:" + title)
    return re.sub(r"<nowiki\s*/>", "", text, flags=re.I)


def join_split_words(fragments, titles, checks):
    joined_after = set()
    for i, title in enumerate(titles):
        for match in re.finditer(SPLIT, fragments[i], re.I):
            if match[1]:
                event = {"kind": "split_word", "pages": [titles[i - 1] if i else None, title],
                         "right": list(match.groups()[1:]), "joined": None}
                checks.append(event)
                raise Rejected("unpaired_tiret2:" + title)
            end = re.fullmatch(r"(?:'{2,5})?\s*", fragments[i][match.end():])
            following = fragments[i + 1] if i + 1 < len(titles) else ""
            start = re.match(r"^\s*(?:'{2,5})?" + SPLIT, following, re.I) if end else None
            left = match.groups()[1:]
            right = start.groups()[1:] if start and start[1] else None
            event = {"kind": "split_word", "pages": [title, titles[i + 1] if i + 1 < len(titles) else None],
                     "left": list(left), "right": list(right) if right else None, "joined": None}
            checks.append(event)
            require(left == right and all(WORD_PART.fullmatch(part) for part in left),
                    "split_boundary_mismatch:" + title)
            # Move the whole word to the end of the first page. Preserve punctuation on page two.
            event["joined"] = "".join(left)
            fragments[i] = fragments[i][:match.start()] + event["joined"]
            fragments[i + 1] = following[start.end():]
            joined_after.add(i)
    require(not any(re.search(r"\{\{\s*tiret2?\b", text, re.I) for text in fragments),
            "invalid_split_template")
    return joined_after


def transcription(text, title, corrections, poems):
    corr_contexts = iter(re.finditer(r"\{\{\s*Corr\s*\|[^{}]*\}\}", text, re.I))

    def replace(fields):
        name, *args = [field.strip() for field in fields]
        name = name.casefold()
        if name == "corr":
            require(len(args) == 2 and args[0] != args[1] and all(WORD_PART.fullmatch(a) for a in args),
                    "unresolved_corr:" + title)
            match = next(corr_contexts, None)
            require(match is not None, "unresolved_corr:" + title)
            corrections.append({"kind": "corr", "page": title, "printed": args[0], "corrected": args[1],
                                "context": text[max(0, match.start() - 45):match.end() + 45]})
            return args[0]
        if name in {"t3", "t4", "c", "centré", "d"}:
            style = {"t3": r"fw=bold", "t4": r"fw=bold", "c": r"lh=\d+(?:\.\d+)?",
                     "centré": r"lh=\d+(?:\.\d+)?", "d": r"\d+(?:\.\d+)?"}[name]
            require(args and args[0] and (len(args) == 1 or
                    (len(args) == 2 and re.fullmatch(style, args[1])) or
                    (name == "d" and len(args) == 3 and re.fullmatch(style, args[1]) and args[2] == "sc")),
                    "unsupported_template_arguments:" + name)
            return "\n\n" + args[0] + "\n\n"
        if name in {"t2", "sc", "t", "lang"}:
            if name == "lang":
                require(len(args) == 2 and re.fullmatch(r"[a-z]{2,3}(?:-[a-zA-Z0-9]+)*", args[0])
                        and args[1], "unsupported_template_arguments:lang")
                return args[1]
            require(args and args[0] and (len(args) == 1 or
                    (name == "t" and len(args) == 2 and re.fullmatch(r"\d+", args[1]))),
                    "unsupported_template_arguments:" + name)
            return args[0]
        if name == "—":
            require(not args or (len(args) == 1 and re.fullmatch(r"lh=\d+(?:\.\d+)?", args[0])),
                    "unsupported_template_arguments:—")
            return "\n\n—\n\n"
        if name == "astérisme" and not args:
            return "\n\n⁂\n\n"
        if name == "textquality" and len(args) == 1 and re.fullmatch(r"\d{1,3}%?", args[0]):
            return ""
        raise Rejected("unknown_template:" + name)

    text = templates(re.sub(r"'{2,5}", "", text), replace)
    text = BREAK.sub("\n", text)

    def poem(match):
        lines = [space(line) for line in unescape(match[1]).strip("\n").split("\n")]
        require(lines and lines[0] and lines[-1], "empty_or_ambiguous_poem:" + title)
        poems.append(lines)
        return "\n" + match[1] + "\n"

    text = POEM.sub(poem, text)
    # Parse the remaining divs to require balanced markup and retain their contents.
    text = DIV.sub("<div>", text)
    require(not re.search(r"<(?!/?div>)[^>]*>|\[\[", text), "adjacent_work_or_markup:" + title)
    RenderedPage(text)
    return unescape(re.sub(r"</?div>", "\n\n", text))


def rendered_body(scope, corrections, poems, checks):
    def walk(element, verse=False):
        if element.has_class("ws-pagenum"):
            return ""
        if element.tag == "style" and "data-mw-deduplicate" in element.attrs:
            return ""
        if element.tag == "br":
            return "\n"
        if element.tag == "hr":
            return "\n\n—\n\n"
        require(element.tag in {"div", "p", "h2", "h3", "h4", "span", "b", "i", "sup"},
                "unexpected_render_markup:" + element.tag)
        if element.has_class("coquille"):
            event = next(correction_iter, None)
            require(event is not None and event["printed"] == element.attrs.get("title") and
                    event["corrected"] == element.text(), "unresolved_corr_render")
            event["render_title"] = element.attrs["title"]
            event["render_text"] = element.text()
            checks.append(event)
            return event["printed"]
        if element.has_class("poem"):
            children = [c for c in element.children if isinstance(c, Element) or c.strip()]
            require(len(children) == 1 and isinstance(children[0], Element) and children[0].tag == "p",
                    "unexpected_poem_render")
            lines = [render_line(line) for line in walk(children[0], verse=True).strip("\n ").split("\n")]
            require([space(line) for line in lines] == next(poem_iter, None), "poem_line_mismatch")
            return "\n".join(lines)

        content = "".join((c.replace("\n", "" if verse else " ") if isinstance(c, str) else walk(c, verse))
                          for c in element.children)
        if not verse and element.tag in {"div", "p", "h2", "h3", "h4"}:
            return "\n\n" + content.strip() + "\n\n"
        return content

    correction_iter, poem_iter = iter(corrections), iter(poems)
    pieces = []
    previous_poem = False
    for child in scope.children:
        if isinstance(child, str):
            pieces.append(child.replace("\n", " "))
        elif child.tag == "div" and "itemscope" in child.attrs and any(child.find(
                lambda e: e.has_class("headertemplate") or e.has_class("headertemplate-journal"))):
            require(not any(piece.strip() for piece in pieces) and not any(child.find(
                lambda e: e.has_class("ws-pagenum"))), "unexpected_header_position")
        else:
            content = walk(child)
            if child.has_class("poem"):
                pieces.append(("\n" if previous_poem else "\n\n") + content)
                previous_poem = True
            elif content.strip() or child.tag == "br":
                if previous_poem:
                    pieces.append("\n\n")
                pieces.append(content)
                previous_poem = False
    require(next(correction_iter, None) is None, "missing_corr_render")
    require(next(poem_iter, None) is None, "missing_poem_render")
    return "\n".join(render_line(line) for line in "".join(pieces).split("\n"))


def extract(root, index, pages, manifest, rendered, checks):
    require(rendered is not None, "missing_render")
    require(rendered["wikitext"] == root, "render_revision_mismatch")
    pins = manifest["pages"]
    titles = [pin["title"] for pin in pins]
    attrs, _ = scan_range(root, "Page", index, titles, normalize_title=french_title)
    validate_root(root)
    require(not attrs.get("fromsection") and not attrs.get("onlysection"), "unsupported_range")

    fragments = [page_body(raw, quality, title, checks) for (raw, quality), title in zip(pages, titles)]
    if attrs.get("tosection"):
        fragments[-1] = section(fragments[-1], attrs["tosection"])
    render = RenderedPage(rendered["text"]).root
    wrappers = list(render.find(lambda e: e.has_class("prp-pages-output")))
    require(len(wrappers) == 1, "missing_or_duplicate_render_scope")
    scope, = wrappers
    markers = list(scope.find(lambda e: e.has_class("ws-pagenum")))
    nonblank = [pin for pin, (_, quality) in zip(pins, pages) if quality != 0]
    require([french_title(m.attrs.get("title", "")) for m in markers] ==
            [french_title(p["title"]) for p in nonblank], "render_page_order")
    for marker, pin in zip(markers, nonblank):
        if pin.get("printed_page") is not None:
            require(marker.attrs.get("id") == str(pin["printed_page"]), "printed_page_order")
    for event in checks:
        if event["kind"] == "blank_page":
            event["render_marker"] = False

    joined_after = join_split_words(fragments, titles, checks)
    corrections, poems = [], []
    transcribed = []
    for i, (fragment, title) in enumerate(zip(fragments, titles)):
        transcribed.append(transcription(fragment, title, corrections, poems))
        if i not in joined_after:
            transcribed.append(" ")
    body = rendered_body(scope, corrections, poems, checks)
    written = space("".join(transcribed))
    displayed = space(body)
    require(written == displayed, "render_transcription_mismatch")
    validate_chars(body)
    return re.sub(r"\n{3,}", "\n\n", body.strip()) + "\n"
