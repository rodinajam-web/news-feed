#!/usr/bin/env python3
"""Collects new items from the sites in sources.json and writes site/feed.json.

Standard library only, so nothing has to be updated for it to keep running.
For each source it tries, in order: the listed feeds, the feed named on the
site's own page, the headings of a page (for sites with no feed), and a
Google News search limited to that site. The first one that returns items wins.
A source that fails keeps the items it had in the previous run.
"""
import concurrent.futures as cf
import datetime as dt
import email.utils
import hashlib
import html
import json
import math
import os
import re
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib

ROOT = os.path.dirname(os.path.abspath(__file__))
NOW = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
AGENT = "Mozilla/5.0 (compatible; PersonalFeedReader/1.0)"
MAX_BYTES = 6_000_000
KEEP_DAYS = {"News": 4, "CZ": 4, "Tech": 5, "Hockey": 5, "AI": 14, "MS": 21, "Read": 30}
KEEP_PER_SOURCE = 30     # older than TOP_HOURS; everything newer is kept, up to KEEP_NEWEST
KEEP_NEWEST = 100
KEEP_ALWAYS = 2          # a source that writes rarely still shows its newest items
TOP_HOURS = 36
TOP_COUNT = 10
MAX_PREVIEWS = 80


# ---------- fetching ----------

SEARCH_TURN = threading.Semaphore(1)     # Google News refuses many searches at once


def fetch(url, timeout=20, most=MAX_BYTES):
    if url.startswith("https://news.google.com/rss/search"):
        with SEARCH_TURN:
            time.sleep(1.5)
            return fetch_now(url, timeout, most)
    return fetch_now(url, timeout, most)


