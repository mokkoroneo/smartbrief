"""Narrow wikitext and render checks for the pinned German and Russian editions."""

import re
from urllib.parse import unquote, urlsplit

from extract import templates
from extract_fr import RenderedPage
from mediawiki import Rejected, require


TEMPLATE_NAME = re.compile(r"([^{}|\n]+)(?=[|}])")


def expand(text, replace, nesting=()):
    """Validate parent/child pairs before any innermost substitution can hide a name."""
    stack = []
    for token in re.finditer(r"\{\{|\}\}", text):
        if token[0] == "}}":
            require(stack, "invalid_template_markup")
            stack.pop()
            continue
        name = TEMPLATE_NAME.match(text, token.end())
        require(name, "invalid_template_markup")
        key = name[1].strip().casefold()
        require(not stack or (stack[-1], key) in nesting, "unexpected_template_nesting")
        stack.append(key)
    require(not stack, "invalid_template_markup")
    return templates(text, replace)


def header(text, name, allowed, *, transform=None):
    """Consume one metadata template with one named argument per line."""
    first, _, rest = text.lstrip().partition("\n")
    require(first.strip() == "{{" + name, "missing_header:" + name)
    fields = {}
    while rest:
        line, _, rest = rest.partition("\n")
        line = line.strip()
        if line == "}}":
            return fields, rest.lstrip()
        if not line:
            continue
        key, sep, value = line[1:].partition("=")
        key, value = key.strip(), value.strip()
        require(line.startswith("|") and sep and key in allowed and key not in fields,
                "invalid_header_field:" + key)
        if transform:
            value = transform(key, value)
        # Pipes in a link label are not positional template parameters.
        plain = re.sub(r"\[\[[^\[\]{}<>|]+(?:\|[^\[\]{}<>|]+)?\]\]", "", value)
        plain = re.sub(r"\[https?://[^\[\]{}<>|]+\]", "", plain)
        require(not re.search(r"[<>{}\[\]|]", plain), "invalid_header_value:" + key)
        fields[key] = value
    raise Rejected("unterminated_header:" + name)


def render_scope(html, predicate):
    scopes = list(RenderedPage(html).root.find(predicate))
    require(len(scopes) == 1, "missing_or_duplicate_render_scope")
    return scopes[0]


def is_ornament(node, filename, pixels, width, height):
    """Inspect only saved markup. No linked resource is opened."""
    src = urlsplit(node.attrs.get("src", ""))
    return (node.tag == "img" and node.has_class("mw-file-element")
            and node.attrs.get("width") == str(width) and node.attrs.get("height") == str(height)
            and src.netloc == "thumb.wikimedia.org" and src.scheme in {"", "https"}
            and unquote(src.path).endswith(f"/{filename}/{pixels}px-{filename}.png"))


def normalized(text):
    """Normalize horizontal whitespace but preserve paragraphs and verse lines."""
    lines = [" ".join(line.split()) for line in text.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines).strip()) + "\n"


def compare_render(scope, body, omit, *, readings=None, extra_tags=()):
    def walk(node, verse=False):
        if readings and node in readings:
            return readings[node]
        if omit(node):
            return ""
        if node.tag == "br":
            return "\n"
        require(node.tag in {"div", "p", "span", "i", "b", "small", "h3", "hr"} or node.tag in extra_tags,
                "unexpected_render_markup:" + node.tag)
        require(not re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", node.attrs.get("style", ""), re.I)
                and "hidden" not in node.attrs and not node.has_class("reference")
                and not node.has_class("references"), "unexpected_hidden_or_note")
        verse = verse or node.has_class("poem")
        content = "".join(c.replace("\n", "" if verse else " ") if isinstance(c, str)
                          else walk(c, verse) for c in node.children)
        if node.tag in {"div", "p", "h3", "hr"}:
            return "\n\n" + content.strip() + "\n\n"
        return content

    require(normalized(walk(scope)) == normalized(body), "render_transcription_mismatch")
