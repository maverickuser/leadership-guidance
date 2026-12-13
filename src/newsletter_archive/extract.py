"""Stage 3: turn a saved post page into clean, structured content.

Pure functions only: no files, no network.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urljoin

import trafilatura
from bs4 import BeautifulSoup, Tag
from bs4.element import NavigableString
from lxml import etree

from .errors import ExtractError
from .models import Extracted, Section
from .parsing import attr, parse_xml
from .search.text import squash

log = logging.getLogger("newsletter_archive.extract")

BODY_SELECTORS = ("article.gh-article section.gh-content", "article.gh-article .gh-content")

REMOVE_SELECTORS = ", ".join(
    [
        "img",
        "picture",
        "figure",
        "figcaption",
        "svg",
        "video",
        "audio",
        "iframe",
        "object",
        "embed",
        "script",
        "style",
        "noscript",
        "form",
        "button",
        "input",
        ".gh-post-upgrade-cta",
        "[data-portal]",
        "[data-members-form]",
        ".kg-image-card",
        ".kg-gallery-card",
        ".kg-embed-card",
        ".kg-video-card",
        ".kg-audio-card",
        ".kg-file-card",
        ".kg-bookmark-card",
        ".kg-signup-card",
        ".kg-cta-card",
        ".kg-button-card",
        ".kg-product-card",
        ".kg-header-card",
        '[class*="share"]',
        '[class*="subscribe"]',
        '[class*="related"]',
        '[class*="comment"]',
        ".gh-comments",
        "#ghost-comments-root",
    ]
)

# The standard intro at the top of almost every post. Matched on exact openings, so a
# post's own italic note (e.g. "I'm writing about something different today!") stays.
BOILERPLATE_PREFIXES = ("Welcome to my newsletter!", "Free members can read")

HEADING_RE = re.compile(r"^h([1-6])$")
BLOCK_TAGS = [
    "p",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "ul",
    "ol",
    "blockquote",
    "table",
    "pre",
    "div",
    "section",
]
ARTICLE_TYPES = {"Article", "BlogPosting", "NewsArticle"}
TRAFILATURA_MIN_RATIO = 0.8
SUMMARY_MAX_CHARS = 400


_squash = squash  # one whitespace rule for extraction, config prefixes and search


# -- body cleaning ---------------------------------------------------------


def find_body(soup: BeautifulSoup) -> Tag | None:
    for sel in BODY_SELECTORS:
        body = soup.select_one(sel)
        if body is not None:
            return body
    return None


def strip_boilerplate(body: Tag, extra_prefixes: tuple[str, ...] = ()) -> int:
    """Remove the standard intro paragraphs at the very top. Returns how many were removed.

    ``extra_prefixes`` come from the local config (``boilerplate_prefixes``), so a site's own
    wording never has to be in the code.
    """
    prefixes = BOILERPLATE_PREFIXES + extra_prefixes
    removed = 0
    for el in [c for c in body.children if isinstance(c, Tag)]:
        if el.name == "p" and _squash(el.get_text(" ")).startswith(prefixes):
            el.decompose()
            removed += 1
        else:
            break
    return removed


def clean_body(body: Tag, extra_prefixes: tuple[str, ...] = (), remove: str = REMOVE_SELECTORS) -> Tag:
    """Return a cleaned copy of the article body (the input is not modified).

    `remove` is the CSS selector list of clutter to drop; each platform passes its own."""
    copy = BeautifulSoup(str(body), "lxml").find(body.name)
    if not isinstance(copy, Tag):  # pragma: no cover - re-parsing a tag always finds it
        raise ExtractError("could not copy the article body")
    for el in copy.select(remove):
        el.decompose()
    for el in copy.find_all(True):
        for name in ("alt", "title"):
            el.attrs.pop(name, None)
    for el in copy.select("sup, a.footnote-anchor"):  # "energy<sup>1</sup>" is not the word "energy1"
        el.insert_before(" ")
    strip_boilerplate(copy, extra_prefixes)
    return copy


# -- sections --------------------------------------------------------------


class _SectionBuilder:
    def __init__(self) -> None:
        self.sections: list[tuple[str | None, int, list[str], list[str]]] = [(None, 0, [], [])]
        self._open: list[tuple[int, str]] = []  # the headings the next section sits under

    def heading(self, text: str, level: int) -> None:
        text = _squash(text)
        if text:
            while self._open and self._open[-1][0] >= level:
                self._open.pop()
            self.sections.append((text, level, [], [h for _, h in self._open]))
            self._open.append((level, text))

    def block(self, text: str) -> None:
        text = text.strip()
        if text:
            self.sections[-1][2].append(text)

    def build(self) -> list[Section]:
        """The sections that have text. A heading without any is dropped, but it stays in the
        ``parents`` of the sections under it."""
        return [Section(h, lvl, "\n\n".join(bl), parents) for h, lvl, bl, parents in self.sections if bl]


# Elements the page shows apart from the text around them, in trafilatura's XML and in HTML.
# Everything else is inline: bold, italics or a link inside a word must not split it.
BREAK_TAGS = frozenset(
    [
        *("lb", "list", "item", "quote", "row", "cell", "head"),
        *("br", "ul", "ol", "li", "blockquote", "tr", "td", "th", "table", "p", "div", "section"),
        *("dl", "dt", "dd", "details", "summary", "figure", "figcaption", "caption", "article"),
        *("aside", "header", "footer", "main", "nav", "address", "thead", "tbody", "tfoot"),
        *("h1", "h2", "h3", "h4", "h5", "h6", "pre", "hr"),
    ]
)


def _xml_parts(el: Any) -> Iterator[str]:
    """The text inside a trafilatura element in reading order, with a space around every break."""
    yield el.text or ""
    for child in el:
        apart = " " if child.tag in BREAK_TAGS else ""
        yield apart
        if isinstance(child.tag, str):  # not a comment
            yield from _xml_parts(child)
        yield apart
        yield child.tail or ""


def _html_parts(node: Tag) -> Iterator[str]:
    """The same for an HTML tag."""
    for child in node.children:
        if isinstance(child, Tag):
            apart = " " if child.name in BREAK_TAGS else ""
            yield apart
            yield from _html_parts(child)
            yield apart
        elif type(child) is NavigableString:  # not a comment
            yield str(child)


def _xml_text(el: Any) -> str:
    return _squash("".join(_xml_parts(el)))


def _html_text(node: Tag) -> str:
    return _squash("".join(_html_parts(node)))


def _code_parts(el: Any) -> Iterator[str]:
    """A code block: its own spacing is kept, and a line break stays a line break."""
    yield el.text or ""
    for child in el:
        if child.tag == "lb":
            yield "\n"
        elif isinstance(child.tag, str):
            yield from _code_parts(child)
        yield child.tail or ""


def _html_code_parts(pre: Tag) -> Iterator[str]:
    """The same for an HTML tag."""
    for node in pre.descendants:
        if isinstance(node, Tag):
            yield "\n" if node.name == "br" else ""
        elif type(node) is NavigableString:  # not a comment
            yield str(node)


def sections_from_trafilatura(xml: str | None) -> list[Section] | None:
    if not xml:
        return None
    try:
        root = parse_xml(xml)
    except etree.XMLSyntaxError:
        return None
    main = root.find("main")
    if main is None:
        return None
    b = _SectionBuilder()
    for el in main:
        tag = el.tag if isinstance(el.tag, str) else ""
        if tag == "head":
            m = re.match(r"h([1-6])", el.get("rend", ""))
            b.heading(_xml_text(el), int(m.group(1)) if m else 2)
        elif tag == "list":
            b.block("\n".join(f"- {_xml_text(item)}" for item in el.findall("item") if _xml_text(item)))
        elif tag == "table":
            rows = [" | ".join(_xml_text(c) for c in row.findall("cell")) for row in el.findall("row")]
            b.block("\n".join(r for r in rows if r.strip(" |")))
        elif tag == "code":
            b.block("".join(_code_parts(el)))
        elif tag:
            b.block(_xml_text(el))
    return b.build()


def sections_from_soup(body: Tag) -> list[Section]:
    """Fallback: walk the cleaned body directly."""
    b = _SectionBuilder()

    def walk(node: Tag) -> None:
        for child in node.children:
            if isinstance(child, NavigableString):
                if child.strip():
                    b.block(_squash(child))
                continue
            if not isinstance(child, Tag):
                continue
            m = HEADING_RE.match(child.name)
            if m:
                b.heading(_html_text(child), int(m.group(1)))
            elif child.name in ("ul", "ol"):
                items = [_html_text(li) for li in child.find_all("li", recursive=False)]
                b.block("\n".join(f"- {i}" for i in items if i))
            elif child.name == "table":
                rows = [
                    " | ".join(_html_text(c) for c in tr.find_all(["th", "td"]))
                    for tr in child.find_all("tr")
                ]
                b.block("\n".join(r for r in rows if r.strip(" |")))
            elif child.name == "pre":
                b.block("".join(_html_code_parts(child)))
            elif child.name in ("p", "blockquote"):
                b.block(_html_text(child))
            elif child.find(BLOCK_TAGS):
                walk(child)
            else:
                b.block(_html_text(child))

    walk(body)
    return b.build()


def _word_count(sections: list[Section]) -> int:
    return sum(len(s.text.split()) + len((s.heading or "").split()) for s in sections)


def _trafilatura_xml(html: str) -> str | None:
    return trafilatura.extract(
        html,
        output_format="xml",
        include_comments=False,
        include_images=False,
        include_tables=True,
        include_links=False,
        include_formatting=False,
        favor_recall=True,
        deduplicate=False,
    )


def build_sections(cleaned: Tag, label: str = "") -> list[Section]:
    """trafilatura first; fall back to the soup walker if it lost headings or words."""
    ref_words = len(cleaned.get_text(" ").split())
    soup_has_headings = cleaned.find(["h2", "h3", "h4", "h5", "h6"]) is not None
    sections = sections_from_trafilatura(
        _trafilatura_xml(f"<html><body><article>{cleaned}</article></body></html>")
    )
    reason = None
    if sections is None:
        reason = "no output"
    elif ref_words and _word_count(sections) < TRAFILATURA_MIN_RATIO * ref_words:
        reason = f"kept {_word_count(sections)} of {ref_words} words"
    elif soup_has_headings and not any(s.heading for s in sections):
        reason = "lost the headings"
    if reason:
        log.warning("%s: trafilatura %s; using the plain HTML walker", label or "post", reason)
        return sections_from_soup(cleaned)
    assert sections is not None
    return sections


# -- links -----------------------------------------------------------------


def extract_links(cleaned: Tag, page_url: str) -> list[dict[str, str]]:
    base = page_url if page_url.endswith("/") else page_url + "/"
    out: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for a in cleaned.find_all("a", href=True):
        href = (attr(a, "href") or "").strip()
        if not href or href.startswith(("#", "mailto:", "javascript:", "tel:")):
            continue
        url = urljoin(base, href)
        if not url.startswith(("http://", "https://")):
            continue
        text = _squash(a.get_text(" "))
        if not text or (text, url) in seen:
            continue
        seen.add((text, url))
        out.append({"text": text, "url": url})
    return out


# -- metadata --------------------------------------------------------------


def _meta(soup: BeautifulSoup, *, prop: str | None = None, name: str | None = None) -> str | None:
    key, wanted = ("property", prop) if prop else ("name", name)
    value = attr(soup.find("meta", attrs={key: wanted or ""}), "content")
    return _squash(value) if value and value.strip() else None


def _json_ld_article(soup: BeautifulSoup) -> dict[str, Any]:
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or script.get_text() or "")
        except (json.JSONDecodeError, TypeError):
            continue
        candidates = (
            data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        )
        for item in candidates:
            if not isinstance(item, dict):
                continue
            types = item.get("@type")
            types = set(types) if isinstance(types, list) else {types}
            if types & ARTICLE_TYPES:
                return item
    return {}


def _ld_author(ld: dict[str, Any]) -> str | None:
    author = ld.get("author")
    items = author if isinstance(author, list) else [author]
    names = []
    for a in items:
        if isinstance(a, dict) and a.get("name"):
            names.append(_squash(str(a["name"])))
        elif isinstance(a, str) and a.strip():
            names.append(_squash(a))
    return ", ".join(names) or None


def _text_of(soup: BeautifulSoup, selector: str) -> str | None:
    el = soup.select_one(selector)
    text = _squash(el.get_text(" ")) if el else ""
    return text or None


def to_iso_date(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip()
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        m = re.match(r"^(\d{4}-\d{2}-\d{2})", value)
        return m.group(1) if m else None
    if dt.tzinfo is None:
        return dt.date().isoformat()
    return dt.astimezone(UTC).date().isoformat()


def first_sentences(text: str, n: int = 2) -> str:
    flat = _squash(text)
    parts = re.split(r"(?<=[.!?])\s+", flat)
    summary = " ".join(parts[:n]).strip()
    if len(summary) > SUMMARY_MAX_CHARS:
        summary = summary[:SUMMARY_MAX_CHARS].rsplit(" ", 1)[0] + "…"
    return summary


def _strip_site_name(title: str, site_name: str | None) -> str:
    """Drop a trailing " - <site name>" from a <title> (the name comes from og:site_name)."""
    suffix = f" - {site_name}" if site_name else None
    if suffix and title.endswith(suffix):
        return title[: -len(suffix)].strip()
    return title


def extract_metadata(soup: BeautifulSoup, text: str) -> dict[str, Any]:
    ld = _json_ld_article(soup)
    title_tag = _squash(soup.title.get_text()) if soup.title else ""
    title = (
        _meta(soup, prop="og:title")
        or (_squash(str(ld["headline"])) if ld.get("headline") else None)
        or _text_of(soup, "h1.gh-article-title")
        or _text_of(soup, "h1")
        or (_strip_site_name(title_tag, _meta(soup, prop="og:site_name")) or None)
    )
    if not title:
        raise ExtractError("no title found")

    author = (
        _ld_author(ld)
        or _meta(soup, name="author")
        or _text_of(soup, ".gh-article-author-name")
        or _text_of(soup, "[rel=author]")
    )
    if not author:
        log.warning("no author found; using 'Unknown'")
        author = "Unknown"

    date_el = soup.find("time", attrs={"datetime": True})
    published = (
        to_iso_date(_meta(soup, prop="article:published_time"))
        or to_iso_date(ld.get("datePublished") if isinstance(ld.get("datePublished"), str) else None)
        or to_iso_date(attr(date_el, "datetime"))
    )
    if not published:
        raise ExtractError("no published date found")

    summary = _meta(soup, name="description") or _meta(soup, prop="og:description") or first_sentences(text)
    return {
        "title": title,
        "subtitle": _text_of(soup, "p.gh-article-excerpt"),
        "author": author,
        "published_date": published,
        "summary": summary,
    }


# -- entry point -----------------------------------------------------------


def extract_post(html: str, page_url: str, boilerplate_prefixes: tuple[str, ...] = ()) -> Extracted:
    """Turn one signed-in post page into clean sections, links and metadata.

    Raises:
        ExtractError: no article body or no usable publish date.
    """
    soup = BeautifulSoup(html, "lxml")
    body = find_body(soup)
    paywalled = False
    if body is not None:
        paywalled = body.select_one(".gh-post-upgrade-cta") is not None
        cleaned = clean_body(body, boilerplate_prefixes)
        sections = build_sections(cleaned, page_url)
        links = extract_links(cleaned, page_url)
    else:
        log.warning("%s: no .gh-content found; extracting from the whole page", page_url)
        found = sections_from_trafilatura(_trafilatura_xml(html))
        if not found:
            raise ExtractError("no article body found")
        sections, links = found, []

    text = "\n\n".join(s.text for s in sections)
    meta = extract_metadata(soup, text)
    return Extracted(
        title=meta["title"],
        subtitle=meta["subtitle"],
        author=meta["author"],
        published_date=meta["published_date"],
        summary=meta["summary"],
        sections=sections,
        text=text,
        links=links,
        word_count=len(text.split()),
        paywalled=paywalled,
    )
