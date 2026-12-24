"use strict";
(function () {
  var data = null, tab = "Home", source = "", query = "", limit = 60, loadedAt = 0;
  var store = {
    get: function (k, d) { try { var v = localStorage.getItem("feed." + k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } },
    set: function (k, v) { try { localStorage.setItem("feed." + k, JSON.stringify(v)); } catch (e) { /* private mode: nothing is remembered */ } }
  };
  var read = {};
  store.get("read", []).forEach(function (id) { read[id] = 1; });

  // "New" means collected since the previous visit. A visit ends after 30 minutes away.
  var HALF_HOUR = 1800000, since = store.get("since", 0), lastSeen = store.get("lastSeen", 0);
  function visit() {
    var now = Date.now();
    if (lastSeen && now - lastSeen > HALF_HOUR) { since = lastSeen; store.set("since", since); }
    lastSeen = now; store.set("lastSeen", now);
  }

  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }
  function time(s) { return new Date(s).getTime(); }
  function clock(d) { return new Date(d).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }); }
  function dayName(d) {
    var a = new Date(d), b = new Date(); a.setHours(0, 0, 0, 0); b.setHours(0, 0, 0, 0);
    var n = Math.round((b - a) / 86400000);
    return n <= 0 ? "Today" : n === 1 ? "Yesterday" : a.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" });
  }
  function ago(s) {
    var m = Math.max(0, Math.round((Date.now() - time(s)) / 60000));
    if (m < 60) return m < 2 ? "just now" : m + " min ago";
    if (m < 1440) return Math.round(m / 60) + " h ago";
    var d = Math.round(m / 1440);
    return d === 1 ? "yesterday" : d + " days ago";
  }
  function isNew(i) { return since > 0 && time(i.c || i.t) > since && !read[i.id]; }
  function fold(s) { return s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase(); }
  function safe(u) { return /^https?:\/\//i.test(u) ? u : "#"; }

  // How a source looks: its colour, the ink that reads on it, and its kind of type.
  var looks = {}, SPARE = ["#3D5A80", "#7B2D26", "#2F6F4E", "#6A4C93", "#9A6A00", "#37474F"], TYPES = { plain: 1, serif: 1, display: 1, narrow: 1, mono: 1 };
  function inkOn(hex) {
    var l = [1, 3, 5].map(function (n) { var v = parseInt(hex.substr(n, 2), 16) / 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
    var lum = 0.2126 * l[0] + 0.7152 * l[1] + 0.0722 * l[2];
    return 1.05 / (lum + 0.05) >= (lum + 0.05) / 0.058 ? "#FFFFFF" : "#14201D";
  }
  function learnLooks() {
    looks = {};
    data.health.forEach(function (h) {
      var sum = 0; for (var n = 0; n < h.s.length; n++) sum += h.s.charCodeAt(n);
      var c = /^#[0-9a-f]{6}$/i.test(h.color || "") ? h.color : SPARE[sum % SPARE.length];
      looks[h.s] = { c: c, i: inkOn(c), f: "f-" + (TYPES[h.type] ? h.type : "plain"), paid: h.paid };
    });
  }
  function lookOf(name) { return looks[name] || { c: "#56645F", i: "#FFFFFF", f: "f-plain" }; }
  function tint(n, name) { var l = lookOf(name); n.style.setProperty("--c", l.c); n.style.setProperty("--i", l.i); return n; }
  function plate(name, own) { return tint(el("span", "plate " + lookOf(name).f + (own ? " own" : ""), name), name); }

  function markRead(i) {
    read[i.id] = 1;
    store.set("read", Object.keys(read).slice(-3000));
    document.querySelectorAll('[data-id="' + i.id + '"]').forEach(function (n) { n.classList.add("read"); n.classList.remove("new"); });
    drawTabs();
  }
  /* One story. o: tag, cls, no (rank), others (more sources with the same story), text, why, eager */
  function story(i, o) {
    var big = o.cls === "lead" || o.cls === "feature", p = big && i.z ? "" : i.p;   // a small picture is not blown up
    var li = el(o.tag || "li", "story " + o.cls + (p ? " pic" : " nopic") + (read[i.id] ? " read" : isNew(i) ? " new" : ""));
    li.dataset.id = i.id; tint(li, i.s);
    var a = el("a"); a.href = safe(i.u); a.target = "_blank"; a.rel = "noopener noreferrer";
    if (p) {
      var shot = el("div", "shot"), img = el("img");
      img.alt = ""; img.decoding = "async"; img.referrerPolicy = "no-referrer";
      if (!o.eager) img.loading = "lazy";
      img.addEventListener("error", function () { shot.remove(); li.classList.remove("pic"); li.classList.add("nopic"); });
      img.src = p; shot.appendChild(img); a.appendChild(shot);
    }
    var body = el("div", "body"), plates = el("div", "plates"), others = o.others || [];
    if (o.no) plates.appendChild(el("span", "no", o.no));
    plates.appendChild(plate(i.s, true));
    body.appendChild(plates);
    body.appendChild(el("div", "t " + lookOf(i.s).f, i.h));
    if (o.text && i.x) body.appendChild(el("div", "x", i.x));
    body.appendChild(el("div", "m", [i.by, ago(i.t), lookOf(i.s).paid ? "subscription" : "", o.why].filter(Boolean).join(", ")));
    if (others.length) body.appendChild(el("div", "m also", "Also in " + listNames(others)));
    a.appendChild(body);
    a.addEventListener("click", function () { markRead(i); });
    li.appendChild(a);
    return li;
  }
  function listNames(a) {
    if (a.length > 3) return a.slice(0, 2).join(", ") + " and " + (a.length - 2) + " more";
    return a.length < 2 ? a.join("") : a.slice(0, -1).join(", ") + " and " + a[a.length - 1];
  }

  function drawTabs() {
    var box = $("tabs"), at = box.scrollLeft;
    box.textContent = "";
    ["Home"].concat(data.folders).forEach(function (name) {
      var mine = data.items.filter(function (i) { return i.f === name; });
      if (name !== "Home" && !mine.length) return;
      var b = el("button", "tab", name), n = mine.filter(isNew).length;
      b.type = "button";
      if (n) { var c = el("b", "", n > 99 ? "99+" : n); c.setAttribute("aria-label", n + " new"); b.appendChild(c); }
      b.setAttribute("aria-current", String(tab === name && !query));
      b.addEventListener("click", function () { show(name); });
      box.appendChild(b);
    });
    box.scrollLeft = at;
  }
  function show(name) {
    tab = name; source = ""; query = ""; limit = 60; $("find").value = "";
    draw(); window.scrollTo(0, 0);
    var cur = document.querySelector('.tab[aria-current="true"]');
    if (cur && cur.scrollIntoView) cur.scrollIntoView({ block: "nearest", inline: "center" });
  }

  function drawHome(main) {
    var byId = {}, inTop = {};
    data.items.forEach(function (i) { byId[i.id] = i; });
    var top = el("section", "top"), ol = el("ol");
    top.appendChild(el("h2", "", "Top " + data.top.length));
    data.top.forEach(function (t, n) {
      var i = byId[t.id]; if (!i) return;
      t.same.forEach(function (id) { inTop[id] = 1; });
      var others = t.in.filter(function (s) { return s !== i.s && s !== i.by; });
      ol.appendChild(story(i, { cls: n ? "row" : "lead", no: n + 1, others: others, text: !n || !i.p, eager: n < 2, why: t.in.length < 2 && /^Topic/.test(t.why) ? t.why.replace(/^Topic you follow: /, "about ") : "" }));
    });
    top.appendChild(ol); main.appendChild(top);

    data.folders.forEach(function (f) {
      // The newest items, at most two from one source, so a busy site does not fill the folder.
      var per = {}, pick = [], all = data.items.filter(function (i) { return i.f === f; });
      all.forEach(function (i) {
        if (pick.length < 6 && !inTop[i.id] && (per[i.s] || 0) < 2) { per[i.s] = (per[i.s] || 0) + 1; pick.push(i); }
      });
      if (!pick.length) return;
      var s = el("section", "sec"), split = el("div", "split"), ul = el("ul");
      var big = pick.filter(function (i) { return i.p && !i.z; })[0];
      s.appendChild(el("h2", "", f));
      if (big) split.appendChild(story(big, { tag: "div", cls: "feature", text: true })); else split.className = "split flat";
      pick.forEach(function (i) { if (i !== big) ul.appendChild(story(i, { cls: "row" })); });
      split.appendChild(ul); s.appendChild(split);
      if (all.length > pick.length) {
        var b = el("button", "more", "Show all " + all.length + " in " + f);
        b.type = "button"; b.addEventListener("click", function () { show(f); });
        s.appendChild(b);
      }
      main.appendChild(s);
    });
  }

  function drawStream(main, items) {
    var box = el("div", "stream"), day = "", ul = null;
    // In a folder the newest story with a good picture opens the page.
    var big = query ? null : items.slice(0, 8).filter(function (i) { return i.p && !i.z; })[0];
    if (big) box.appendChild(story(big, { tag: "div", cls: "feature", text: true, eager: true }));
    items.slice(0, limit).forEach(function (i) {
      if (i === big) return;
      var d = dayName(i.t);
      if (d !== day) { day = d; box.appendChild(el("h3", "day", d)); ul = el("ul"); box.appendChild(ul); }
      ul.appendChild(story(i, { cls: "row", text: true }));
    });
    if (items.length > limit) {
      var b = el("button", "more", "Show older items"); b.type = "button";
      b.addEventListener("click", function () { limit += 60; draw(); });
      box.appendChild(b);
    }
    main.appendChild(box);
  }

  function draw() {
    if (!data) return;
    var main = $("main"); main.textContent = "";
    drawTabs();
    if (query) {
      var parts = fold(query).split(/\s+/).filter(Boolean);
      var hits = data.items.filter(function (i) { var t = fold(i.h + " " + i.s); return parts.every(function (p) { return t.indexOf(p) >= 0; }); });
      main.appendChild(el("h2", "", hits.length === 1 ? "1 headline found" : hits.length + " headlines found"));
      if (hits.length) drawStream(main, hits);
      else main.appendChild(el("p", "none", "Try fewer or shorter words. The page keeps the last few days of news and about a month of slower sources."));
      return;
    }
    if (tab === "Home") { drawHome(main); return; }
    var mine = data.items.filter(function (i) { return i.f === tab; }), names = [];
    mine.forEach(function (i) { if (names.indexOf(i.s) < 0) names.push(i.s); });
    names.sort(function (a, b) { return a.localeCompare(b); });
    if (names.length > 1) {
      var chips = el("div", "chips");
      ["All"].concat(names).forEach(function (n) {
        var c = el("button", "chip" + (n === "All" ? "" : " " + lookOf(n).f), n); c.type = "button";
        if (n !== "All") tint(c, n);
        c.setAttribute("aria-pressed", String((source || "All") === n));
        c.addEventListener("click", function () { source = n === "All" ? "" : n; limit = 60; draw(); });
        chips.appendChild(c);
      });
      main.appendChild(chips);
    }
    drawStream(main, source ? mine.filter(function (i) { return i.s === source; }) : mine);
  }

  function drawStatus() {
    var s = $("status"), age = Date.now() - time(data.made), n = data.items.filter(isNew).length;
    s.className = age > 6 * 3600000 ? "old" : "";
    if (age > 6 * 3600000) s.textContent = "Not updated since " + dayName(data.made).toLowerCase() + " " + clock(data.made);
    else s.textContent = "Updated " + clock(data.made) + (n ? ", " + n + " new since " + (dayName(since) === "Today" ? "" : dayName(since).toLowerCase() + " ") + clock(since) : "");
  }
  function drawFoot() {
    var foot = $("foot"), d = el("details"), bad = data.health.filter(function (h) { return !h.ok; }).length;
    foot.textContent = "";
    d.appendChild(el("summary", "", data.health.length - bad + " of " + data.health.length + " sources answered at the last update"));
    var ul = el("ul", "srcs");
    data.health.forEach(function (h) {
      var li = el("li"), a = el("a"); a.appendChild(plate(h.s));
      a.href = safe(h.u); a.target = "_blank"; a.rel = "noopener noreferrer";
      li.appendChild(a);
      if (!h.ok) { li.appendChild(document.createTextNode(" ")); li.appendChild(el("span", "bad", h.last ? "no answer since " + ago(h.last).replace(" ago", "") : "no answer")); }
      ul.appendChild(li);
    });
    d.appendChild(ul); foot.appendChild(d);
  }

  function load() {
    loadedAt = Date.now();
    return fetch("feed.json?" + Math.floor(loadedAt / 60000), { cache: "no-store" })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (d) {
        var changed = !data || d.made !== data.made;
        data = d; learnLooks(); visit(); drawStatus(); drawFoot();
        if (changed) draw(); else drawTabs();
      })
      .catch(function () {
        if (!data) { $("status").textContent = "The items did not load. Check the connection and reload the page."; loadedAt = 0; }
      });
  }
  $("find").addEventListener("input", function () { query = this.value.trim(); limit = 60; draw(); });
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "hidden") { lastSeen = Date.now(); store.set("lastSeen", lastSeen); }
    else if (Date.now() - loadedAt > 300000) load();
    else if (data) drawStatus();
  });
  setInterval(function () { if (document.visibilityState === "visible" && Date.now() - loadedAt > 900000) load(); }, 60000);
  load();
})();
