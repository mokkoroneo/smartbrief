"""German SeitePR extraction, including labelled shared-page boundaries."""

from html import unescape
import re

from extract import section, template_names, templates, without_metadata
from extract_fixed import compare_render, expand, header, normalized, render_scope
from mediawiki import Rejected, require


NAVIGATION = {"AUTOR", "ARTIKEL", "KAPITEL", "VORIGER", "NÄCHSTER", "STATUS"}
TEXT_DATA = set("""
    VORIGER NÄCHSTER AUTOR TITEL SUBTITEL HERKUNFT HERAUSGEBER AUFLAGE VERLAG
    ENTSTEHUNGSJAHR ERSCHEINUNGSJAHR ERSCHEINUNGSORT ÜBERSETZER ORIGINALTITEL
    ORIGINALSUBTITEL ORIGINALHERKUNFT WIKIPEDIA BILD QUELLE KURZBESCHREIBUNG
    SONSTIGES BENUTZERHILFE INDEXSEITE BEARBEITUNGSSTAND
""".split())
PAGE_REF = re.compile(r"\{\{SeitePR\|([1-9]\d*)\|([^|{}\[\]<>\n]+)(?:\|([\w-]+))?\}\}")
BREAK = re.compile(r"\n[ \t]*\n[ \t]*\{\{PRZU\}\}\s*\Z")


def bibliography(key, value):
    if key in {"HERKUNFT", "AUFLAGE"}:
        return value.replace("<br />", " ")
    if key == "QUELLE":
        return re.sub(r"^\{\{GBS\|([A-Za-z0-9_-]{12})\}\}", r"\1", value)
    return value


def grimm_footer(text, title, number):
    # These links are rendered outside the transcription. A numbered comment
    # must refer to this tale, and the displayed edition must match the target.
    edition = re.compile(re.escape(title) + r" \((18\d\d)\)\|Ausgabe \1")
    comment = re.compile(r"Kinder- und Haus-Märchen Band 3 \((18\d\d)\)/Anmerkungen#"
                         + number + r"\|Kommentar \1")
    while link := re.match(r"\{\{Andere Version\|([^{}\n]+)\}\}\s*", text):
        require(link[1] == "---" or edition.fullmatch(link[1]) or comment.fullmatch(link[1]),
                "invalid_edition_link")
        text = text[link.end():]
    return text


def fixed_references(root, index, title):
    text = without_metadata(root).strip()
    heading, number = title, None
    if text.startswith("{{Navigation2\n"):
        fields, text = header(text, "Navigation2", NAVIGATION)
        require(fields.get("KAPITEL") == title and fields.get("STATUS") == "fertig", "invalid_navigation")
    else:
        fields, text = header(text, "Textdaten", TEXT_DATA, transform=bibliography)
        if khm := re.match(r"\{\{KHM\|([^|{}\n]+)\}\}\s*", text):
            number_field = re.fullmatch(r"seit \d{4}: KHM ([1-9]\d*)", fields.get("SONSTIGES", ""))
            require(number_field and title == khm[1] + " (" + fields.get("ERSCHEINUNGSJAHR", "") + ")",
                    "invalid_tale_identity")
            number, title, text = number_field[1], khm[1], text[khm.end():]
            heading = number + ".<br />" + title
        require(fields.get("TITEL") == title and fields.get("BEARBEITUNGSSTAND") == "fertig"
                and index == "Index:" + fields.get("INDEXSEITE", ""), "invalid_textdata")
    require(fields.get("AUTOR"), "missing_author")
    start = re.match(r"\{\{BlockSatzStart(?:\|1em)?\}\}\s*", text)
    require(start, "missing_body_start")
    text = text[start.end():]
    refs = []
    while match := PAGE_REF.match(text):
        refs.append(match.groups())
        text = text[match.end():].lstrip()
    require(refs, "invalid_reference")
    # References may have their own inner BlockSatz. No transclusion after this point.
    end = re.match(r"(?:(\{\{BlockSatzStart\}\}\s*)?\{\{References\|(?:LIN|NUL|TIT\|Wikisource)\}\}\s*"
                   r"(?(1)\{\{BlockSatzEnd\}\}\s*))?\{\{BlockSatzEnd\}\}\s*", text)
    require(end, "invalid_body_end")
    text = text[end.end():]
    if text.startswith("{{Navigation2\n"):
        footer, text = header(text, "Navigation2", {"VORIGER", "NÄCHSTER", "TOP"})
        require(footer.get("TOP") == "x" and all(footer.get(k) == fields.get(k)
                for k in ("VORIGER", "NÄCHSTER")), "invalid_footer")
    if number:
        text = grimm_footer(text, title, number)
    require(re.fullmatch(r"(?:\{\{SORTIERUNG:[^{}|<>\n]+\}\}\s*)?"
                         r"(?:\[\[(?:Kategorie|en|eo|es|ru|pt|fr):[^\[\]{}|<>\n]+\]\]\s*)*", text),
            "unexpected_root_content")
    return refs, heading


def alignment(name, args, title):
    if name == "linecentersize":
        require(len(args) == 3 and args[:2] in (["120", "18"], ["100", "20"])
                and args[2] == "'''" + title + ".'''", "invalid_heading")
        return "\n\n" + title.replace("<br />", "\n") + ".\n\n"
    else:
        require(len(args) == 1 and args[0].strip() and not re.search(r"[=<>\n]", args[0]),
                "invalid_alignment:" + name)
    return "\n\n" + args[-1] + "\n\n"


