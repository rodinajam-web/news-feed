import datetime as dt, json, os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import collect as c

SRC = {"name": "A", "folder": "News", "site": "https://a.example/"}


def rss(items):
    return ("<?xml version='1.0'?><rss><channel>" + "".join(items) + "</channel></rss>").encode()


def item(sid, title, hours=1, **kw):
    t = c.stamp(c.NOW - dt.timedelta(hours=hours))
    return dict({"id": f"{sid}{title}"[:40], "s": sid, "f": "News", "h": title, "u": f"https://{sid}.example/{hash(title)}", "t": t, "x": "", "by": ""}, **kw)


class Parse(unittest.TestCase):
    def test_rss_atom_rdf_json(self):
        r = c.parse_feed(rss(["<item><title>One &amp; two</title><link>/x?utm_source=q&amp;id=3</link><pubDate>Wed, 23 Dec 2026 10:00:00 GMT</pubDate><description>&lt;p&gt;Hi &lt;b&gt;you&lt;/b&gt;&lt;/p&gt;</description></item>"]), None, "https://a.example/feed")
        self.assertEqual((r[0]["title"], r[0]["url"], r[0]["text"]), ("One & two", "https://a.example/x?utm_source=q&id=3", "Hi you"))
        self.assertEqual(c.clean_url(r[0]["url"]), "https://a.example/x?id=3")
        a = c.parse_feed(b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title type="html">T</title><link rel="self" href="s"/><link href="https://b.example/1"/><updated>2026-12-23T10:00:00Z</updated></entry></feed>', None, "https://b.example/")
        self.assertEqual((a[0]["url"], a[0]["date"].hour), ("https://b.example/1", 10))
        j = c.parse_feed(b'{"items":[{"url":"https://c.example/1","title":"J","date_published":"2026-12-23T10:00:00+01:00"}]}', None, "https://c.example/")
        self.assertEqual(j[0]["date"].hour, 9)

    def test_broken_and_hostile(self):
        r = c.parse_feed(b"<rss><channel><item><title>A & B\x03 &nbsp;</title><link>https://a.example/1</link></item></channel></rss>", None, "https://a.example/")
        self.assertEqual(r[0]["title"], "A & B")
        with self.assertRaises(ValueError):
            c.parse_feed(b"<!DOCTYPE x [<!ENTITY a 'b'>]><rss/>", None, "https://a.example/")
        with self.assertRaises(Exception):
            c.parse_feed(b"<html><body>no</body></html>", None, "https://a.example/")
        self.assertEqual(c.parse_feed(rss(["<item><title>x</title><link>javascript:alert(1)</link></item>"]), None, "https://a.example/"), [])

    def test_find_feeds_and_page(self):
        self.assertEqual(c.find_feeds(b'<link rel="alternate" type="application/rss+xml" href="/f.xml"><link type="application/rss+xml" href="/comments/feed">', None, "https://a.example/"), ["https://a.example/f.xml"])
        p = c.parse_page(b'<nav><h2>Menu thing</h2></nav><h2 id="dec">December 2026</h2><h2>Feedback</h2><h3><a href="/n">New model out</a></h3>', None, "https://a.example/log")
        self.assertEqual([i["url"] for i in p], ["https://a.example/log#dec", "https://a.example/n"])

    def test_links_page(self):
        page = b'<a href="/p/ai-report-card-is-out"><img alt="x"><span>Dec 23, 2026</span><h9>AI report card is out</h9><p>PLUS: many other things that are longer than the title</p></a><a href="/about">About us</a>'
        got = c.parse_links("/p/")(page, None, "https://a.example/")
        self.assertEqual([(i["title"], i["url"]) for i in got], [("AI report card is out", "https://a.example/p/ai-report-card-is-out")])

    def test_reason_names_the_real_cause(self):
        try:
            c.parse_feed(b"<html><p></html>", None, "https://a.example/")
        except Exception as e:
            self.assertNotIn("answered", c.why(e))


class Pictures(unittest.TestCase):
    def pic(self, inner):
        raw = f'<rss xmlns:media="http://search.yahoo.com/mrss/" xmlns:content="http://purl.org/rss/1.0/modules/content/" xmlns:itunes="i"><channel><item><title>T</title><link>https://a.example/1</link>{inner}</item></channel></rss>'
        i = c.parse_feed(raw.encode(), None, "https://a.example/")[0]
        return i["pic"], i["small"], i["text"]

    def test_picks_a_fitting_size(self):
        self.assertEqual(self.pic('<media:group><media:content url="https://p.example/2000.jpg" width="2000"/><media:content url="https://p.example/600.jpg" width="600"/></media:group><media:thumbnail url="https://p.example/t.jpg" width="140"/>')[:2], ("https://p.example/600.jpg", False))
        self.assertEqual(self.pic('<media:thumbnail url="https://p.example/240.jpg" width="240"/>')[:2], ("https://p.example/240.jpg", True))
        self.assertEqual(self.pic('<enclosure url="http://p.example/a.jpg" type="image/jpeg"/>')[0], "https://p.example/a.jpg")

    def test_picture_inside_the_text(self):
        got = self.pic('<description>&lt;img src="https://p.example/x.png?a=1&amp;amp;b=2"&gt; Hello there</description>')
        self.assertEqual((got[0], got[2]), ("https://p.example/x.png?a=1&b=2", "Hello there"))

    def test_leaves_out_what_is_no_picture(self):
        for x in ('<enclosure url="https://p.example/a.mp3" type="audio/mpeg"/>', '<itunes:image href="https://p.example/c.jpg"/>', "<image></image>",
                  '<description>&lt;img src="https://p.example/dot.gif" width="1"&gt;</description>', '<media:content url="https://p.example/site-logo.png" medium="image"/>', ""):
            self.assertIsNone(self.pic(x)[0], x)

    def test_link_preview_and_stand_ins(self):
        old = c.fetch
        c.fetch = lambda *a: (b'<meta content="/big.jpg?w=1&amp;h=2" property="og:image">', None, "https://a.example/1")
        try:
            self.assertEqual(c.preview_picture("https://a.example/1"), "https://a.example/big.jpg?w=1&h=2")
        finally:
            c.fetch = old
        items = [item("A", str(n), p="https://p.example/same.jpg") for n in range(3)] + [item("A", "x", p="https://p.example/own.jpg")]
        c.drop_repeated(items)
        self.assertEqual([i.get("p") for i in items], [None, None, None, "https://p.example/own.jpg"])

    def test_preview_is_looked_up_once(self):
        fresh = [{"title": "T", "url": "https://a.example/1", "date": c.NOW, "text": "", "by": "", "pic": None}]
        a, _ = c.merge(SRC, fresh, "feed", [], {})
        a[0].update(p="https://p.example/1.jpg", q=1)
        b, _ = c.merge(SRC, fresh, "feed", a, {})
        self.assertEqual((b[0]["p"], b[0]["q"]), ("https://p.example/1.jpg", 1))


    def test_encoded_address_is_opened_up(self):
        self.assertEqual(c.picture_url("https://a.com/wp-content%2Fuploads%2Fx.jpg?quality%3D90%26strip%3Dall", "https://a.com/"),
                         "https://a.com/wp-content/uploads/x.jpg?quality=90&strip=all")

    def test_spare_previews_go_to_items_without_picture(self):
        items = [dict(item("A", f"Story number {n}"), id=str(n), u=f"https://a.com/{n}", t=n, q=0) for n in range(20)]
        asked, real = [], c.preview_picture
        c.preview_picture = lambda u: asked.append(u) or "https://a.com/p.jpg"
        try:
            c.add_pictures(items, [], {"sources": [{"name": "A"}]})
        finally:
            c.preview_picture = real
        self.assertEqual(len(asked), 2 + 5)
        self.assertEqual(sum(bool(i.get("p")) for i in items), 7)
        self.assertTrue(items[19].get("p") and not items[0].get("p"))


class Merge(unittest.TestCase):
    def test_undated_heading_never_returns_as_new(self):
        fresh = [{"title": "Old heading", "url": "https://a.example/#1", "date": None, "text": "", "by": ""}]
        kept, seen = c.merge(SRC, fresh, "page", [], {})
        self.assertGreater(c.NOW - c.when(kept[0]["t"]), dt.timedelta(days=2))
        long_ago = {k: c.stamp(c.NOW - dt.timedelta(days=90)) for k in seen}
        kept, seen2 = c.merge(SRC, fresh, "page", [], long_ago)
        self.assertEqual(seen2, long_ago)
        self.assertEqual(kept[0]["t"], list(long_ago.values())[0])
        more = fresh + [{"title": "Brand new one", "url": "https://a.example/#2", "date": None, "text": "", "by": ""}]
        kept, _ = c.merge(SRC, more, "page", [], long_ago)
        self.assertEqual((kept[0]["h"], kept[0]["t"]), ("Brand new one", c.stamp(c.NOW)))

    def test_failed_source_keeps_items_and_second_run_is_same(self):
        fresh = [{"title": f"T{n}", "url": f"https://a.example/{n}", "date": c.NOW - dt.timedelta(hours=n), "text": "", "by": ""} for n in range(60)]
        a, _ = c.merge(SRC, fresh, "feed", [], {})
        self.assertEqual(len(a), c.TOP_HOURS + 1)
        self.assertEqual(c.merge(SRC, fresh, "feed", a, {})[0], a)
        self.assertEqual(c.merge(SRC, [], "", a, {})[0], a)


class Top(unittest.TestCase):
    def cfg(self, names, **extra):
        return {"topics": [{"name": "Claude", "words": ["claude"]}], "sources": [dict({"name": n, "folder": "News", "site": f"https://{n}.example/"}, **extra.get(n, {})) for n in names]}

    def test_story_in_several_sources_wins(self):
        items = [item("A", "Earthquake hits northern Chile, thousands evacuated"), item("B", "Thousands evacuated after earthquake in northern Chile", 3),
                 item("C", "Chile earthquake: thousands evacuated from northern towns", 2), item("D", "Bank raises rates"), item("E", "Claude gets a new feature")]
        items += [item("D", f"Filler story number {w}") for w in ("apple", "pear", "plum", "fig")]
        top = c.pick_top(items, self.cfg("ABCDE"))
        self.assertEqual(top[0]["in"], ["A", "B", "C"])
        self.assertEqual(top[0]["why"], "In 3 of your sources")
        self.assertEqual(top[1]["why"], "Topic you follow: Claude")

    def test_two_editions_of_one_site_count_once(self):
        items = [item("A", "Senate passes the budget bill tonight"), item("B", "Senate passes the budget bill tonight")]
        cfg = self.cfg("AB", A={"group": "x"}, B={"group": "x"})
        self.assertNotIn("2 of your", c.pick_top(items, cfg)[0]["why"])

    def test_google_entry_counts_as_its_paper(self):
        items = [item("A Europe", "Senate passes the budget bill tonight"), item("G", "Senate passes the budget bill tonight", by="A.com")]
        cfg = self.cfg(["A Europe", "G"], G={"group": "google", "curated": True})
        self.assertEqual(c.pick_top(items, cfg)[0]["in"], ["A Europe"])

    def test_big_story_beats_variety(self):
        items = [item(s, t) for t in ("Quake hits northern Chile coast towns", "Senate passes yearly budget bill tonight", "Rocket reaches lunar orbit after delay") for s in "ABC"]
        self.assertEqual([len(t["in"]) for t in c.pick_top(items, self.cfg("ABC"))[:3]], [3, 3, 3])

    def test_different_stories_stay_apart(self):
        items = [item("A", "Ukraine says Russia attacked power grid in Kharkiv"), item("B", "Russia and Ukraine hold talks in Geneva on prisoners")]
        self.assertEqual(len(c.group_stories(items)), 2)


class Run(unittest.TestCase):
    def test_every_configured_source_is_complete(self):
        cfg = json.load(open(os.path.join(c.ROOT, "sources.json"), encoding="utf-8"))
        names = [s["name"] for s in cfg["sources"]]
        self.assertEqual(len(names), len(set(names)))
        for s in cfg["sources"]:
            self.assertIn(s["folder"], cfg["folders"])
            self.assertTrue(s["site"].startswith("https://"))


if __name__ == "__main__":
    unittest.main()
