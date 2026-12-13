"use strict";
// The flyout above the clock: saved phones, one pinned favorite, the rest behind the star, every
// place used saved at once, the button that restores the real location, and the access panel
// (free trial, license key).
const $ = (id) => document.getElementById(id);
const SECRET = document.querySelector('meta[name="lpro"]').content;
const api = async (path, body, method) => {
  const res = await fetch(path, {
    method: method || (body ? "POST" : "GET"),
    headers: body ? { "Content-Type": "application/json", "X-LPRO": SECRET } : { "X-LPRO": SECRET },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const e = new Error(data.error || data.detail || ("HTTP " + res.status));
    if (data.devices !== undefined) e.state = data;   // a failed action still reports the phone's state
    throw e;
  }
  return data;
};
const fmt = (lat, lon) => lat.toFixed(5) + ", " + lon.toFixed(5);
const say = (text, kind) => { const m = $("msg"); m.textContent = text || ""; m.className = "msg " + (kind || ""); };
const icon = (id, cls) => '<svg class="ico ' + (cls || "small") + '"><use href="#' + id + '"/></svg>';
const isCoordName = (name) => /^-?\d+\.\d+,\s*-?\d+\.\d+$/.test(name);
// A phone's label: its name and system ("iOS 26.1", "Android 16").
const osOf = (d) => d.os || (d.ios ? "iOS " + d.ios : "");
const nameOf = (d) => d.name || (d.platform === "android" ? "Android phone" : "iPhone");
const label = (d) => nameOf(d) + (osOf(d) ? " · " + osOf(d) : "");
const openLink = (url) => api("/api/open", { url }).catch((e) => say(e.message, "err"));

// A small in-page question box (native dialogs would take the focus and hide the flyout).
function ask(text, initial) {
  return new Promise((resolve) => {
    const input = $("askinput"), withInput = initial !== undefined;
    $("asktext").textContent = text;
    input.hidden = !withInput; input.value = withInput ? initial : "";
    $("ask").hidden = false;
    (withInput ? input : $("askyes")).focus();
    const done = (value) => { $("ask").hidden = true; $("askyes").onclick = $("askno").onclick = input.onkeydown = null; resolve(value); };
    $("askyes").onclick = () => done(withInput ? input.value : true);
    $("askno").onclick = () => done(withInput ? null : false);
    input.onkeydown = (e) => { if (e.key === "Enter") done(input.value); if (e.key === "Escape") done(null); };
  });
}

// ---------- map ----------
const map = L.map("map", { zoomControl: false, attributionControl: true }).setView([25, 10], 2);
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "&copy; OpenStreetMap" }).addTo(map);
const fakeIcon = L.divIcon({ className: "", html: '<div class="fake-dot"></div>', iconSize: [18, 18], iconAnchor: [9, 9] });
let picked = null, pickMarker = null, fakeMarker = null, firstFix = true, state = {}, favs = [];

// A place from the search box waits on the map for "Go here": nothing moves the phone until that
// press. bar=false: a favorite moves at once, so "Go here" never shows for it.
let pickedName = "";
function pick(lat, lon, zoom, name, bar = true) {
  picked = [lat, lon];
  pickedName = name || "";
  if (!pickMarker) pickMarker = L.marker(picked).addTo(map); else pickMarker.setLatLng(picked);
  $("picked").textContent = pickedName ? pickedName + "  ·  " + fmt(lat, lon) : fmt(lat, lon);
  $("pickbar").hidden = !bar;
  if (zoom) map.setView(picked, Math.max(map.getZoom(), zoom));
}
map.on("click", (e) => pick(e.latlng.lat, e.latlng.lng));

