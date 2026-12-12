"""French ProofreadPage extraction with a transcription/render cross-check."""

from html import unescape
from html.parser import HTMLParser
import re

from extract import scan_range, section, template_names, templates, without_metadata
from mediawiki import require


class Element:
    def __init__(self, tag, attrs=()):
        self.tag = tag
        self.attrs = dict(attrs)
        self.children = []

    def find(self, predicate):
        for child in self.children:
            if isinstance(child, Element):
                if predicate(child):
                    yield child
                yield from child.find(predicate)

    def has_class(self, name):
        return name in self.attrs.get("class", "").split()

    def text(self):
        if self.has_class("ws-pagenum"):
            return ""
        return "".join(c if isinstance(c, str) else c.text() for c in self.children)


class RenderedPage(HTMLParser):
    void = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
            "meta", "param", "source", "track", "wbr"}

    def __init__(self, html):
        super().__init__()
        self.root = Element("")
        self.stack = [self.root]
        self.feed(html)
        self.close()
        require(len(self.stack) == 1, "unbalanced_render")

    def handle_starttag(self, tag, attrs):
        element = Element(tag, attrs)
        self.stack[-1].children.append(element)
        if tag not in self.void:
            self.stack.append(element)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].children.append(Element(tag, attrs))

    def handle_endtag(self, tag):
        require(self.stack[-1].tag == tag, "unbalanced_render")
        self.stack.pop()

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def extract(root, index, pages, manifest, rendered):
    require(rendered is not None, "missing_render")
    require(rendered["wikitext"] == root, "render_revision_mismatch")
    titles = [p["title"] for p in manifest["pages"]]
    template_names(without_metadata(root), set())
    attrs, _ = scan_range(root, "Page", index, titles)
    require(not attrs.get("fromsection") and not attrs.get("onlysection"), "unsupported_range")

    render = RenderedPage(rendered["text"]).root
    wrappers = list(render.find(lambda e: e.has_class("prp-pages-output")))
    require(len(wrappers) == 1, "missing_or_duplicate_render_scope")
    scope, = wrappers
    require(not any(scope.find(lambda e: e.tag in {"img", "script"} or
                               e.has_class("reference") or e.has_class("references"))), "unexpected_render_markup")
    markers = list(scope.find(lambda e: e.has_class("ws-pagenum")))
    require([m.attrs.get("title") for m in markers] == titles, "render_page_order")
    printed = [p.get("printed_page") for p in manifest["pages"]]
    if any(n is not None for n in printed):
        require([m.attrs.get("id") for m in markers] == [str(n) for n in printed], "printed_page_order")

    fragments = []
    for offset, (raw, quality) in enumerate(pages):
        require(quality in {3, 4}, "proofread_level")
        text = re.sub(r"<nowiki\s*/>", "", without_metadata(raw))
        if offset == len(pages) - 1 and attrs.get("tosection"):
            text = section(text, attrs["tosection"])
        require(not re.search(r"<[^>]+>|\[\[", text), "adjacent_work_or_markup")
        template_names(text, {"t2", "centré", "d", "sc", "astérisme", "séparateur"})
        if offset == 0:
            text = re.sub(r"^\s*\{\{T2[^\n]+\n\{\{Centré[^\n]+\n\{\{d\|[^\n]+\n+", "", text, count=1)
        if offset == len(pages) - 1:
            text = re.sub(r"\n\{\{d\|\{\{sc\|[^{}\n]+\}\}\.?\}\}"
                          r"(?:\n\{\{séparateur\|[^{}\n]+\}\})?\s*$", "", text, count=1)

        def replace(fields):
            require(fields == ["astérisme"] or fields == ["Astérisme"], "unexpected_body_template")
            return "⁂"

        fragments.append(templates(text, replace))

    blocks = []
    for child in scope.children:
        if isinstance(child, str):
            require(not child.strip(), "unexpected_render_text")
            continue
        require(child.tag in {"p", "div", "h2", "style", "hr"}, "unexpected_render_block")
        text = child.text().strip()
        if child.tag == "p" and text or child.tag == "div" and text == "⁂":
            blocks.append(text)

    stitched = unescape(" ".join(fragments))
    transcribed = [" ".join(t.split()) for t in re.split(r"\n\s*\n", stitched) if t.strip()]
    require(transcribed == [" ".join(t.split()) for t in blocks], "render_transcription_mismatch")
    return "\n\n".join(blocks) + "\n"
