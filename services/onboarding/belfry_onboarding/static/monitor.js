// The console's Monitor (monitor.py). No library; talks only to this belfry (/monitor/stream,
// /monitor/people). Everything that comes from an event is untrusted: it is only ever put in
// the page as text (textContent), never as markup, and no link is built from it. Links come from
// the kinds table the server sends (fixed NIP / docs addresses).
(function () {
  "use strict";
  var root = document.getElementById("mon");
  var dataEl = document.getElementById("mon-data");
  if (!root || !dataEl) return;
  var D = JSON.parse(dataEl.textContent);
  var MAX = D.max || 500;
  var MAX_AUTHORS = 2000;
  var HEX = /^[0-9a-f]{64}$/;
  var COLORS = ["#1E8E3E", "#9A6B47", "#2E9E5B", "#7A5AF8", "#C2255C", "#5F6B7A", "#2B7BEB", "#D9480F", "#0B7285"];

  var $ = function (id) { return document.getElementById(id); };
  var store = new Map(); // id → event
  var evs = []; // newest first, at most MAX
  var frozen = null; // the list as it was when paused
  var newCount = 0;
  var kindCount = new Map(); // kind → {relay: n}
  var authors = new Map(); // pubkey → {n: {relay: n}, kinds: Map, last}
  var hour = {}; // relay → [created_at…] of the last hour
  var total = {}; // relay → n
  var people = new Map(); // pubkey → {name, who, known, npub}
  var want = new Set(), asked = new Set(), askTimer = null;
  var off = new Set(); // relays switched off
  var fAuthor = HEX.test(D.author || "") ? D.author : "";
  var fKind = /^\d{1,5}$/.test(D.kind || "") ? Number(D.kind) : null;
  var tab = ["events", "authors", "kinds"].indexOf(D.tab) >= 0 ? D.tab : "events";
  var search = "", paused = false, sel = null, tech = false, menu = "", menuQuery = "";
  var es = null, es2 = null, dirty = false;
  D.relays.forEach(function (r) { hour[r.id] = []; total[r.id] = 0; });

  // ── small helpers ──────────────────────────────────────────────────────────────────────
  function h(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function add(parent) {
    for (var i = 1; i < arguments.length; i++) if (arguments[i]) parent.appendChild(arguments[i]);
    return parent;
  }
  function ic(name) {
    var NS = "http://www.w3.org/2000/svg";
    var s = document.createElementNS(NS, "svg");
    s.setAttribute("class", "ic");
    s.setAttribute("viewBox", "0 0 24 24");
    s.setAttribute("aria-hidden", "true");
    var u = document.createElementNS(NS, "use");
    u.setAttribute("href", "#mi-" + name);
    s.appendChild(u);
    return s;
  }
  function num(n) { return Number(n).toLocaleString("en"); }
  function kinfo(k) { return D.kinds[String(k)] || D.unknown; }
  function relay(id) {
    for (var i = 0; i < D.relays.length; i++) if (D.relays[i].id === id) return D.relays[i];
    return D.relays[0];
  }
  function kindIcon(k, big) {
    var i = kinfo(k);
    var s = h("span", "ki k-" + i.color + (big ? " big" : ""));
    s.title = i.name + " · kind " + k;
    s.appendChild(ic(i.icon));
    return s;
  }
  function relayBadge(id) {
    var r = relay(id), pub = r.kind === "public";
    return add(h("span", "rbg " + (pub ? "pub" : "mem")), ic(pub ? "globe" : "lock"), document.createTextNode(r.badge));
  }
  function person(pk) { return people.get(pk) || null; }
  function oneTime(e) { return e.kind === 1059; }
  function nameOf(pk) { var p = person(pk); return p ? p.name : "Somebody"; }
  function known(pk) { var p = person(pk); return !!(p && p.known); }
  function whoOf(pk) { var p = person(pk); return p ? p.who : ""; }
  function first(name) { return String(name).split(" ")[0]; }
  function avatar(pk, size, plain) {
    var p = person(pk), a;
    if (plain || !p || !p.known) {
      a = add(h("span", "av idn"), h("i"), h("i"), h("i"), h("i"));
    } else if (p.who === "the belfry") {
      a = h("span", "av sq");
    } else {
      a = h("span", "av", (p.name || "?").trim().charAt(0).toUpperCase());
      var x = 0;
      for (var i = 0; i < 8; i++) x = (x * 31 + pk.charCodeAt(i)) >>> 0;
      a.style.background = COLORS[x % COLORS.length];
      a.style.fontSize = Math.round(size * 0.42) + "px";
    }
    a.style.width = a.style.height = size + "px";
    return a;
  }
  function tagOf(e, name) {
    for (var i = 0; i < e.tags.length; i++) if (e.tags[i][0] === name && e.tags[i].length > 1) return e.tags[i][1];
    return "";
  }
  function tagsOf(e, name) {
    var out = [];
    e.tags.forEach(function (t) { if (t[0] === name && t.length > 1 && out.indexOf(t[1]) < 0) out.push(t[1]); });
    return out;
  }
  function line(text, n) {
    var t = String(text || "").trim().split("\n")[0];
    return t.length > n ? t.slice(0, n - 1) + "…" : t;
  }
  function quote(text, n) { return "“" + line(text, n || 140) + "”"; }
  function hhmmss(ts) { return new Date(ts * 1000).toLocaleTimeString("en-GB"); }
  function sent(ts) {
    var d = new Date(ts * 1000), now = new Date();
    var day = d.toDateString() === now.toDateString() ? "Today"
      : d.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
    return day + " " + hhmmss(ts);
  }
  function target(e) {
    // the event this one is about: the marked reply, else the root, else its last e tag
    var es_ = e.tags.filter(function (t) { return t[0] === "e" && HEX.test(t[1] || ""); });
    if (!es_.length) return "";
    var m = es_.filter(function (t) { return t[3] === "reply"; })[0] || es_.filter(function (t) { return t[3] === "root"; })[0];
    return (m || es_[es_.length - 1])[1];
  }
  function ofWhom(e) {
    // "Ana's note": whose event, and what kind of event, this one is about
    var t = store.get(target(e));
    var ps = tagsOf(e, "p").filter(function (p) { return HEX.test(p); });
    var pk = t ? t.pubkey : ps[ps.length - 1];
    var k = t ? t.kind : Number(tagOf(e, "k"));
    var noun = D.kinds[String(k)] ? D.kinds[String(k)].noun : "event";
    if (pk && known(pk)) return first(nameOf(pk)) + "'s " + noun;
    return (/^[aeiou]/.test(noun) ? "an " : "a ") + noun;
  }
  function eventTime(e) {
    var s = tagOf(e, "start");
    if (/^\d{9,11}$/.test(s)) {
      return new Date(Number(s) * 1000).toLocaleString("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
    }
    if (/^\d{4}-\d{2}-\d{2}$/.test(s)) {
      return new Date(s + "T12:00:00").toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
    }
    return "";
  }

  // ── level 1: one plain line ────────────────────────────────────────────────────────────
  function say(e) {
    var i = kinfo(e.kind), c = e.content || "", ps;
    switch (e.kind) {
      case 1: case 2100: case 2103: return c.trim() ? quote(c) : i.did;
      case 9: return c.trim() ? "in a channel: " + quote(c) : i.did;
      case 1111: return c.trim() ? "replied: " + quote(c) : i.did;
      case 7: return "reacted " + quote(c || "+", 12) + " to " + ofWhom(e);
      case 6: return "reposted " + ofWhom(e);
      case 5:
        var n = e.tags.filter(function (t) { return t[0] === "e" || t[0] === "a"; }).length;
        return n ? "deleted " + n + " of their events" : i.did;
      case 1059:
        ps = tagsOf(e, "p");
        return ps.length && known(ps[0]) ? "an encrypted message for " + first(nameOf(ps[0])) : "an encrypted message";
      case 30023:
        return tagOf(e, "title") ? "published " + quote(tagOf(e, "title"), 80) : i.did;
      case 31922: case 31923:
        var title = tagOf(e, "title") || tagOf(e, "name");
        if (!title) return i.did;
        var w = eventTime(e);
        return quote(title, 80) + (w ? " · " + w : "");
      case 31925:
        var st = tagOf(e, "status");
        return st === "accepted" ? "is going to an event" : st === "declined" ? "is not going to an event"
          : st === "tentative" ? "might go to an event" : i.did;
      case 8551:
        ps = tagsOf(e, "p");
        return ps.length && known(ps[0]) ? "approved an app for " + nameOf(ps[0]) : i.did;
      default: return i.did;
    }
  }
  function did(e) {
    if (e.kind === 1059) return "an encrypted message";
    if (e.kind === 7) return "reacted to " + ofWhom(e);
    return kinfo(e.kind).did;
  }
  function shownName(e) { return oneTime(e) ? "One-time key" : nameOf(e.pubkey); }
  function shownWho(e) { return oneTime(e) ? "not a person" : whoOf(e.pubkey); }

  // ── what arrives ───────────────────────────────────────────────────────────────────────
  function bump(map, key, relayId) {
    var c = map.get(key);
    if (!c) { c = {}; map.set(key, c); }
    c[relayId] = (c[relayId] || 0) + 1;
  }
  function ask(pk) {
    if (!HEX.test(pk) || asked.has(pk)) return;
    asked.add(pk);
    want.add(pk);
    clearTimeout(askTimer);
    askTimer = setTimeout(sendAsk, 300);
  }
  function sendAsk() {
    var batch = Array.from(want).slice(0, 50);
    batch.forEach(function (k) { want.delete(k); });
    if (!batch.length) return;
    fetch("/monitor/people?p=" + batch.join(","), { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : {}; })
      .then(function (got) {
        Object.keys(got).forEach(function (k) { if (HEX.test(k)) people.set(k, got[k]); });
        redraw();
      })
      .catch(function () { // try again in a while: a name must not stay "Somebody" for a hiccup
        batch.forEach(function (k) { want.add(k); });
        clearTimeout(askTimer);
        askTimer = setTimeout(sendAsk, 5000);
      });
    if (want.size) askTimer = setTimeout(sendAsk, 300);
  }
  function valid(e) {
    return e && HEX.test(e.id || "") && HEX.test(e.pubkey || "") && Number.isInteger(e.kind) &&
      Number.isInteger(e.created_at) && Array.isArray(e.tags) && hour[e.relay] !== undefined;
  }
  function take(e, back) {
    if (!valid(e)) return;
    e.tags = e.tags.filter(function (t) { return Array.isArray(t) && t.length && t.every(function (v) { return typeof v === "string"; }); });
    var had = store.get(e.id);
    if (had) { if (!back && had.back) { had.back = false; count(had); } return; }
    e.back = !!back;
    store.set(e.id, e);
    var at = 0;
    while (at < evs.length && evs[at].created_at > e.created_at) at++;
    evs.splice(at, 0, e);
    while (evs.length > MAX) store.delete(evs.pop().id);
    if (!back) count(e);
    if (!oneTime(e)) ask(e.pubkey);
    tagsOf(e, "p").slice(0, 6).forEach(ask);
    if (paused && !back) newCount++;
    redraw();
  }
  function count(e) {
    total[e.relay]++;
    bump(kindCount, e.kind, e.relay);
    if (e.created_at >= Date.now() / 1000 - 3600) hour[e.relay].push(e.created_at);
    if (oneTime(e)) return; // a one-time key is nobody: not an author
    var a = authors.get(e.pubkey);
    if (!a) {
      if (authors.size >= MAX_AUTHORS) return;
      a = { n: {}, kinds: new Map(), last: 0 };
      authors.set(e.pubkey, a);
    }
    a.n[e.relay] = (a.n[e.relay] || 0) + 1;
    a.kinds.set(e.kind, (a.kinds.get(e.kind) || 0) + 1);
    if (e.created_at > a.last) a.last = e.created_at;
  }
  function takeCount(c) {
    // a kind that is never listed (monitor.py COUNT): one more of it, nothing else is known
    if (!c || !Number.isInteger(c.kind) || hour[c.relay] === undefined) return;
    total[c.relay]++;
    bump(kindCount, c.kind, c.relay);
    if (c.hour) hour[c.relay].push(Math.floor(Date.now() / 1000));
    redraw();
  }
  function connect() {
    es = new EventSource("/monitor/stream");
    es.onopen = function () { setState("live"); };
    es.onerror = function () { setState("wait"); };
    es.onmessage = function (m) { try { take(JSON.parse(m.data), false); } catch (x) { /* not ours */ } };
    es.addEventListener("count", function (m) { try { takeCount(JSON.parse(m.data)); } catch (x) { /* skip */ } });
  }
  function backfill() {
    // with a filter set, also ask for older events of that author / kind (not counted)
    if (es2) { es2.close(); es2 = null; }
    if (!fAuthor && fKind === null) return;
    var q = new URLSearchParams();
    if (fAuthor) q.set("author", fAuthor);
    if (fKind !== null) q.set("kind", String(fKind));
    es2 = new EventSource("/monitor/stream?" + q.toString());
    es2.onmessage = function (m) { try { take(JSON.parse(m.data), true); } catch (x) { /* skip */ } };
  }
  var conn = "wait";
  function setState(s) { conn = s; drawState(); }

  // ── drawing ────────────────────────────────────────────────────────────────────────────
  function redraw() {
    if (dirty) return;
    dirty = true;
    requestAnimationFrame(function () { dirty = false; draw(); });
  }
  function on(e) { return !off.has(e.relay); }
  function sumOn(c) {
    var n = 0;
    D.relays.forEach(function (r) { if (!off.has(r.id)) n += (c && c[r.id]) || 0; });
    return n;
  }
  function matches(e) {
    if (!on(e)) return false;
    if (fAuthor && e.pubkey !== fAuthor) return false;
    if (fKind !== null && e.kind !== fKind) return false;
    if (!fAuthor && fKind === null && e.back) return false;
    if (search) {
      var hay = (e.content || "") + " " + shownName(e) + " " + kinfo(e.kind).name;
      if (hay.toLowerCase().indexOf(search) < 0) return false;
    }
    return true;
  }
  function drawState() {
    var live = $("m-live"), st = $("m-state");
    live.className = "live" + (paused ? " pz" : conn === "live" ? "" : " wait");
    st.textContent = paused ? "Paused · " + num(newCount) + " new" : conn === "live" ? "Live" : "Reconnecting…";
    $("m-rlink").hidden = !paused;
    $("m-pause").textContent = paused ? "Resume" : "Pause";
    $("m-pause2").textContent = paused ? "Resume" : "Pause";
  }
  function draw() {
    var cutoff = Date.now() / 1000 - 3600;
    D.relays.forEach(function (r) {
      hour[r.id] = hour[r.id].filter(function (t) { return t >= cutoff; });
      var b = root.querySelector('[data-count="' + r.id + '"]');
      if (b) b.textContent = num(hour[r.id].length);
    });
    var all = 0, nk = 0, na = 0;
    D.relays.forEach(function (r) { if (!off.has(r.id)) all += total[r.id]; });
    kindCount.forEach(function (c) { if (sumOn(c)) nk++; });
    authors.forEach(function (a) { if (sumOn(a.n)) na++; });
    $("m-n-events").textContent = num(all);
    $("m-n-authors").textContent = num(na);
    $("m-n-kinds").textContent = num(nk);
    Array.prototype.forEach.call(root.querySelectorAll(".tabs button"), function (b) {
      b.setAttribute("aria-selected", b.dataset.tab === tab ? "true" : "false");
    });
    Array.prototype.forEach.call(root.querySelectorAll(".rc"), function (b) {
      var isOff = off.has(b.dataset.relay);
      b.classList.toggle("off", isOff);
      b.setAttribute("aria-pressed", isOff ? "false" : "true");
    });
    var fa = $("m-fauthor"), fk = $("m-fkind");
    fa.classList.toggle("set", !!fAuthor);
    fa.lastChild.textContent = fAuthor ? nameOf(fAuthor) : "All authors";
    fk.classList.toggle("set", fKind !== null);
    fk.lastChild.textContent = fKind !== null ? kinfo(fKind).name : "All kinds";
    var pubOnly = D.relays.some(function (r) { return r.kind === "public" && !off.has(r.id); }) &&
      !D.relays.some(function (r) { return r.kind !== "public" && !off.has(r.id); });
    $("m-note").hidden = !(pubOnly && tab === "events");
    $("m-fb").hidden = tab !== "events";
    $("m-stream").hidden = tab !== "events";
    $("m-table").hidden = tab === "events";
    if (tab === "events") drawStream(); else if (tab === "kinds") drawKinds(); else drawAuthors();
    drawDetail();
    drawState();
    if (menu) drawMenu();
  }
  function privateCount() {
    var n = 0;
    kindCount.forEach(function (c, k) {
      var i = kinfo(k);
      if (i.mode === "count" && i.noun === "message") n += sumOn(c);
    });
    return n;
  }
  function drawStream() {
    var box = $("m-stream");
    var list = (paused && frozen ? frozen : evs).filter(matches);
    box.textContent = "";
    box.classList.toggle("nar", !!sel && store.has(sel));
    if (paused && newCount) {
      var pill = add(h("button", "newpill wide-only"), ic("arrowup"), document.createTextNode(num(newCount) + " new event" + (newCount === 1 ? "" : "s")));
      pill.type = "button";
      pill.onclick = resume;
      box.appendChild(pill);
    }
    var priv = privateCount();
    if (priv && !fAuthor && fKind === null && !search) {
      var s = h("div", "sealed");
      var k = h("span", "ki k-purple");
      k.appendChild(ic("lock"));
      add(s, k, add(h("span"), document.createTextNode(num(priv) + " encrypted message" + (priv === 1 ? "" : "s")),
        h("small", "", "Only the people in each conversation can read them. They are counted here, never listed.")));
      box.appendChild(s);
    }
    if (!list.length) {
      var words = fKind !== null && kinfo(fKind).mode === "count" ? "Events of this kind are counted, never listed."
        : D.relays.every(function (r) { return off.has(r.id); }) ? "Every relay is switched off."
        : (fAuthor || fKind !== null || search) ? "Nothing matches." : "Waiting for the first events…";
      box.appendChild(h("div", "empty", words));
      return;
    }
    list.forEach(function (e) { box.appendChild(row(e)); });
  }
  function row(e) {
    var open = sel === e.id;
    var r = h("div", "ev" + (open ? " on" : ""));
    r.setAttribute("role", "button");
    r.tabIndex = 0;
    var pub = relay(e.relay).kind === "public";
    if (pub && !oneTime(e) && !known(e.pubkey)) r.classList.add("dim");
    var who = add(h("span", "who"), avatar(e.pubkey, 26, oneTime(e)),
      add(h("span"), document.createTextNode(shownName(e)), h("small", "", shownWho(e))));
    var ps = add(h("span", "ps"), h("b", "", shownName(e)), document.createTextNode(" " + did(e)));
    var ch = h("span", "pch");
    ch.appendChild(ic(open ? "up" : "down"));
    add(r, h("span", "tm", hhmmss(e.created_at)), kindIcon(e.kind), who, h("span", "what", say(e)), ps, ch, relayBadge(e.relay));
    if (open) {
      var det = h("button", "rlnk", "Details ›");
      det.type = "button";
      det.onclick = function (x) { x.stopPropagation(); root.classList.add("detail"); window.scrollTo(0, 0); };
      var i = kinfo(e.kind);
      add(r, add(h("div", "pexp"),
        h("div", "pq", e.hide ? hiddenWords(e) : (e.content || "").trim() ? quote(e.content, 280) : say(e)),
        add(h("div", "pft"), relayBadge(e.relay), h("span", "mut", i.name + " · kind " + e.kind), det)));
    }
    var pick = function () { sel = open ? null : e.id; tech = false; root.classList.remove("detail"); redraw(); };
    r.onclick = pick;
    r.onkeydown = function (x) { if (x.key === "Enter" || x.key === " ") { x.preventDefault(); pick(); } };
    return r;
  }
  function hiddenWords(e) {
    return e.hide === "unk" ? "Belfry doesn't know this kind. Its content is not shown here."
      : "Encrypted. Its content is never shown here.";
  }

  // ── levels 2 and 3: what it means, then the technical details ──────────────────────────
  function dt(dl, label) {
    var dd = h("dd");
    add(dl, h("dt", "", label), dd);
    return dd;
  }
  function copyButton(label, value) {
    var b = h("button", "cp", label);
    b.type = "button";
    b.onclick = function () {
      var done = function () {
        b.textContent = "Copied";
        b.classList.add("done");
        setTimeout(function () { b.textContent = label; b.classList.remove("done"); }, 1500);
      };
      var v = typeof value === "function" ? value() : value;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(v).then(done, function () {});
      } else {
        var t = h("textarea");
        t.value = v;
        document.body.appendChild(t);
        t.select();
        try { if (document.execCommand("copy")) done(); } catch (x) { /* no clipboard */ }
        t.remove();
      }
    };
    return b;
  }
  var ABOUT = { 7: "Reacts to", 6: "Reposts", 5: "Deletes", 1985: "Labels", 1010: "Edits", 2101: "About", 2103: "About" };
  var TAG_WORDS = {
    e: "another event", h: "its channel", d: "its name among its author's events", a: "another event, by its address",
    t: "a topic", k: "the kind it is about", alt: "a description for apps that don't know this kind",
    expiration: "when to forget it", subject: "a title", title: "a title", r: "a link", imeta: "an attached file",
    relay: "a relay", challenge: "the relay's question", start: "when it starts", end: "when it ends", status: "the answer",
  };
  function tagWords(e) {
    var seen = [], out = [];
    e.tags.forEach(function (t) {
      var n = t[0].slice(0, 20);
      if (seen.indexOf(n) >= 0 || seen.length >= 12) return;
      seen.push(n);
      if (n === "p") {
        var ps = tagsOf(e, "p").filter(known).slice(0, 3).map(function (p) { return first(nameOf(p)); });
        out.push("p = " + (ps.length ? ps.join(", ") : "a person"));
      } else if (n === "e" && (e.kind === 1 || e.kind === 1111 || e.kind === 9)) out.push("e = the event it replies to");
      else out.push(TAG_WORDS[n] ? n + " = " + TAG_WORDS[n] : n);
    });
    return out.join(" · ");
  }
  function short(v) { return /^[0-9a-f]{64}([0-9a-f]{64})?$/.test(v) ? v.slice(0, 4) + "…" + v.slice(-4) : v; }
  function contentMark(e) {
    return e.hide === "unk" ? "(not shown: Belfry doesn't know this kind)" : "(encrypted: not sent to this page)";
  }
  function rawObject(e) {
    return { id: e.id, pubkey: e.pubkey, created_at: e.created_at, kind: e.kind, tags: e.tags,
      content: e.hide ? contentMark(e) : (e.content || ""), sig: e.sig };
  }
  function rawPre(e) {
    var pre = h("pre", "raw"), o = rawObject(e);
    var key = function (k) { add(pre, document.createTextNode("  "), h("span", "k", JSON.stringify(k)), document.createTextNode(": ")); };
    pre.appendChild(document.createTextNode("{\n"));
    key("id"); pre.appendChild(document.createTextNode(JSON.stringify(short(o.id)) + ",\n"));
    key("pubkey"); pre.appendChild(document.createTextNode(JSON.stringify(short(o.pubkey)) + ",\n"));
    key("created_at"); pre.appendChild(document.createTextNode(o.created_at + ",\n"));
    key("kind"); pre.appendChild(document.createTextNode(o.kind + ",\n"));
    key("tags");
    var tags = o.tags.map(function (t) { return "    " + JSON.stringify(t.map(short)).replace(/","/g, '", "'); });
    pre.appendChild(document.createTextNode(tags.length ? "[\n" + tags.join(",\n") + "\n  ],\n" : "[],\n"));
    key("content"); pre.appendChild(document.createTextNode(JSON.stringify(o.content) + ",\n"));
    key("sig"); pre.appendChild(document.createTextNode(JSON.stringify(short(o.sig)) + "\n}"));
    return pre;
  }
  function drawDetail() {
    var box = $("m-detail"), e = sel ? store.get(sel) : null;
    if (!e || tab !== "events") { box.hidden = true; root.classList.remove("detail"); return; }
    box.hidden = false;
    box.textContent = "";
    var i = kinfo(e.kind);
    var back = add(h("button", "dback"), ic("back"), document.createTextNode("Event"));
    back.type = "button";
    back.onclick = function () { root.classList.remove("detail"); };
    box.appendChild(back);
    var p = h("p", "", i.what + " ");
    i.refs.forEach(function (ref) {
      var a = add(h("a", "lnk", ref.label), ic("ext"));
      a.href = ref.url; // from the server's fixed table, never from an event
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      add(p, a, document.createTextNode(" "));
    });
    var h3 = add(h("h3", "", i.name + " "), h("span", "", "· kind " + e.kind));
    add(box, add(h("div", "sum"), kindIcon(e.kind, true), add(h("div"), h3, p)));
    if (e.hide) {
      add(box, add(h("div", "q enc"), ic("lock"), document.createTextNode(hiddenWords(e))));
    } else if ((e.content || "").trim() && e.kind !== 0 && e.kind !== 3) {
      var text = e.content.trim();
      add(box, add(h("div", "q"), h("b", "", shownName(e)), document.createTextNode(" “" + (text.length > 600 ? text.slice(0, 600) + "…" : text) + "”")));
    } else {
      add(box, add(h("div", "q"), h("b", "", shownName(e)), document.createTextNode(" " + say(e))));
    }
    var dl = h("dl", "dl"), dd;
    if (oneTime(e)) {
      add(dt(dl, "Shown as"), h("span", "mut", "a one-time key, not the sender (that is the point of a gift wrap)"));
      tagsOf(e, "p").slice(0, 1).forEach(function (pk) {
        add(dt(dl, "For"), avatar(pk, 20), h("b", "", nameOf(pk)), h("span", "mut", "(the p tag)"));
      });
    } else {
      add(dt(dl, "Author"), avatar(e.pubkey, 20), h("b", "", nameOf(e.pubkey)), h("span", "mut", whoOf(e.pubkey)));
    }
    dd = dt(dl, "Relay");
    add(dd, relayBadge(e.relay));
    var code = root.querySelector('.rc[data-relay="' + e.relay + '"] code');
    if (code) add(dd, h("span", "mut", code.textContent));
    dd = dt(dl, "Sent");
    dd.appendChild(document.createTextNode(sent(e.created_at)));
    if (oneTime(e)) add(dd, h("span", "mut", "· its date is blurred on purpose, up to 2 days"));
    else if (e.rx && e.rx >= e.created_at && e.rx - e.created_at < 60) add(dd, h("span", "mut", "· received " + (e.rx - e.created_at).toFixed(1) + " s later"));
    var tid = target(e);
    if (tid && !oneTime(e)) {
      dd = dt(dl, ABOUT[e.kind] || "Reply to");
      var t = store.get(tid);
      if (t) {
        var words = shownName(t) + "'s " + kinfo(t.kind).noun + (t.hide || !(t.content || "").trim() ? "" : " " + quote(t.content, 60));
        var b = h("button", "lnk", words);
        b.type = "button";
        b.onclick = function () { sel = tid; tech = false; redraw(); };
        dd.appendChild(b);
      } else dd.appendChild(h("span", "", ofWhom(e) + " (not in this list)"));
    }
    if (!oneTime(e)) {
      var ps = tagsOf(e, "p").filter(function (x) { return HEX.test(x); });
      if (ps.length) {
        dd = dt(dl, e.kind === 8551 || e.kind === 8570 ? "For" : "Mentions");
        ps.slice(0, 5).forEach(function (pk) { add(dd, avatar(pk, 18), document.createTextNode(nameOf(pk))); });
        if (ps.length > 5) dd.appendChild(h("span", "mut", "and " + (ps.length - 5) + " more"));
      }
    }
    var client = tagOf(e, "client");
    if (client) dt(dl, "Client").textContent = client.slice(0, 40);
    box.appendChild(dl);
    var lvl = add(h("button", "lvl"), h("span", "", "Technical details"), ic(tech ? "up" : "right"));
    lvl.type = "button";
    lvl.setAttribute("aria-expanded", tech ? "true" : "false");
    lvl.onclick = function () { tech = !tech; redraw(); };
    box.appendChild(lvl);
    if (!tech) return;
    var tl = h("dl", "dl");
    tl.style.marginTop = "10px";
    dd = dt(tl, "Signature");
    // "Checked" only when the server verified the id and the signature (monitor.checked)
    if (e.ok) add(dd, add(h("span", "ok2"), ic("check"), document.createTextNode("Checked")));
    else dd.appendChild(h("span", "bad2", "Does not match this event"));
    add(dt(tl, "Event id"), copyButton("Copy", e.id));
    dd = dt(tl, oneTime(e) ? "One-time key" : "Author key");
    var per = person(e.pubkey);
    if (per && per.npub) dd.appendChild(copyButton("Copy npub", per.npub));
    dd.appendChild(copyButton("Copy hex", e.pubkey));
    if (e.tags.length) add(dt(tl, "Tags"), h("span", "mut", tagWords(e)));
    box.appendChild(tl);
    add(box, add(h("div", "rawh"), h("b", "", "Raw event"), copyButton("Copy JSON", function () { return JSON.stringify(rawObject(e), null, 2); })));
    box.appendChild(rawPre(e));
    var notes = ["Keys, ids and the signature are shortened here; Copy JSON has them in full."];
    if (e.hide === "enc") notes.push("The content is encrypted. It is not sent to this page, so it is not in the JSON either.");
    if (e.hide === "unk") notes.push("Belfry doesn't know this kind, so its content is not sent to this page.");
    if (e.cut) notes.push("Very long parts were shortened.");
    var np = h("p", "mut", notes.join(" "));
    np.style.cssText = "font-size:12px;margin:8px 0 0";
    box.appendChild(np);
  }

  // ── the Kinds and Authors tabs ─────────────────────────────────────────────────────────
  function relayCols() { return D.relays.map(function () { return " 80px"; }).join(""); }
  function headRow(cols, labels) {
    var r = h("div", "tr h");
    r.style.gridTemplateColumns = cols;
    labels.forEach(function (l) { r.appendChild(h("span", l[1] || "", l[0])); });
    return r;
  }
  function relayHeads() { return D.relays.map(function (r) { return [D.relays.length > 1 ? r.badge : "Events", "n"]; }); }
  function relayCells(r, c) {
    D.relays.forEach(function (x) { r.appendChild(h("span", "n", c[x.id] ? num(c[x.id]) : "–")); });
  }
  function drawKinds() {
    var box = $("m-table"), cols = "44px 210px minmax(0,1fr) 120px" + relayCols();
    box.textContent = "";
    box.appendChild(headRow(cols, [[""], ["Kind"], ["What it is"], ["Defined in"]].concat(relayHeads())));
    var rows = [];
    kindCount.forEach(function (c, k) { if (sumOn(c)) rows.push([k, c]); });
    rows.sort(function (a, b) { return sumOn(b[1]) - sumOn(a[1]) || a[0] - b[0]; });
    rows.forEach(function (x) {
      var k = x[0], i = kinfo(k), r = h("div", "tr");
      r.style.gridTemplateColumns = cols;
      var name;
      if (i.mode === "count") name = h("b", "", i.name);
      else {
        name = h("button", "", "");
        name.type = "button";
        name.appendChild(h("b", "", i.name));
        name.title = "Show these events";
        name.onclick = function () { setFilter(fAuthor, k); tab = "events"; sync(); redraw(); };
      }
      var links = h("span");
      i.refs.forEach(function (ref) {
        var a = add(h("a", "lnk", ref.label), ic("ext"));
        a.href = ref.url;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        add(links, a, document.createTextNode(" "));
      });
      add(r, kindIcon(k), add(h("span"), name, document.createTextNode(" "), h("span", "mut num", k)),
        h("span", "mut", i.what + (i.mode === "count" ? " Counted only, never listed." : "")), links);
      relayCells(r, x[1]);
      box.appendChild(r);
    });
    if (!rows.length) box.appendChild(h("div", "empty", "No events yet."));
  }
  function drawAuthors() {
    var box = $("m-table"), cols = "minmax(0,1fr) 150px" + relayCols().replace(/80/g, "90") + " 170px 110px";
    box.textContent = "";
    box.appendChild(headRow(cols, [["Author"], ["Who"]].concat(relayHeads()).concat([["Kinds"], ["Last seen"]])));
    var rows = [], fold = { n: {}, kinds: new Map(), last: 0, keys: 0 };
    authors.forEach(function (a, pk) {
      var n = sumOn(a.n);
      if (!n) return;
      if (!known(pk) && n <= 2) { // strangers seen once or twice: one row for all of them
        fold.keys++;
        D.relays.forEach(function (r) { fold.n[r.id] = (fold.n[r.id] || 0) + (a.n[r.id] || 0); });
        a.kinds.forEach(function (v, k) { fold.kinds.set(k, (fold.kinds.get(k) || 0) + v); });
        fold.last = Math.max(fold.last, a.last);
      } else rows.push([pk, a]);
    });
    rows.sort(function (a, b) { return sumOn(b[1].n) - sumOn(a[1].n); });
    var one = function (pk, a, folded) {
      var r = h("div", "tr");
      r.style.gridTemplateColumns = cols;
      var name;
      if (folded) {
        name = add(h("span"), h("b", "", "Unknown keys"), h("br"),
          h("span", "mut", fold.keys === 1 ? "1 key, seen once or twice" : num(fold.keys) + " keys, each seen once or twice"));
      } else {
        name = h("button", "", "");
        name.type = "button";
        name.appendChild(h("b", "", nameOf(pk)));
        name.title = "Show their events";
        name.onclick = function () { setFilter(pk, fKind); tab = "events"; sync(); redraw(); };
      }
      var minis = h("span", "minis");
      Array.from(a.kinds.entries()).sort(function (x, y) { return y[1] - x[1]; }).slice(0, 5)
        .forEach(function (x) { minis.appendChild(kindIcon(x[0])); });
      add(r, add(h("span", "au"), avatar(pk || "", 30, folded), name), h("span", "mut", folded ? "not recognised" : whoOf(pk)));
      relayCells(r, a.n);
      add(r, minis, h("span", "mut", a.last ? new Date(a.last * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }) : ""));
      box.appendChild(r);
    };
    rows.forEach(function (x) { one(x[0], x[1], false); });
    if (fold.keys) one("", fold, true);
    if (!rows.length && !fold.keys) box.appendChild(h("div", "empty", "No authors yet."));
  }

  // ── filters ────────────────────────────────────────────────────────────────────────────
  function setFilter(author, kind) {
    fAuthor = author || "";
    fKind = kind === null || kind === undefined ? null : kind;
    sel = null;
    if (fAuthor) ask(fAuthor);
    backfill();
  }
  function sync() {
    // the address keeps the filter: only a key, a kind number and a tab name ever go in it
    var q = new URLSearchParams();
    if (fAuthor) q.set("author", fAuthor);
    if (fKind !== null) q.set("kind", String(fKind));
    if (tab !== "events") q.set("tab", tab);
    var s = q.toString();
    history.replaceState(null, "", location.pathname + (s ? "?" + s : ""));
  }
  function closeMenu() {
    menu = "";
    menuQuery = "";
    $("m-menu").hidden = true;
    $("m-fauthor").setAttribute("aria-expanded", "false");
    $("m-fkind").setAttribute("aria-expanded", "false");
  }
  function openMenu(which) {
    if (menu === which) { closeMenu(); return; }
    menu = which;
    menuQuery = "";
    $("m-fauthor").setAttribute("aria-expanded", which === "author" ? "true" : "false");
    $("m-fkind").setAttribute("aria-expanded", which === "kind" ? "true" : "false");
    drawMenu(true);
  }
  function drawMenu(focus) {
    var box = $("m-menu"), isKind = menu === "kind";
    var had = box.querySelector("input"), keep = had && document.activeElement === had;
    box.hidden = false;
    box.textContent = "";
    var field = h("label", "ff"), input = h("input");
    input.type = "search";
    input.placeholder = isKind ? "Search kinds" : "Search authors";
    input.setAttribute("aria-label", input.placeholder);
    input.value = menuQuery;
    input.oninput = function () { menuQuery = input.value; drawMenu(); };
    box.appendChild(add(field, input));
    var all = 0;
    D.relays.forEach(function (r) { if (!off.has(r.id)) all += total[r.id]; });
    var item = function (isOn, pick) {
      var b = h("button", "mi" + (isOn ? " on" : ""));
      b.type = "button";
      b.onclick = function () { pick(); closeMenu(); sync(); redraw(); };
      return b;
    };
    var top = item(isKind ? fKind === null : !fAuthor, function () { if (isKind) setFilter(fAuthor, null); else setFilter("", fKind); });
    add(top, document.createTextNode(isKind ? "All kinds" : "All authors"), h("span", "n", num(all)));
    add(box, top, h("div", "sep", root.dataset.seen));
    var q = menuQuery.trim().toLowerCase(), rows = [];
    if (isKind) {
      kindCount.forEach(function (c, k) {
        var i = kinfo(k);
        if (!sumOn(c) || i.mode === "count") return;
        if (q && (i.name + " " + k).toLowerCase().indexOf(q) < 0) return;
        rows.push([k, sumOn(c)]);
      });
      rows.sort(function (a, b) { return b[1] - a[1]; });
      rows.slice(0, 60).forEach(function (x) {
        var i = kinfo(x[0]), b = item(fKind === x[0], function () { setFilter(fAuthor, x[0]); });
        add(b, kindIcon(x[0]), add(h("span"), document.createTextNode(i.name + " "), h("span", "num", x[0]), h("small", "", i.what)), h("span", "n", num(x[1])));
        box.appendChild(b);
      });
    } else {
      authors.forEach(function (a, pk) {
        var n = sumOn(a.n);
        if (!n || (!known(pk) && n <= 2 && pk !== fAuthor)) return;
        if (q && nameOf(pk).toLowerCase().indexOf(q) < 0) return;
        rows.push([pk, n]);
      });
      rows.sort(function (a, b) { return b[1] - a[1]; });
      rows.slice(0, 60).forEach(function (x) {
        var b = item(fAuthor === x[0], function () { setFilter(x[0], fKind); });
        add(b, avatar(x[0], 26), add(h("span"), document.createTextNode(nameOf(x[0])), h("small", "", whoOf(x[0]))), h("span", "n", num(x[1])));
        box.appendChild(b);
      });
    }
    if (focus || keep) { input.focus(); input.setSelectionRange(menuQuery.length, menuQuery.length); }
  }
  function pause() { paused = true; frozen = evs.slice(); newCount = 0; redraw(); }
  function resume() { paused = false; frozen = null; newCount = 0; redraw(); }

  // ── wiring ─────────────────────────────────────────────────────────────────────────────
  Array.prototype.forEach.call(root.querySelectorAll(".tabs button"), function (b) {
    b.onclick = function () { tab = b.dataset.tab; closeMenu(); sync(); redraw(); };
  });
  Array.prototype.forEach.call(root.querySelectorAll(".rc"), function (b) {
    b.onclick = function () { var id = b.dataset.relay; if (off.has(id)) off.delete(id); else off.add(id); redraw(); };
  });
  $("m-fauthor").onclick = function (x) { x.stopPropagation(); openMenu("author"); };
  $("m-fkind").onclick = function (x) { x.stopPropagation(); openMenu("kind"); };
  $("m-menu").onclick = function (x) { x.stopPropagation(); };
  document.addEventListener("click", function () { if (menu) closeMenu(); });
  document.addEventListener("keydown", function (x) {
    if (x.key !== "Escape") return;
    if (menu) closeMenu();
    else if (root.classList.contains("detail")) root.classList.remove("detail");
    else if (sel) { sel = null; redraw(); }
  });
  $("m-search").oninput = function () { search = this.value.trim().toLowerCase(); redraw(); };
  $("m-pause").onclick = $("m-pause2").onclick = function () { if (paused) resume(); else pause(); };
  $("m-resume").onclick = resume;
  setInterval(redraw, 30000); // the "last hour" numbers move even when nothing arrives
  if (fAuthor) ask(fAuthor);
  connect();
  backfill();
  draw();
})();