// ---------- access (trial and license) ----------
let access = {}, lockOpen = false;
const clock = (s) => String(Math.floor(s / 60)).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0");
const LOCK_TITLES = {
  trial_ready: "One hour free", trial_over: "The free trial has ended", key_invalid: "License key not valid",
  key_other_machine: "Key used on another PC", sub_inactive: "Subscription not active",
  region: "Not available in your region", offline: "No internet connection", update_required: "Update required",
  checking: "Checking access…", licensed: "License active", trial: "Free trial running",
};
function renderAccess(a) {
  access = a || {};
  const trial = access.entitled && access.kind === "trial";
  $("trialbar").hidden = !trial;
  if (trial) $("trialleft").textContent = clock(access.remaining || 0);
  $("keybtn").classList.toggle("on", !!access.entitled && access.kind === "license");
  $("keybtn").title = access.entitled && access.kind === "license" ? "License active " + (access.key_hint || "") : "License";
  // The panel covers the map whenever there is no access, except while the trial only waits for
  // the first phone: then the window stays usable so the phone can be paired.
  const waiting = access.status === "trial_ready" || access.status === "checking";
  const locked = !access.entitled && !waiting;
  $("lock").hidden = !(locked || lockOpen);
  $("lockclose").hidden = locked;
  $("locktitle").textContent = LOCK_TITLES[access.status] || "Locational Pro";
  $("lockmsg").textContent = access.message || "";
  const noSale = access.status === "region" || access.status === "update_required";
  $("buy").hidden = noSale || (access.entitled && access.kind === "license");
  $("keyform").hidden = noSale;
  $("pingo").disabled = !pinnedFav() || locked;
  $("go").disabled = locked;
}
$("keybtn").addEventListener("click", () => { lockOpen = !lockOpen; renderAccess(access); });
$("lockclose").addEventListener("click", () => { lockOpen = false; renderAccess(access); });
const buy = () => { if (access.buy_url) openLink(access.buy_url); };
$("buy").addEventListener("click", buy);
$("trialbuy").addEventListener("click", buy);
$("keyform").addEventListener("submit", async (e) => {
  e.preventDefault();
  const m = $("keymsg"); m.className = "msg"; m.textContent = "Checking the key…";
  try {
    const s = await api("/api/access/activate", { key: $("key").value });
    render(s);
    const a = s.access || {};
    if (a.status === "licensed") { m.className = "msg ok"; m.textContent = "License activated on this PC."; $("key").value = ""; lockOpen = false; renderAccess(a); }
    else { m.className = "msg err"; m.textContent = a.message || "The key could not be activated."; }
  } catch (err) { m.className = "msg err"; m.textContent = err.message; }
});

// ---------- status ----------
let searching = false;
function render(s) {
  state = s;
  const dev = s.device, seen = dev && !s.why;
  const btn = $("devbtn");
  btn.className = "sq" + (seen ? " on" : "");
  btn.innerHTML = icon(seen ? "i-phone" : "i-phone-search", "");
  btn.title = s.adding ? "Stop waiting for the new phone" : seen ? "Phone linked" : "Find the phone";
  $("dot").className = "dot" + (seen ? " on" : "");
  $("devname").textContent = dev ? label(dev) : "No phone visible";
  $("devconn").textContent = dev ? (dev.connection === "USB" ? "Cable" : "Wi-Fi") : "";
  $("devrow").title = s.hint || "";
  $("add").classList.toggle("busy", !!s.adding);
  if (searching) {
    if (seen) { searching = false; say("Found: " + nameOf(dev), "ok"); }
    else say(s.healing ? "Restarting Apple's device service…" : "Looking for the phone…", "ok");
  }
  $("reset").title = s.simulated ? "Restore real location (the location is changed now)" : "Restore real location";
  renderDevices(s.devices || []);
  if (s.access) renderAccess(s.access);
  if (s.simulated) {
    if (!fakeMarker) fakeMarker = L.marker(s.simulated, { icon: fakeIcon, zIndexOffset: 1000 }).bindTooltip("The phone is here now").addTo(map);
    else fakeMarker.setLatLng(s.simulated);
    if (firstFix) { map.setView(s.simulated, 15); firstFix = false; }
  } else if (fakeMarker) { map.removeLayer(fakeMarker); fakeMarker = null; }
}
async function poll() {
  try { render(await api("/api/status")); } catch (e) { if (e.state) render(e.state); }
  setTimeout(poll, 1000);
}