def strip_notes(text, notes):
    def note(match):
        if match["prefix"]:
            require(match["word"].startswith(match["prefix"]), "invalid_cref")
            notes.append("Vorlage: " + match["prefix"] + "-")
            return match["word"]
        notes.append(unescape(re.sub(r"''([^'\n]+)''", r"\1", match["note"])))
        return ""

    # The emended word is already in the transcription. Only a hyphenated source
    # reading in the unnamed footnote group was attested in the aggregate render.
    return re.sub(r"(?P<word>[^\W\d_]+)\{\{CRef\|\|''Vorlage:'' (?P<prefix>[^\W\d_]+)-\}\}"
                  r"|<ref>(?P<note>[^<>{}\[\]|\n]+)</ref>", note, text)


def fixed_page(text, title, printed, notes, rules):
    def rule(match):
        rules.append("linie")
        return "\n\n"

    def replace(fields):
        name, *args = fields
        key = name.casefold()
        if key in {"linecentersize", "right", "center"}:
            return alignment(key, args, title)
        if name == "Seite" and len(args) == 1 and re.fullmatch(r"[1-9]\d*", args[0]):
            printed.append((int(args[0]), None))
            return ""
        raise Rejected("unknown_or_invalid_template:" + name)

    require(not re.search(r"\{\{[^{}]*(?:\{\{|<ref)", text), "unexpected_template_nesting")
    require(not re.search(r"\w\{\{Seite\|[^{}]*\}\}\w", text), "misplaced_separator")
    text = re.sub(r"(?m)^[ \t]*\{\{[Ll]inie\}\}[ \t]*$", rule, strip_notes(text, notes))
    text = expand(text, replace)
    text = re.sub(r"('{2,3})([^'\n]+)\1", r"\2", text)
    require(not re.search(r"''|[<>{}\[\]|]|&(?:#\w+|[a-z]+);", text, re.I), "unhandled_body_markup")
    require(text.strip(), "empty_proofread_page")
    return text.strip()


def check_render(html, body, printed, notes, rules):
    scope = render_scope(html, lambda e: e.tag == "div" and any(
        not isinstance(c, str) and c.has_class("PageNumber") for c in e.children))
    markers = list(scope.find(lambda e: e.has_class("PageNumber")))
    require(len(markers) == len(printed), "render_page_order")
    for marker, (number, title) in zip(markers, printed):
        links = list(marker.find(lambda e: e.tag == "a"))
        require(marker.attrs.get("id") == f"Seite_{number}" and marker.text() == f"[{number}]" and
                [(a.attrs.get("title"), a.has_class("prp-pagequality-4")) for a in links]
                == ([(title, True)] if title else []), "render_page_order")

    references = list(scope.find(lambda e: e.has_class("reference-text")))
    require([" ".join(e.text().split()) for e in references] == [" ".join(n.split()) for n in notes],
            "render_note_mismatch")
    citations, seen_rules = [], []

    def omit(node):
        if node.has_class("PageNumber"):
            return True
        if node.tag == "sup" and node.has_class("reference"):
            citations.append(node.text())
            return True
        if node.tag == "ol" and node.has_class("references"):
            items = [c for c in node.children if not isinstance(c, str)]
            require(notes and all(not c.strip() for c in node.children if isinstance(c, str))
                    and all(c.tag == "li" for c in items)
                    and list(node.find(lambda e: e.has_class("reference-text"))) == references
                    and [c.text().split() for c in items] == [["↑", *n.split()] for n in notes],
                    "unexpected_notes")
            return True
        if node.tag == "h2" and notes and node.text() == "Anmerkungen (Wikisource)":
            return True
        if node.tag == "span" and node.attrs.get("style") == "display:none;" and not node.children:
            seen_rules.append("przu")
            return True
        if node.tag == "hr":
            style = node.attrs.get("style", "")
            if notes and style == "width:25%":
                return True
            require(style.startswith("width:5em;"), "unexpected_rule")
            seen_rules.append("linie")
        return False

    compare_render(scope, body, omit)
    require(citations == [f"[{i+1}]" for i in range(len(notes))], "render_note_mismatch")
    require(rules == seen_rules, "render_separator_mismatch")


def extract_fixed(root, index, pages, manifest, rendered):
    title = manifest["root"]["title"]
    refs, heading = fixed_references(root, index, title)
    titles = ["Seite:" + name.replace("_", " ") for _, name, _ in refs]
    require(titles == [p["title"] for p in manifest["pages"]], "reference_order")
    printed, notes, rules, pieces = [], [], [], []
    for i, ((number, _, label), (raw, quality)) in enumerate(zip(refs, pages, strict=True)):
        require(quality == 4 and re.match(r'\s*<noinclude>\s*<pagequality\s+level="4"', raw), "proofread_level")
        text = without_metadata(raw)
        if label:
            text = section(text, label)
        printed.append((int(number), titles[i]))
        # PRZU is an empty hidden span *after* a blank line. Its purpose is to
        # stop MediaWiki from trimming that paragraph break at the page boundary.
        boundary = BREAK.search(text)
        if boundary:
            require(i + 1 < len(refs), "terminal_przu")
            text = text[:boundary.start()]
        pieces.append(fixed_page(text, heading, printed, notes, rules))
        if boundary:
            rules.append("przu")
        pieces.append("\n\n" if boundary else " ")

    require(all(b[0] == a[0] + 1 for a, b in zip(printed, printed[1:])), "printed_page_order")
    body = normalized("".join(pieces))
    require(not re.search(r"(?<!\w)(?:[^\W\d_][ \t]+){3,}[^\W\d_](?!\w)", body), "split_letters")
    check_render(rendered["text"], body, printed, notes, rules)
    if text.rstrip().endswith(("{{center|*}}", "{{Center|*}}")):
        body = body.removesuffix("\n\n*\n") + "\n"
    return body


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
