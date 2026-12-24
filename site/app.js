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
  function paid(name) { return data.health.some(function (h) { return h.s === name && h.paid; }); }

  function link(i, meta, withText) {
    var a = el("a");
    a.href = safe(i.u); a.target = "_blank"; a.rel = "noopener noreferrer";
    a.appendChild(el("div", "t", i.h));
    if (withText && i.x) a.appendChild(el("div", "x", i.x));
    a.appendChild(el("div", "m", meta));
    a.addEventListener("click", function () {
      read[i.id] = 1;
      store.set("read", Object.keys(read).slice(-3000));
      document.querySelectorAll('[data-id="' + i.id + '"]').forEach(function (n) { n.classList.add("read"); n.classList.remove("new"); });
      drawTabs();
    });
    return a;
  }
  function row(i, withText) {
    var li = el("li", "item" + (read[i.id] ? " read" : isNew(i) ? " new" : ""));
    li.dataset.id = i.id;
    li.appendChild(link(i, i.s + (i.by ? " (" + i.by + ")" : "") + ", " + ago(i.t) + (paid(i.s) ? ", subscription" : ""), withText));
    return li;
  }
  function listNames(a) {
    if (a.length > 4) return a.slice(0, 3).join(", ") + " and " + (a.length - 3) + " more";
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
    var home = el("div", "home"), byId = {};
    data.items.forEach(function (i) { byId[i.id] = i; });
    var top = el("section", "top");
    top.appendChild(el("h2", "", "Top " + data.top.length));
    var ol = el("ol");
    data.top.forEach(function (t, n) {
      var i = byId[t.id]; if (!i) return;
      var li = el("li", read[i.id] ? "read" : ""); li.dataset.id = i.id;
      li.appendChild(el("span", "no", n + 1));
      li.appendChild(link(i, t.in.length > 1 ? "Reported by " + listNames(t.in) : (i.by || i.s) + ", " + ago(i.t) + ". " + t.why));
      ol.appendChild(li);
    });
    top.appendChild(ol); home.appendChild(top);

    var right = el("div"), inTop = {};
    data.top.forEach(function (t) { t.same.forEach(function (id) { inTop[id] = 1; }); });
    data.folders.forEach(function (f) {
      // The newest items, at most two from one source, so a busy site does not fill the folder.
      var per = {}, pick = [], all = data.items.filter(function (i) { return i.f === f; });
      all.forEach(function (i) {
        if (pick.length < 5 && !inTop[i.id] && (per[i.s] || 0) < 2) { per[i.s] = (per[i.s] || 0) + 1; pick.push(i); }
      });
      if (!pick.length) return;
      var s = el("section", "sec"), ul = el("ul");
      s.appendChild(el("h2", "", f));
      pick.forEach(function (i) { ul.appendChild(row(i)); });
      s.appendChild(ul);
      if (all.length > pick.length) {
        var b = el("button", "more", "Show all " + all.length + " in " + f);
        b.type = "button"; b.addEventListener("click", function () { show(f); });
        s.appendChild(b);
      }
      right.appendChild(s);
    });
    home.appendChild(right); main.appendChild(home);
  }

  function drawStream(main, items) {
    var box = el("div", "stream"), day = "", ul = null;
    items.slice(0, limit).forEach(function (i) {
      var d = dayName(i.t);
      if (d !== day) { day = d; box.appendChild(el("h3", "day", d)); ul = el("ul"); box.appendChild(ul); }
      ul.appendChild(row(i, true));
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
        var c = el("button", "chip", n); c.type = "button";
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
      var li = el("li"), a = el("a", "", h.s);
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
        data = d; visit(); drawStatus(); drawFoot();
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