async function act(label, fn) {
  say(label + "…");
  try { const s = await fn(); render(s); return s; }
  catch (e) { if (e.state) render(e.state); say(e.message, "err"); throw e; }
}

// ---------- phones ----------
function renderDevices(list) {
  const ul = $("devlist"); ul.innerHTML = "";
  if (!list.length) { const li = document.createElement("li"); li.className = "muted"; li.textContent = "No saved phones yet. Add an iPhone or an Android phone by cable."; ul.appendChild(li); return; }
  list.forEach((d) => {
    const li = document.createElement("li"); if (d.selected) li.className = "sel";
    const dot = document.createElement("span"); dot.className = "dot" + (d.online ? " on" : "");
    const name = document.createElement("span"); name.className = "grow"; name.textContent = label(d);
    const st = document.createElement("span"); st.className = "muted small-text"; st.textContent = d.online ? "visible" : "not visible";
    const del = document.createElement("button"); del.className = "icon-btn"; del.title = "Remove from the list"; del.innerHTML = icon("i-x");
    del.addEventListener("click", async (e) => {
      e.stopPropagation();
      if (!(await ask("Remove “" + nameOf(d) + "” from the list?"))) return;
      render(await api("/api/devices/" + encodeURIComponent(d.udid), null, "DELETE"));
    });
    li.append(dot, name, st, del);
    li.addEventListener("click", async () => {
      $("devlist").hidden = true;
      if (d.selected) return;
      await act("Switching to " + nameOf(d), () => api("/api/devices/select", { udid: d.udid }));
      say("Chosen phone: " + nameOf(d), "ok");
    });
    ul.appendChild(li);
  });
}
$("devrow").addEventListener("click", () => { $("devlist").hidden = !$("devlist").hidden; $("addmenu").hidden = true; });

async function cancelAdd() {
  try { render(await api("/api/devices/add/cancel", {})); } catch (e) { /* the add call reports */ }
}

$("devbtn").addEventListener("click", async () => {
  if (state.adding) { cancelAdd(); return; }
  if (state.device && !state.why) { $("devlist").hidden = !$("devlist").hidden; return; }
  // Not found yet is not a fault: the search goes on by itself, so the message stays short;
  // the long reason is in the phone row's tooltip.
  searching = true;
  say("Looking for the phone…", "ok");
  try { render(await api("/api/find", {})); } catch (e) { if (e.state) render(e.state); }
});

// The phone+ button asks which kind of phone; the choice then waits for it on the cable.
$("add").addEventListener("click", () => {
  if (state.adding) { cancelAdd(); return; }      // a second press stops waiting
  $("addmenu").hidden = !$("addmenu").hidden; $("devlist").hidden = true;
});
async function addPhone(platform) {
  const android = platform === "android";
  $("addmenu").hidden = true;
  state.adding = true; $("add").classList.add("busy"); $("add").title = "Stop waiting for the phone";
  say(android
    ? "On the Android phone turn on USB debugging (Settings > Developer options), connect it by cable, and tap Allow when it asks. Press the same button or Esc to stop."
    : "Connect the new iPhone by cable, unlock it, and tap Trust if it asks. Press the same button or Esc to stop.");
  try {
    const s = await api("/api/devices/add", { platform });
    render(s);
    if (s.cancelled) say("Stopped waiting for the new phone.", "ok");
    else if (android) say(s.wifi ? "“" + s.added + "” added and saved. Unplug the cable when you like: it is reached over Wi-Fi until the phone restarts."
                                 : "“" + s.added + "” added and saved. It is reached by cable (connect it to Wi-Fi and add it again to go wireless).", "ok");
    else if (s.developer_mode === false) say("“" + s.added + "” added. Now turn on Developer Mode on it: Settings > Privacy & Security > Developer Mode, then let it restart.", "ok");
    else say("“" + s.added + "” added and saved. Unplug the cable when you like: it is reached over Wi-Fi.", "ok");
  } catch (e) { if (e.state) render(e.state); say(e.message, "err"); }
  finally { $("add").title = "Add a new phone by cable"; }
}
$("addios").addEventListener("click", () => addPhone("ios"));
$("addandroid").addEventListener("click", () => addPhone("android"));