def fetch_now(url, timeout, most):
    req = urllib.request.Request(url, headers={
        "User-Agent": AGENT,
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, text/html;q=0.8, */*;q=0.5",
        "Accept-Encoding": "gzip, deflate",
        "Accept-Language": "en,cs;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(most + 1)
        if len(raw) > most:
            if most == MAX_BYTES:
                raise ValueError("answer too large")
            raw = raw[:most]                       # the start of the page is enough
        enc = (r.headers.get("Content-Encoding") or "").lower()
        if enc == "gzip":
            raw = zlib.decompressobj(31).decompress(raw, MAX_BYTES)
        elif enc == "deflate":
            try:
                raw = zlib.decompressobj().decompress(raw, MAX_BYTES)
            except zlib.error:
                raw = zlib.decompressobj(-15).decompress(raw, MAX_BYTES)
        return raw, r.headers.get_content_charset(), r.geturl()


# ---------- parsing ----------

def plain(text, limit=None):
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text or "")
    text = html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(text)))
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", "".join(c for c in text if c == "\n" or unicodedata.category(c) != "Cc" or c == "\t")).strip()
    if limit and len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(" ,.;:") + "..."
    return text


def parse_date(text):
    text = (text or "").strip()
    if not text:
        return None
    d = None
    try:
        d = email.utils.parsedate_to_datetime(text)
    except (ValueError, TypeError, IndexError):
        try:
            d = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    try:
        d = d.astimezone(dt.timezone.utc).replace(microsecond=0)
    except (OverflowError, ValueError):
        return None
    return min(d, NOW)


NOT_A_PICTURE = re.compile(r"(?i)\.(gif|svg|mp3|mp4|m4a|pdf)([?#]|$)|gravatar|feedburner|/avatar|pixel|spacer|emoji|logo|favicon|/icons?/|badge|doubleclick|share-?button")


def picture_url(url, base):
    """An https address of a picture, or None. Tracking dots, logos and icons are left out."""
    url = url and url.strip() and web_url(html.unescape(url), base)
    if not url or len(url) > 900 or NOT_A_PICTURE.search(url):
        return None
    if "/wp-content%2F" in url:                    # a feed that writes the whole address percent-encoded
        url = urllib.parse.unquote(url).replace(" ", "%20")
    return "https://" + url[7:] if url.startswith("http://") else url


def number(text):
    m = re.match(r"\s*(\d+)", text or "")
    return int(m[1]) if m else None


def feed_picture(node, base):
    """The picture that a feed offers with an item: (address, is it small)."""
    found = []
    for n in node.iter():
        name, url, kind = local(n.tag), n.get("url") or n.get("href"), (n.get("type") or "") + (n.get("medium") or "")
        if name in ("thumbnail", "enclosure", "content") and url or name == "link" and n.get("rel") == "enclosure":
            if name == "thumbnail" or "image" in kind or re.search(r"(?i)\.(jpe?g|png|webp|avif)([?#]|$)", url):
                found.append((picture_url(url, base), number(n.get("width"))))
        elif name == "image" and not found:
            found.append((picture_url(n.text if (n.text or "").strip() else n.findtext("url"), base), None))
    if not any(u for u, w in found):
        for n in node:
            if local(n.tag) in ("encoded", "content", "description", "summary"):
                for tag in re.findall(r"(?is)<img\b[^>]*>", "".join(n.itertext()))[:4]:
                    src = re.search(r"(?is)\bsrc\s*=\s*[\"']([^\"']+)", tag)
                    wide = re.search(r"(?i)\bwidth\s*=\s*[\"']?(\d+)", tag)
                    found.append((picture_url(src and src[1], base), number(wide and wide[1])))
    found = [(u, w) for u, w in found if u and not (w and w < 120)]
    if not found:
        return None, False
    enough = sorted((f for f in found if f[1] and f[1] >= 480), key=lambda f: f[1])
    known = sorted((f for f in found if f[1]), key=lambda f: -f[1])
    url, wide = (enough or [f for f in found if not f[1]] or known)[0]
    # Without a stated width, an address can still tell that it is a thumbnail.
    small = wide < 480 if wide else bool(re.search(r"(?i)thumb|small|maly|nahled|[-_/]\d{2,3}x\d{2,3}\b", url))
    return url, small


def preview_picture(url):
    """The picture a page names for its own link preview."""
    raw, cs, base = fetch(url, 12, 400_000)
    text = raw.decode(cs or "utf-8", "replace")
    for name in ("og:image:secure_url", "og:image", "twitter:image"):
        for tag in re.findall(r"(?is)<meta\b[^>]*>", text):
            if re.search(r"(?i)(property|name)\s*=\s*[\"']" + re.escape(name) + r"[\"']", tag):
                m = re.search(r"(?is)\bcontent\s*=\s*(\"[^\"]+\"|'[^']+')", tag)
                pic = m and picture_url(m[1][1:-1], base)
                if pic:
                    return pic
    return None


def web_url(url, base):
    url = urllib.parse.urljoin(base, (url or "").strip())
    return url if url.lower().startswith(("http://", "https://")) else None


def local(tag):
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def parse_feed(raw, charset, base):
    head = raw[:2000].lstrip().lower()
    if head.startswith(b"{"):
        return parse_json_feed(raw, base)
    if b"<!entity" in raw[:20000].lower():
        raise ValueError("feed with entity declarations refused")
    raw = raw.lstrip(b"\xef\xbb\xbf \t\r\n")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        text = raw.decode(charset or "utf-8", "replace")
        text = re.sub(r"^\s*<\?xml[^>]*\?>", "", text)
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
        text = re.sub(r"&(?!#\d+;|#x[0-9a-fA-F]+;|amp;|lt;|gt;|quot;|apos;)", "&amp;", text)
        root = ET.fromstring(text)
    if local(root.tag) not in ("rss", "rdf", "feed"):
        raise ValueError("not a feed")
    out = []
    for node in root.iter():
        if local(node.tag) not in ("item", "entry"):
            continue
        got = {}
        link = None
        for c in node:
            name = local(c.tag)
            if c.get("url") and name != "source":  # a picture or sound, not a text
                continue
            if name == "link":
                href = c.get("href")
                if href:
                    if c.get("rel", "alternate") == "alternate" and not link:
                        link = href
                elif (c.text or "").strip():
                    link = link or c.text
            elif name not in got:
                got[name] = "".join(c.itertext()) if name in ("title", "summary", "description", "content", "encoded") else (c.text or "")
        if not link and web_url(got.get("guid"), "x:"):
            link = got["guid"]
        title = plain(got.get("title"))
        link = web_url(link, base)
        if not title or not link:
            continue
        pic, small = feed_picture(node, base)
        out.append({
            "pic": pic, "small": small,
            "title": title,
            "url": link,
            "date": parse_date(got.get("pubdate") or got.get("published") or got.get("date") or got.get("updated")),
            "text": plain(got.get("description") or got.get("summary") or got.get("content") or got.get("encoded"), 180),
            "by": plain(got.get("source")),
        })
    return out


def parse_json_feed(raw, base):
    data = json.loads(raw.decode("utf-8-sig"))
    out = []
    for it in data.get("items") or []:
        link = web_url(it.get("url") or it.get("external_url"), base)
        title = plain(it.get("title"))
        if link and title:
            out.append({"title": title, "url": link, "date": parse_date(it.get("date_published")),
                        "text": plain(it.get("summary") or it.get("content_text") or it.get("content_html"), 180), "by": "",
                        "pic": picture_url(it.get("image") or it.get("banner_image"), base)})
    return out


def find_feeds(raw, charset, base):
    """Feed addresses that a site names in its own page."""
    text = raw.decode(charset or "utf-8", "replace")
    out = []
    for tag in re.findall(r"(?is)<link\b[^>]*>", text):
        if re.search(r"(?i)application/(rss|atom)\+xml", tag):
            m = re.search(r"(?i)href\s*=\s*[\"']?([^\"'\s>]+)", tag)
            url = m and web_url(html.unescape(m[1]), base)
            if url and "comments" not in url and url not in out:
                out.append(url)
    return out[:3]


GENERIC = {"on this page", "in this article", "feedback", "related content", "additional resources", "related information",
           "get started", "products", "resources", "company", "solutions", "learn more", "footer", "navigation", "contact sales",
           "notable changes", "help and support", "terms and policies", "share", "subscribe"}


def parse_page(raw, charset, base):
    """Headings of a page that has no feed; a heading not seen before is a new item."""
    text = raw.decode(charset or "utf-8", "replace")
    text = re.sub(r"(?is)<(script|style|nav|footer|header)\b.*?</\1>", " ", text)
    out = []
    seen = set()
    for m in re.finditer(r"(?is)<h([23])\b([^>]*)>(.*?)</h\1>", text):
        title = plain(m[3], 160)
        key = title.lower()
        if len(title) < 8 or key in seen or key in GENERIC:
            continue
        seen.add(key)
        link = re.search(r"(?i)<a\b[^>]*href\s*=\s*[\"']([^\"']+)", m[3])
        anchor = re.search(r"(?i)\bid\s*=\s*[\"']([^\"']+)", m[2])
        url = web_url(html.unescape(link[1]), base) if link else None
        if not url:
            url = base.split("#")[0] + ("#" + urllib.parse.quote(anchor[1]) if anchor else "")
        out.append({"title": title, "url": url, "date": None, "text": "", "by": ""})
    if len(out) < 2:
        raise ValueError("no headings found")
    return out[:15]


def parse_links(part):
    """For a page with neither feed nor headings: its links to articles, told by a part of their address."""
    def parser(raw, charset, base):
        text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", raw.decode(charset or "utf-8", "replace"))
        found = {}
        for m in re.finditer(r"(?is)<a\b[^>]*?href\s*=\s*[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", text):
            url = web_url(html.unescape(m[1]), base)
            if not url or part not in urllib.parse.urlsplit(url).path:
                continue
            slug = words(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1].replace("-", " "))
            # A card holds a title, a date and a teaser; the title is the piece that matches the address.
            for piece in re.split(r"<[^>]+>", m[2]):
                piece = plain(piece)
                fit = len(words(piece) & slug)
                if fit and fit > found.get(clean_url(url), (0,))[0]:
                    found[clean_url(url)] = (fit, piece)
        return [{"title": t, "url": u, "date": None, "text": "", "by": ""} for u, (fit, t) in found.items()][:15]
    return parser


def search_url(src):
    q = src.get("search")
    if q == "":
        return None
    if q is None:
        q = "site:" + urllib.parse.urlsplit(src["site"]).netloc.removeprefix("www.")
    loc = "hl=cs&gl=CZ&ceid=CZ:cs" if src.get("lang") == "cs" else "hl=en-US&gl=US&ceid=US:en"
    return "https://news.google.com/rss/search?q=" + urllib.parse.quote(q + " when:3d") + "&" + loc


def why(e):
    code = e.code if isinstance(e, urllib.error.HTTPError) else None
    return f"answered {code}" if code else (str(getattr(e, "reason", "")) or str(e) or type(e).__name__)[:80]


def read_source(src):
    """Returns (items, how, list of failed attempts)."""
    tried = []

    def attempt(url, parser):
        try:
            raw, cs, final = fetch(url)
            items = parser(raw, cs, final)
            if items:
                return items
            tried.append([url, "no items"])
        except Exception as e:                      # one bad site must never stop the others
            tried.append([url, why(e)])
        return None

    for url in src.get("feeds", []):
        got = attempt(url, parse_feed)
        if got:
            return got, "feed", tried
    if src.get("page"):
        got = attempt(src["page"], parse_links(src["links"]) if src.get("links") else parse_page)
        if got:
            return got, "page", tried
    named = attempt(src["site"], find_feeds) or []
    for url in named:
        if url not in src.get("feeds", []):
            got = attempt(url, parse_feed)
            if got:
                return got, "found feed " + url, tried
    url = search_url(src)
    if url:
        got = attempt(url, parse_feed)
        if got:
            return got, "Google News", tried
    return [], "", tried


# ---------- putting it together ----------

def clean_url(url):
    p = urllib.parse.urlsplit(url)
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True)
         if not re.match(r"(?i)(utm_|at_|fbclid|gclid|mc_|ref$|cmpid|smid|source$|srnd$)", k)]
    return urllib.parse.urlunsplit((p.scheme, p.netloc, p.path, urllib.parse.urlencode(q), p.fragment))


def key_of(url):
    p = urllib.parse.urlsplit(clean_url(url))
    return p.netloc.lower().removeprefix("www.") + p.path.rstrip("/") + ("?" + p.query if p.query else "") + ("#" + p.fragment if p.fragment else "")


def stamp(d):
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def when(s):
    return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)


def tidy_title(it, src, how):
    title = it["title"]
    by = it.get("by") or ""
    if (src.get("group") == "google" or how == "Google News") and " - " in title:
        title = title.rsplit(" - ", 1)[0]
    if src["name"] == "Techmeme":
        title = re.sub(r"\s*\([^()]*/[^()]*\)\s*$", "", title)
    return title.strip() or it["title"], by if src.get("group") == "google" else ""


def merge(src, fresh, how, old, first_seen):
    """New items plus the ones kept from the previous run, newest first.

    first_seen holds the time each undated item was first met. It is kept for as
    long as the site lists the item, or an old heading would come back as new.
    """
    known = {o["id"]: o for o in old}
    out = {}
    first_run = not old and not first_seen
    still_there = {}
    for n, it in enumerate(fresh):
        ident = hashlib.sha1((src["name"] + "|" + (key_of(it["url"]) if how != "page" else it["title"].lower())).encode()).hexdigest()[:12]
        if ident in out:
            continue
        prev = known.get(ident)
        date = it["date"]
        guessed = date is None
        if guessed:
            # No date given: the time it was first seen. On the very first run
            # nothing is known, so undated items are not presented as new.
            seen = first_seen.get(ident) or (prev and prev["t"])
            date = when(seen) if seen else (NOW - dt.timedelta(days=3, minutes=n) if first_run else NOW)
            still_there[ident] = stamp(date)
        title, by = tidy_title(it, src, how)
        if title.startswith("- "):              # a search result with no headline
            continue
        text = it["text"]
        if how == "Google News" or src.get("group") == "google" or src["name"] == "Hacker News" or text.lower()[:40] == title.lower()[:40]:
            text = ""
        out[ident] = {"id": ident, "s": src["name"], "f": src["folder"], "h": title, "u": clean_url(it["url"]), "t": stamp(date), "x": text, "by": by,
                      "c": prev.get("c", prev["t"]) if prev else stamp(NOW)}
        # p: the picture, z: it is small, q: the page was already asked for a better one.
        if it.get("pic"):
            out[ident].update({"p": it["pic"], "z": 1} if it.get("small") else {"p": it["pic"]})
        if prev and prev.get("q"):
            out[ident]["q"] = 1
            if prev.get("p") and not prev.get("z"):
                out[ident]["p"] = prev["p"]
                out[ident].pop("z", None)
    for ident, o in known.items():
        out.setdefault(ident, dict(o, f=src["folder"]))
    items = sorted(out.values(), key=lambda i: i["t"], reverse=True)[:KEEP_NEWEST]
    young = sum(NOW - when(i["t"]) <= dt.timedelta(hours=TOP_HOURS) for i in items)
    items = items[:max(young, KEEP_PER_SOURCE)]
    limit = NOW - dt.timedelta(days=KEEP_DAYS.get(src["folder"], 7))
    kept = [i for n, i in enumerate(items) if n < KEEP_ALWAYS or when(i["t"]) >= limit]
    return kept, (still_there if fresh else first_seen)


STOP = set("""the and for with from that this are was has have had not but you your its his her their they who what when why how
will can could would should may might after before over under into out off about more most than then new says say said amid against
during between been being all any one two first last year years day days week today just now here there where which while also
jak jsou byl byla bylo byli ale nebo pro pri pred podle proti jeho jeji jako ktery ktera ktere kteri uz jeste kdyz tak aby pod nad
bude budou ma maji lide rok let roku den dnes nova novy nove video foto""".split())


def words(title):
    t = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    t = re.sub(r"['`]s\b", "", t)
    return {w[:6] for w in re.findall(r"[a-z0-9]+", t) if (len(w) > 2 or w.isdigit()) and w not in STOP}


def group_stories(items):
    """Puts items about the same story together, by the rare words their titles share."""
    bags = [words(i["h"]) for i in items]
    df = {}
    for b in bags:
        for w in b:
            df[w] = df.get(w, 0) + 1
    n = max(len(items), 1)
    idf = {w: math.log(1 + n / c) for w, c in df.items()}
    weight = [sum(idf[w] ** 2 for w in b) ** 0.5 or 1 for b in bags]
    def alike(a, b):
        return sum(idf[w] ** 2 for w in bags[a] & bags[b]) / (weight[a] * weight[b])

    by_word = {}
    for i, bag in enumerate(bags):
        for w in bag:
            by_word.setdefault(w, []).append(i)
    shared = {}
    for w, where in by_word.items():
        for x, a in enumerate(where):
            for b in where[x + 1:]:
                shared[a, b] = shared.get((a, b), 0) + 1
    pairs = sorted(((alike(a, b), a, b) for (a, b), n_shared in shared.items() if n_shared >= 3), reverse=True)
    story_of = list(range(len(items)))
    members = {i: [i] for i in story_of}
    for sim, a, b in pairs:
        if sim < 0.33:
            break
        x, y = story_of[a], story_of[b]
        if x == y:
            continue
        # The two groups must be alike as a whole, or one story would run into the next.
        links = [alike(i, j) for i in members[x] for j in members[y]]
        if sum(links) / len(links) >= 0.27:
            for j in members[y]:
                story_of[j] = x
            members[x] += members.pop(y)
    return [[items[i] for i in s] for s in members.values()]


def add_pictures(items, top, cfg):
    """Looks up link previews: first for the items the front page shows, where the feed gave no good picture,
    then, with the calls that are left, for the newest items without any picture, a few for each source."""
    wanted, per = {}, {}
    same = {i for t in top for i in t["same"]}
    for i in sorted(items, key=lambda i: i["t"], reverse=True):
        n, m = per.get(i["f"], 0), per.get((i["f"], i["s"]), 0)
        front = n < 7 and m < 2
        if front:
            per[i["f"]], per[i["f"], i["s"]] = n + 1, m + 1
        if (front or i["id"] in same) and (not i.get("p") or i.get("z")) and not i.get("q") \
                and "news.google.com" not in i["u"]:
            wanted[i["id"]] = i

    paid, fill = {s["name"] for s in cfg["sources"] if s.get("paid")}, {}
    for i in sorted(items, key=lambda i: i["t"], reverse=True):
        if len(wanted) >= MAX_PREVIEWS:
            break
        if i["id"] not in wanted and not i.get("p") and not i.get("q") and i["s"] not in paid \
                and "news.google.com" not in i["u"] and fill.get(i["s"], 0) < 5:
            fill[i["s"]] = fill.get(i["s"], 0) + 1
            wanted[i["id"]] = i

    def look(i):
        try:
            pic = preview_picture(i["u"])
            if pic:
                i["p"] = pic
                i.pop("z", None)
        except Exception:                          # no picture is fine
            pass
        i["q"] = 1

    with cf.ThreadPoolExecutor(12) as pool:
        list(pool.map(look, list(wanted.values())[:MAX_PREVIEWS]))
    print(f"{min(len(wanted), MAX_PREVIEWS)} link previews read")


def drop_repeated(items):
    """A picture that one source gives to three or more stories is its logo or a stand-in."""
    count = {}
    for i in items:
        if i.get("p"):
            count[i["s"], i["p"]] = count.get((i["s"], i["p"]), 0) + 1
    for i in items:
        if i.get("p") and count[i["s"], i["p"]] >= 3:
            del i["p"]


def topic_of(text, topics):
    t = " " + re.sub(r"[^a-z0-9]+", " ", unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()) + " "
    for topic in topics:
        if any(" " + w + " " in t for w in topic["words"]):
            return topic["name"]
    return None


def pick_top(items, cfg):
    srcs = {s["name"]: s for s in cfg["sources"]}
    plain_name = lambda n: re.sub(r"(?i)\.com$|^the ", "", n).strip().lower()

    def outlet(i):
        """Who wrote it. A Google News entry counts as the paper it points to."""
        if i["by"]:
            by = plain_name(i["by"])
            for name in srcs:
                if by and (plain_name(name) + " ").startswith(by + " "):
                    return srcs[name].get("group") or name
            return i["by"]
        return srcs[i["s"]].get("group") or i["s"]

    recent = [i for i in items if NOW - when(i["t"]) <= dt.timedelta(hours=TOP_HOURS) and i["f"] != "Hockey"]
    per_week = {}
    for i in items:
        if NOW - when(i["t"]) <= dt.timedelta(days=7):
            per_week[i["s"]] = per_week.get(i["s"], 0) + 1
    ranked = []
    for story in group_stories(recent):
        outlets = {}
        for i in story:
            outlets.setdefault(outlet(i), i)
        # The version to open: a free one, from the site itself rather than a list of links.
        lead = min(story, key=lambda i: (bool(srcs[i["s"]].get("curated")), bool(srcs[i["s"]].get("paid")), not i.get("p") or bool(i.get("z")), -len(i["x"]), i["t"]))
        topic = topic_of(lead["h"], cfg["topics"])
        rare = per_week.get(lead["s"], 0) <= 3 and not srcs[lead["s"]].get("curated")
        age = min((NOW - when(i["t"])).total_seconds() / 3600 for i in story)
        n = len(outlets)
        score = 3 * (min(n, 6) - 1) + (2 if topic else 0) + (1.5 if rare else 0) \
            + (0.5 if any(srcs[i["s"]].get("curated") for i in story) else 0) - age / 12
        if n > 1:
            reason = f"In {n} of your sources"
        elif topic:
            reason = "Topic you follow: " + topic
        elif rare:
            reason = "A source that writes rarely"
        else:
            reason = "Among the newest"
        ranked.append((score, lead, sorted(outlets, key=str.lower), reason, story))
    ranked.sort(key=lambda r: (-r[0], r[1]["id"]))
    top, by_folder, by_source = [], {}, {}
    for limit_f, limit_s in ((3, 1), (4, 2), (10, 10)):
        for score, lead, names, reason, story in ranked:
            if len(top) == TOP_COUNT:
                break
            if any(t["id"] == lead["id"] for t in top):
                continue
            # Variety applies to the smaller items; a story in three or more sources always gets in.
            if len(names) < 3 and (by_folder.get(lead["f"], 0) >= limit_f or by_source.get(lead["s"], 0) >= limit_s):
                continue
            by_folder[lead["f"]] = by_folder.get(lead["f"], 0) + 1
            by_source[lead["s"]] = by_source.get(lead["s"], 0) + 1
            top.append({"id": lead["id"], "why": reason, "in": names, "same": [i["id"] for i in story], "score": round(score, 2)})
    return sorted(top, key=lambda t: -t["score"])


def drop_doubles(items):
    """The same article listed by two of the sources is shown once per folder."""
    seen, out = set(), []
    for i in sorted(items, key=lambda i: (i["t"], i["id"]), reverse=True):
        title = (i["f"], " ".join(sorted(words(i["h"]))) or i["h"])
        link = (i["f"], key_of(i["u"]))
        if title in seen or link in seen:
            continue
        seen.update((title, link))
        out.append(i)
    return out


def load_previous():
    where = os.environ.get("PREVIOUS", "")
    try:
        if where.startswith("http"):
            raw = fetch(where + "?" + str(int(NOW.timestamp())))[0]
        elif where:
            raw = open(where, "rb").read()
        else:
            return {}
        data = json.loads(raw)
        return data if isinstance(data.get("items"), list) else {}
    except Exception as e:
        print("No previous run read:", why(e))
        return {}


def main():
    with open(os.path.join(ROOT, "sources.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    prev = load_previous()
    old, old_health = {}, {h["s"]: h for h in prev.get("health", [])}
    for i in prev.get("items", []):
        old.setdefault(i["s"], []).append(i)

    with cf.ThreadPoolExecutor(12) as pool:
        results = list(pool.map(read_source, cfg["sources"]))

    items, health, good, undated = [], [], 0, {}
    for src, (fresh, how, tried) in zip(cfg["sources"], results):
        kept, seen = merge(src, fresh, how, old.get(src["name"], []), prev.get("undated", {}).get(src["name"], {}))
        if seen:
            undated[src["name"]] = seen
        items += kept
        good += bool(fresh)
        health.append({"s": src["name"], "f": src["folder"], "u": src["site"], "paid": bool(src.get("paid")),
                       "color": src.get("color"), "type": src.get("type"), "ok": bool(fresh), "how": how,
                       "n": len(kept), "last": stamp(NOW) if fresh else old_health.get(src["name"], {}).get("last"),
                       "tried": tried})
        print(f"{'ok  ' if fresh else 'FAIL'} {src['folder']:<7}{src['name']:<32}{len(fresh):>4}  {how}")
        for url, reason in tried:
            print(f"         {reason}: {url}")
    print(f"{good} of {len(results)} sources answered, {len(items)} items")
    if good < len(results) / 3:
        print("Too few sources answered; the page is left as it was.")
        return 1

    add_pictures(items, pick_top(items, cfg), cfg)
    drop_repeated(items)
    for s in cfg["sources"]:
        mine = [i for i in items if i["s"] == s["name"]]
        print(f"pictures {s['name']}: {sum(bool(i.get('p')) for i in mine)} of {len(mine)}, small {sum(bool(i.get('z')) for i in mine)}")
    shown = drop_doubles(items)
    top = pick_top(items, cfg)
    ids = {i["id"] for i in shown}
    shown += [i for i in items if i["id"] not in ids and any(i["id"] == t["id"] for t in top)]
    data = {"title": cfg["title"], "made": stamp(NOW), "folders": cfg["folders"], "top": top,
            "items": sorted(shown, key=lambda i: i["t"], reverse=True), "health": health, "undated": undated}
    out = os.path.join(ROOT, "site", "feed.json")
    with open(out + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(out + ".tmp", out)
    write_report(health, good)
    return 0


def write_report(health, good):
    lines = ["# Sources", "", f"Checked {NOW:%Y-%m-%d %H:%M} UTC: {good} of {len(health)} answered.", "",
             "| Folder | Source | State | Read from | Items |", "|---|---|---|---|---|"]
    for h in health:
        state = "ok" if h["ok"] else "no answer since " + (h["last"] or "the start")
        lines.append(f"| {h['f']} | {h['s']} | {state} | {h['how'] or '-'} | {h['n']} |")
    lines += ["", "## What did not answer", ""]
    lines += [f"- {h['s']}: {reason} ({url})" for h in health for url, reason in h["tried"]] or ["- nothing"]
    with open(os.path.join(ROOT, "SOURCES_STATUS.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    sys.exit(main())
