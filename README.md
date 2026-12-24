# My Feed

A small page of new items from a list of sites. GitHub runs `collect.py` twice an hour and publishes the `site` folder. Each run also starts the next one, because GitHub starts scheduled runs late or not at all in a new repository; this needs the wait timer of 30 minutes on the environment `pause` (Settings, Environments).
Nothing else is needed: no server, no paid service, no packages to update.

- **Add or remove a site, folder or topic:** edit `sources.json`. A new site needs only `name`, `folder` and `site`; the program looks for its feed by itself.
- **How a site looks:** `color` and `type` (plain, serif, display, narrow, mono) in `sources.json`. Pictures are loaded from the site itself: the one in its feed, or the one it names for link previews.
- **Which sites answer:** `SOURCES_STATUS.md`, saved once a day, and the bottom of the page.
- **Top 10:** stories that several sources report come first, then followed topics, then sources that write rarely. The rules are in `pick_top` in `collect.py`.
- **Test:** `python3 tests/test_collect.py`