// ---------- the Locational phone app (subscribers) ----------
// The phone chosen in the list gets the app: an iPhone through a free Apple Account (the password goes to
// Apple only, and is kept in Windows Credential Manager only when the user agrees, so the app can be renewed
// every week), an Android phone through adb.
const APP_STEPS = { downloading: "Downloading the app…", pairing: "Reading the iPhone's pairing…", starting: "Starting…",
  "signing-in": "Signing in to Apple…", preparing: "Preparing the iPhone…", signing: "Signing the app…",
  installing: "Installing on the phone…" };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function installPhoneApp() {
  $("addmenu").hidden = true;
  const chosen = (state.devices || []).find((d) => d.selected);
  if (!chosen) { say("Add the phone first (the phone+ button).", "err"); return; }
  if (!(state.access && state.access.kind === "license")) {
    say("The Locational phone app comes with the subscription: subscribe, then enter your license key (the key button).", "err");
    return;
  }
  const android = chosen.platform === "android";
  let body = {};
  if (!android) {
    const ok = await ask("The app is signed with your Apple Account (a free one is enough) and installed on “" + nameOf(chosen)
      + "”. Apple lets it run 7 days; Locational Pro renews it while your subscription is active. Your password goes to Apple only.");
    if (!ok) return;
    const appleId = await ask("Apple Account email", localStorage.getItem("appleId") || "");
    if (!appleId) return;
    localStorage.setItem("appleId", appleId.trim());
    const remember = await ask("Keep the password in Windows Credential Manager, so the app is renewed every week by itself?");
    body = { apple_id: appleId.trim(), remember: !!remember };
  }
  let v;
  try { v = await api("/api/phone-app/install", body); } catch (e) { say(e.message, "err"); return; }
  let asked = "";
  for (;;) {
    await sleep(800);
    try { v = await api("/api/phone-app"); } catch (e) { continue; }
    const cur = v.phase || v.job || {};
    if (cur.error) {
      say(cur.error === "needs-sign-in" ? "Apple asks you to sign in again: install the app once more." : cur.error, "err");
      break;
    }
    if (cur.done) {
      say(android ? "Locational is installed on “" + nameOf(chosen) + "” and set as its mock location app."
        : "Locational is installed on “" + nameOf(chosen) + "”. The first time, trust your account on the iPhone: Settings > General > VPN & Device Management.", "ok");
      break;
    }
    const q = v.job && v.job.ask;
    const key = q ? JSON.stringify(q) : "";
    if (q && key !== asked) {
      asked = key;
      if (q.kind === "password") {
        $("askinput").type = "password";
        const pw = await ask("Password of " + body.apple_id, "");
        $("askinput").type = "text";
        if (pw === null) { await api("/api/phone-app/cancel", {}); say("Stopped.", "ok"); break; }
        await api("/api/phone-app/answer", { password: pw });
      } else {
        const code = await ask((q.error ? q.error + " " : "") + "Type the verification code Apple sent to your devices"
          + (q.sms ? " (text message)" : "") + ". Leave it empty to get it by text message instead.", "");
        if (code === null) { await api("/api/phone-app/cancel", {}); say("Stopped.", "ok"); break; }
        const sms = (q.numbers || [])[0];
        await api("/api/phone-app/answer", code.trim() ? { code: code.trim() } : (sms ? { sms: sms.id } : { resend: true }));
      }
      continue;
    }
    if (!q) say(APP_STEPS[cur.step] || "Working…", "ok");
  }
  api("/api/phone-app/clear", {}).catch(() => {});
}
$("getapp").addEventListener("click", installPhoneApp);

$("reset").addEventListener("click", async () => {
  const b = $("reset"); b.disabled = true;
  try {
    const s = await act("Restoring the real location", () => api("/api/reset", {}));
    say(s.error ? s.error : "The phone is back at its real location.", s.error ? "err" : "ok");
  } catch (e) { /* shown */ } finally { b.disabled = false; }
});

// ---------- moving the phone ----------
async function moveTo(lat, lon, name) {
  const s = await act("Moving the phone", () => api("/api/teleport", { lat, lon, name: name || "" }));
  say("The phone moved to “" + (s.favorite || fmt(lat, lon)) + "”.", "ok");
  await loadFavs();
  if (s.favorite && isCoordName(s.favorite)) nameFromMap(s.favorite, lat, lon);
}

// A place saved under its coordinates gets the map's name for it when one is found.
async function nameFromMap(saved, lat, lon) {
  try {
    const r = await fetch("https://nominatim.openstreetmap.org/reverse?format=json&zoom=16&accept-language=en&lat=" + lat + "&lon=" + lon);
    const j = await r.json();
    const a = j.address || {};
    const name = [a.neighbourhood || a.suburb || a.road || a.village || a.town, a.city || a.town || a.state].filter(Boolean).filter((v, i, x) => x.indexOf(v) === i).join(", ");
    if (name) { await api("/api/favorites/rename", { old: saved, new: name.slice(0, 60) }); await loadFavs(); }
  } catch (e) { /* keeps its coordinates */ }
}

$("go").addEventListener("click", async () => {
  if (!picked) return;
  try { await moveTo(picked[0], picked[1], pickedName); $("pickbar").hidden = true; } catch (e) { /* shown */ }
});

$("search").addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = $("q").value.trim();
  const list = $("results"); list.innerHTML = "";
  if (/^https?:\/\/(maps\.app\.goo\.gl|goo\.gl|maps\.google\.com|(www\.)?google\.com\/maps)/i.test(q)) {
    list.hidden = true;
    say("Opening the Google Maps link…");
    try {
      const p = await api("/api/maplink", { url: q });
      pick(p.lat, p.lon, 16, p.name || "");
      say("This is the link's place on the map. Press “Go here” to move the phone to it.");
      $("q").value = "";
    } catch (err) { say(err.message, "err"); }
    return;
  }
  const m = q.match(/^\s*(-?\d+(?:\.\d+)?)\s*[,\s]\s*(-?\d+(?:\.\d+)?)\s*$/);
  if (m) { list.hidden = true; pick(parseFloat(m[1]), parseFloat(m[2]), 16); say("Press “Go here” to move the phone to these coordinates."); return; }
  if (!q) { list.hidden = true; return; }
  say("Searching…");
  try {
    const res = await fetch("https://nominatim.openstreetmap.org/search?format=json&limit=8&accept-language=en&q=" + encodeURIComponent(q));
    const items = await res.json();
    say(items.length ? "" : "No results.");
    list.hidden = !items.length;
    items.forEach((it) => {
      const li = document.createElement("li");
      const span = document.createElement("span"); span.className = "name"; span.textContent = it.display_name; li.appendChild(span);
      li.addEventListener("click", () => {
        list.hidden = true;
        const lat = parseFloat(it.lat), lon = parseFloat(it.lon);
        const short = (it.name || it.display_name.split(",")[0] || "").trim();
        pick(lat, lon, 16, short);
        say("Press “Go here” to move the phone to “" + short + "”.");
      });
      list.appendChild(li);
    });
  } catch (err) { say("The search failed: " + err.message, "err"); }
});
// A pasted Google Maps link is opened at once, with no Enter needed.
$("q").addEventListener("paste", () => setTimeout(() => {
  if (/^https?:\/\//i.test($("q").value.trim())) $("search").requestSubmit();
}, 0));
$("q").addEventListener("input", () => { if (!$("q").value.trim()) $("results").hidden = true; });

// ---------- favorites ----------
function pinnedFav() { return favs.find((f) => f.pinned) || favs[favs.length - 1] || null; }

function renderPinned() {
  const f = pinnedFav();
  $("pinname").textContent = f ? f.name : "No pinned place yet";
  $("pincoord").textContent = f ? fmt(f.lat, f.lon) : "Every place you go to is saved in Favorites";
  $("pingo").disabled = !f || (!access.entitled && access.status !== "trial_ready" && access.status !== "checking");
}

async function loadFavs() {
  favs = await api("/api/favorites");
  renderPinned();
  const list = $("favs"); list.innerHTML = "";
  $("nofav").hidden = favs.length > 0;
  favs.slice().sort((a, b) => (b.pinned ? 1 : 0) - (a.pinned ? 1 : 0)).forEach((f) => {
    const li = document.createElement("li");
    const pin = document.createElement("button"); pin.className = "icon-btn" + (f.pinned ? " pinned-on" : "");
    pin.title = f.pinned ? "Pinned in the main view" : "Pin in the main view"; pin.innerHTML = icon("i-tack");
    pin.addEventListener("click", async (e) => { e.stopPropagation(); await api("/api/favorites/pin", { name: f.name }); loadFavs(); });
    const name = document.createElement("span"); name.className = "name"; name.textContent = f.name;
    const ren = document.createElement("button"); ren.className = "icon-btn"; ren.title = "Rename"; ren.innerHTML = icon("i-edit");
    ren.addEventListener("click", async (e) => {
      e.stopPropagation();
      const n = await ask("New name:", f.name);
      if (n === null || !n.trim() || n.trim() === f.name) return;
      try { await api("/api/favorites/rename", { old: f.name, new: n.trim() }); loadFavs(); say("Renamed.", "ok"); }
      catch (err) { say(err.message, "err"); }
    });
    const del = document.createElement("button"); del.className = "icon-btn"; del.title = "Delete"; del.innerHTML = icon("i-x");
    del.addEventListener("click", async (e) => {
      e.stopPropagation();
      if (!(await ask("Delete “" + f.name + "” from Favorites?"))) return;
      await api("/api/favorites/delete", { name: f.name }); loadFavs();
    });
    li.append(pin, name, ren, del);
    li.addEventListener("click", async () => {
      $("favpanel").hidden = true;
      pick(f.lat, f.lon, 15, "", false);
      try { await moveTo(f.lat, f.lon, f.name); } catch (e) { /* shown */ }
    });
    list.appendChild(li);
  });
}

$("pingo").addEventListener("click", async () => {
  const f = pinnedFav(); if (!f) return;
  pick(f.lat, f.lon, 15, "", false);
  try { await moveTo(f.lat, f.lon, f.name); } catch (e) { /* shown */ }
});
$("star").addEventListener("click", () => { $("favpanel").hidden = !$("favpanel").hidden; $("results").hidden = true; if (!$("favpanel").hidden) loadFavs(); });
$("favclose").addEventListener("click", () => { $("favpanel").hidden = true; });
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (!$("ask").hidden) return;
  if (state.adding) cancelAdd();
  const open = !$("favpanel").hidden || !$("results").hidden || !$("devlist").hidden || !$("addmenu").hidden || lockOpen;
  $("favpanel").hidden = true; $("results").hidden = true; $("devlist").hidden = true; $("addmenu").hidden = true;
  if (lockOpen) { lockOpen = false; renderAccess(access); }
  if (!open) api("/api/window/hide", {}).catch(() => {});      // Esc with nothing open hides the flyout
});

// A flyout keeps its page while hidden; Leaflet needs its size again when it shows.
document.addEventListener("visibilitychange", () => { if (!document.hidden) setTimeout(() => map.invalidateSize(), 50); });
window.addEventListener("focus", () => setTimeout(() => map.invalidateSize(), 50));

loadFavs().catch(() => {});
poll();
