import { meter, transfers, PART } from "./files.js";
import { createEngine } from "./engine.js";
import { LABEL, answer, comparison, invitation, trusted, phoneAnswer, phoneIdentity } from "./guest.js";

const el = id => document.getElementById(id);
const show = text => { el("status").textContent = text; };
// idle, connecting, verifying, connected, interrupted or ended. The text above
// always says the same. Color is never the only sign.
const link = state => { el("link").dataset.state = state; };
const encoder = new TextEncoder(), decoder = new TextDecoder("utf-8", { fatal: true });
let fragment = location.hash.slice(1);
history.replaceState(null, "", location.pathname);
let code, engine, pc, channel, files, timer, ticker;
let grants = 0;
let phase = "start", mode = "", identity = null;
const canRemember = location.protocol === "https:" && window.self === window.top &&
  typeof window.RTCPeerConnection?.generateCertificate === "function" && "indexedDB" in window;
el("identity").hidden = !canRemember;
el("mode").value = "";
el("forget").onclick = async () => {
  if (!canRemember || !["start", "ready"].includes(phase) ||
      !confirm("Usunąć certyfikat? Usuń również wpis na komputerze.")) return;
  try {
    await phoneIdentity("delete");
    el("mode").value = "";
    show("Usunięto certyfikat z tej przeglądarki.");
  } catch {
    show("Nie udało się usunąć certyfikatu.");
  }
};

async function prepareIdentity() {
  if (!canRemember) throw Error("Ta przeglądarka nie obsługuje zapamiętywania.");
  const old = await phoneIdentity("read");
  if (mode === ".pin") {
    if (!old || !(old.expires > Date.now())) throw Error("Brak ważnego certyfikatu. Sparuj telefon ponownie.");
    return old;
  }
  if (old) throw Error("Najpierw usuń poprzedni certyfikat w ustawieniach telefonu na tej stronie.");
  const cert = await RTCPeerConnection.generateCertificate({
    name: "ECDSA", namedCurve: "P-256", expires: 30 * 86400 * 1000
  });
  if (!(cert.expires > Date.now())) throw Error("Nie można utworzyć certyfikatu.");
  return structuredClone(cert);
}

// A hidden tab may lose its lock. A request can also finish after Stop.
let wake = null, requesting = false;
async function syncScreen() {
  if (phase !== "live" || document.hidden) {
    const old = wake;
    wake = null;
    await old?.release().catch(() => {});
    return;
  }
  if (requesting || wake || !navigator.wakeLock) return;
  requesting = true;
  try {
    const lock = await navigator.wakeLock.request("screen");
    if (phase !== "live" || document.hidden) {
      await lock.release();
    } else if (!lock.released) {
      wake = lock;
      lock.addEventListener("release", () => {
        if (wake === lock) wake = null;
      }, { once: true });
    }
  } catch {
    // The browser may deny a wake lock, for example in battery saver mode.
  } finally {
    requesting = false;
  }
}
document.addEventListener("visibilitychange", syncScreen);

function screen(name) {
  for (const id of ["start", "reply", "check", "live"]) el(id).hidden = id !== name;
}
function end(reason) {
  if (phase === "ended") return;
  // Received files stay available. Everything else goes away.
  const saved = el("files").querySelector("a[href]");
  phase = "ended";
  clearCatalog();
  el("photos").hidden = true;
  el("batch").textContent = "";
  fragment = el("invite").value = el("response").value = "";
  el("resume").onclick = null;
  syncScreen();
  clearTimeout(timer);
  clearInterval(ticker);
  link("ended");
  el("quality").hidden = true;
  code = identity = null;
  files?.close();
  channel?.close();
  pc?.close();
  el("code").textContent = el("message").value = "";
  el("history").replaceChildren();
  screen(saved ? "live" : "");
  for (const id of ["choose", "chat", "stop", "connect"]) el(id).hidden = true;
  for (const row of el("files").querySelectorAll("li")) {
    if (!row.querySelector("a[href]")) row.remove();
  }
  el("hint").textContent = "Zapisz odebrane pliki, zanim zamkniesz tę kartę.";
  // Never discard a received download or reuse an invitation during recovery.
  el("restart").hidden = !!saved || location.protocol !== "https:";
  show(reason);
}
el("restart").onclick = () => {
  if (phase === "ended" && !el("restart").hidden) location.replace("/");
};
const connected = () => {
  link("connected");
  show("Połączono bezpośrednio");
};
function interrupted(text) {
  link("interrupted");
  el("quality").hidden = true;
  show(text);
}
addEventListener("offline", () => {
  if (phase === "live") interrupted("Brak sieci. Czekam na powrót połączenia…");
});
addEventListener("online", () => {
  if (phase !== "live") return;
  if (pc.connectionState === "connected") connected();
  else interrupted("Sprawdzam połączenie. Po zmianie sieci może być potrzebny nowy kod.");
});

// Once a second: fresh speeds and the round trip that the browser measured.
async function tick() {
  for (const file of moving) speed(file);
  let trip = null;
  try {
    const stats = await pc.getStats();
    for (const s of stats.values()) {
      if (s.type === "candidate-pair" && s.nominated && s.state === "succeeded" &&
          Number.isFinite(s.currentRoundTripTime)) trip = s.currentRoundTripTime;
    }
  } catch { /* Not every browser has these numbers. Show none then. */ }
  if (phase !== "live") return;
  el("quality").hidden = trip === null || el("link").dataset.state !== "connected";
  if (trip !== null) el("quality").textContent = "Opóźnienie " + Math.max(1, Math.round(trip * 1000)) + "\u00a0ms";
}
el("stop").onclick = () => end("Sesja zakończona.");
// A second code opened in the same tab would otherwise change only the address.
addEventListener("hashchange", () => { if (location.hash) location.reload(); });
addEventListener("pagehide", () => end("Zeskanuj nowy kod QR."));

function send(kind, data) {
  const packet = new Uint8Array(8 + data.length);
  packet.set(engine.header(kind, data.length));
  packet.set(data, 8);
  channel.send(packet);
}

// Messages.
let unread = 0;
el("chat").ontoggle = () => {
  if (!el("chat").open) return;
  unread = 0;
  el("unread").hidden = true;
  el("history").scrollTop = el("history").scrollHeight;
};
function log(text, mine = false) {
  const box = el("history"), row = document.createElement("p");
  row.textContent = text;
  if (mine) row.className = "mine";
  else if (!el("chat").open) {
    el("unread").textContent = ++unread;
    el("unread").hidden = false;
  }
  box.append(row);
  if (box.children.length > 200) box.firstChild.remove();
  box.scrollTop = box.scrollHeight;
}
document.querySelector("form").onsubmit = event => {
  event.preventDefault();
  const field = el("message"), text = field.value;
  if (phase !== "live" || !(grants & 1) || !text.trim() || channel.readyState !== "open") return;
  send(3, encoder.encode(text));
  log(text, true);
  field.value = "";
};

// Files.
const UNITS = ["B", "kB", "MB", "GB"];
function bytes(n) {
  let unit = 0;
  while (n >= 1000 && unit < 3) { n /= 1000; unit++; }
  return n.toLocaleString("pl", { maximumFractionDigits: unit && n < 100 ? 1 : 0 }) + "\u00a0" + UNITS[unit];
}
const moving = new Set();
function left(seconds) {
  if (seconds < 60) return "ok.\u00a0" + Math.max(1, Math.ceil(seconds)) + "\u00a0s";
  return "ok.\u00a0" + Math.ceil(seconds / 60) + "\u00a0min";
}
// Only measured numbers. A stalled file shows no speed.
function speed(file) {
  const pos = file.moved, rate = file.meter.rate();
  let text = bytes(pos) + " z " + bytes(file.size);
  if (rate && pos < file.size) text += " · " + bytes(rate) + "/s · " + left((file.size - pos) / rate);
  file.row.note.textContent = text;
}
const PHOTOS = { jpg: "jpeg", jpeg: "jpeg", png: "png", gif: "gif", webp: "webp", heic: "heic", avif: "avif" };
const ENDED = {
  changed: "Inna zawartość pliku. Wybierz ponownie, aby wysłać od początku.",
  sent: "Wysłano i sprawdzono", declined: "Komputer odrzucił plik", stopped: "Przerwano",
  failed: "Nie udało się odczytać pliku", refused: "Odrzucono", unsuitable: "Plik jest większy niż 4 GB",
  full: "Usuń zapisane pliki z listy, żeby odebrać ten"
};
function addRow(file) {
  const row = el("row").content.firstElementChild.cloneNode(true);
  const find = s => row.querySelector(s);
  file.row = { row, note: find("span"), bar: find("progress"), choice: find("p"), link: find("a"),
    image: find("img"), cancel: find(".cancel") };
  find("b").textContent = (file.incoming ? "↓ " : "↑ ") + file.name;
  find(".accept").onclick = () => files.decide(true);
  find(".all").onclick = () => files.decide("all");
  find(".refuse").onclick = () => files.decide(false);
  file.row.cancel.onclick = () => files.cancel(file);
  el("files").prepend(row);
  // Forget old finished rows, but never a file that can still be saved.
  const done = [...el("files").querySelectorAll("li.done:not(.keep)")];
  for (const old of done.slice(50)) old.remove();
}
function update(kind, file, value) {
  if (file.batch && Object.hasOwn(ENDED, kind)) {
    const b = file.batch;
    if (kind === "sent") b.ok++;
    else b.failed++;
    file.batch = null;
    el("media").disabled = b.ok + b.failed < b.total;
    el("batch").textContent = "Potwierdzone kopie: " + b.ok + " z " + b.total +
      " · Nieudane: " + b.failed;
  }
  if (!file.row) addRow(file);
  const { row, note, bar, choice, link, image, cancel } = file.row;
  row.dataset.state = kind;
  if (kind !== "progress") moving.delete(file);
  choice.hidden = kind !== "asked";
  bar.hidden = kind !== "progress";
  if (kind === "queued") note.textContent = bytes(file.size) + " · w kolejce";
  else if (kind === "checking") note.textContent = "Sprawdzam zapisany fragment · " + bytes(value);
  else if (kind === "offered") note.textContent = bytes(file.size) + " · czeka na zgodę komputera";
  else if (kind === "asked") note.textContent = bytes(file.size) + " · komputer chce wysłać ten plik";
  else if (kind === "progress") {
    bar.value = file.size ? value / file.size : 1;
    file.meter ||= meter();
    file.meter.add(value);
    file.moved = value;
    if (!moving.has(file)) {
      moving.add(file);
      speed(file);
    }
  } else {
    row.classList.add("done");
    note.textContent = bytes(file.size) + " · " + (ENDED[kind] || "Odebrano i sprawdzono");
    cancel.onclick = () => row.remove();
    cancel.ariaLabel = "Usuń z listy";
  }
  if (kind !== "received") return;
  const type = PHOTOS[file.name.toLowerCase().split(".").pop()];
  const url = URL.createObjectURL(
    new Blob(value, { type: type ? "image/" + type : "application/octet-stream" }));
  row.classList.add("keep");
  link.href = url;
  link.download = file.name;
  link.hidden = false;
  if (type) {
    // On an iPhone a long press on the picture saves it to Photos.
    image.onload = () => { image.hidden = false; };
    image.src = url;
  }
  cancel.onclick = () => {
    URL.revokeObjectURL(url);
    files.forget(file);
    row.remove();
  };
}
el("pick").onchange = () => {
  if (phase === "live" && grants & 2) files.add([...el("pick").files], !el("resumeBox").hidden && el("resumeUpload").checked);
  el("pick").value = "";
};

el("media").onchange = () => {
  const input = el("media"), picked = Array.from(input.files);
  input.value = "";
  if (phase !== "live" || !(grants & 2) || input.disabled || !picked.length) return;
  if (picked.length > 100) {
    el("batch").textContent = "Wybierz maksymalnie 100 plików naraz.";
    return;
  }
  input.disabled = true;
  el("batch").textContent = "W kolejce: " + picked.length;
  files.add(picked, !el("resumeBox").hidden && el("resumeUpload").checked,
    { total: picked.length, ok: 0, failed: 0 });
};

function clearCatalog() {
  el("catalogFiles").replaceChildren();
  el("catalog").hidden = true;
  el("catalog").open = false;
  el("searchFiles").value = "";
  el("searchFiles").oninput = el("parentFolder").onclick = null;
  el("location").textContent = el("catalogNote").textContent = "";
}

// The PC supplies a bounded inventory. A selection contains no pathname.
function inventory(packet) {
  const box = el("catalog"), list = el("catalogFiles");
  if (packet[0] === 66) {
    if (packet.length !== 2) throw Error("Invalid folder status");
    el("catalogNote").textContent = packet[1] === 48 ?
      "Trwa inne wysyłanie. Spróbuj później." : "Plik jest już niedostępny.";
    return;
  }
  clearCatalog();
  if (packet.length === 2 && packet[1] === 48) return;
  if (packet.length < 18) throw Error("Short inventory");
  const token = packet.slice(1, 17);
  const rows = JSON.parse(decoder.decode(packet.subarray(17)));
  if (!Array.isArray(rows) || !rows.length || rows.length > 100) throw Error("Invalid inventory");
  for (const [i, row] of rows.entries()) {
    if (!Array.isArray(row) || row.length !== 2 || typeof row[0] !== "string" ||
        !row[0].length || !Number.isSafeInteger(row[1]) || row[1] < 0 ||
        row[1] > 200 * 2 ** 20) throw Error("Invalid item");
    const parts = row[0].split("/");
    if (parts.length > 33 || parts.some(p => !p || p === "." || p === "..")) throw Error("Invalid path");
  }
  const search = el("searchFiles"), up = el("parentFolder");
  const root = rows[0][0].split("/")[0] + "/";
  let prefix = rows.every(([path]) => path.startsWith(root)) ? root : "";
  const start = prefix;
  function button(label, action) {
    const item = document.createElement("button");
    item.className = "quiet";
    item.textContent = label;
    item.onclick = () => {
      if (phase === "live" && item.isConnected && (grants & 4)) action();
    };
    list.append(item);
  }
  function draw() {
    list.replaceChildren();
    const query = search.value.trim().toLowerCase(), dirs = new Set(), matches = [];
    for (const [i, [path, size]] of rows.entries()) {
      if (query) {
        if (path.toLowerCase().includes(query)) matches.push([i, path, size]);
      } else if (path.startsWith(prefix)) {
        const name = path.slice(prefix.length);
        if (name.includes("/")) dirs.add(name.split("/")[0]);
        else matches.push([i, name, size]);
      }
    }
    up.hidden = !!query || prefix === start;
    el("location").textContent = query ? "Wyniki: " + matches.length : prefix;
    for (const dir of dirs) button("📁 " + dir, () => { prefix += dir + "/"; draw(); });
    for (const [i, name, size] of matches) button(name + " · " + bytes(size), () => {
      send(4, Uint8Array.of(71, ...token, i));
      el("catalogNote").textContent = "Wybierz „Odbierz” przy pliku poniżej.";
    });
    el("catalogNote").textContent = list.childElementCount ?
      "Tylko do odczytu. Wybierz plik do pobrania." : "Brak wyników.";
  }
  up.onclick = () => {
    if (prefix !== start) prefix = prefix.slice(0, prefix.lastIndexOf("/", prefix.length - 2) + 1);
    draw();
  };
  search.oninput = draw;
  draw();
  box.hidden = false;
}

// Connection.
function receive({ data }) {
  if (phase === "ended") return;
  try {
    const packet = data instanceof ArrayBuffer && data.byteLength <= PART + 10 && new Uint8Array(data);
    if (!packet || packet.length < 9 || engine.size(packet.subarray(0, 8)) !== packet.length - 8) {
      throw Error("Invalid frame");
    }
    const body = packet.subarray(8);
    if (packet[3] === 4 && phase === "live") {
      if (body[0] === 76 || body[0] === 66) {
        if (!mode || !(grants & 4)) throw Error("Folder not permitted");
        return inventory(body);
      }
      const incoming = "ODEC".includes(String.fromCharCode(body[0]));
      if (!(grants & (incoming ? 4 : 2))) throw Error("File permission denied");
      files.receive(body).catch(() => end("Nieprawidłowe dane. Sesja zamknięta."));
      return;
    }
    if (packet[3] !== 3) throw Error("Unexpected frame");
    const text = decoder.decode(body);
    if (phase === "live") {
      if (!(grants & 1)) throw Error("Chat denied");
      return log(text);
    }
    if (text === "declined") return end("Komputer odrzucił połączenie.");
    if (mode ? !/^ready:[1-7](:r)?$/.test(text) : text !== "ready") throw Error("Unexpected reply");
    grants = mode ? Number(text[6]) : 7;
    el("resumeBox").hidden = !(grants & 2) || !text.endsWith(":r");
    el("resumeUpload").checked = false;
    el("choose").hidden = el("photos").hidden = !(grants & 2);
    el("chat").hidden = !(grants & 1);
    el("permissions").hidden = !mode;
    el("permissions").textContent = "Uprawnienia: " + [
      grants & 1 ? "wiadomości" : "", grants & 2 ? "wysyłanie" : "", grants & 4 ? "odbieranie" : ""
    ].filter(Boolean).join(", ");
    clearTimeout(timer);
    phase = "live";
    if (mode === ".new") {
      const note = el("savedPin");
      note.hidden = false;
      note.textContent = "Zapisuję certyfikat…";
      phoneIdentity("add", identity).then(() => {
        note.textContent = "Zapamiętano tę przeglądarkę. Następnym razem wybierz zapisany certyfikat.";
      }, () => {
        note.textContent = "Nie zapisano certyfikatu. Usuń wpis na komputerze i sparuj ponownie.";
      });
    }
    files = transfers(engine, data => send(4, data), update);
    screen("live");
    connected();
    ticker = setInterval(tick, 1000);
    tick();
    // Only pages over HTTPS may keep the screen on.
    syncScreen();
  } catch {
    end("Nieprawidłowe dane. Sesja zamknięta.");
  }
}
const nowhere = location.protocol === "https:"
  ? "Brak połączenia. Sieć może blokować ruch UDP. Spróbuj w tej samej sieci Wi-Fi z nowym kodem."
  : "Nie znaleziono komputera. Połącz oba urządzenia z tą samą siecią Wi-Fi " +
  "(nie z siecią dla gości) i pokaż nowy kod.";
el("copyResponse").onclick = async () => {
  try {
    await navigator.clipboard.writeText(el("response").value);
    if (phase === "connecting") show("Skopiowano odpowiedź");
  } catch {
    el("response").select();
    show("Skopiuj zaznaczoną odpowiedź ręcznie.");
  }
};

el("connect").onclick = async () => {
  if (phase !== "ready") return;
  phase = "connecting";
  mode = code.restricted ? ".pin" : canRemember && el("mode").value === ".new" ? ".new" : "";
  el("identity").hidden = true;
  el("connect").hidden = true;
  link("connecting");
  show("Łączenie…");
  timer = setTimeout(() => end(nowhere), 20000);
  try {
    if (mode) {
      try {
        const cert = await prepareIdentity();
        if (phase !== "connecting") return;
        identity = cert;
      } catch (error) {
        if (phase !== "connecting") return;
        clearTimeout(timer);
        phase = "ready";
        link("idle");
        el("identity").hidden = el("connect").hidden = false;
        return show(error.name === "Error" ? error.message : "Przeglądarka nie może zapisać certyfikatu. Wybierz inny tryb.");
      }
    }
    pc = new RTCPeerConnection({ ...(identity ? { certificates: [identity] } : {}), iceServers: code.stun ? [{ urls: "stun:" + code.stun }] : [] });
    channel = pc.createDataChannel(LABEL);
    channel.binaryType = "arraybuffer";
    channel.onmessage = receive;
    channel.onclose = () => end("Połączenie zakończone.");
    channel.onopen = () => {
      if (phase !== "connecting") return;
      send(3, encoder.encode(code.secret + mode));
      clearTimeout(timer);
      timer = setTimeout(() => end("Komputer nie zatwierdził połączenia."), 40000);
      link("verifying");
      show("Czekam na zgodę komputera");
      screen("check");
    };
    pc.onconnectionstatechange = () => {
      if (pc.connectionState === "failed") end(phase === "live" ? "Utracono połączenie. Po zmianie sieci użyj nowego kodu." : nowhere);
      else if (phase === "live") {
        if (pc.connectionState === "connected") connected();
        else interrupted("Wznawiam połączenie…");
      }
    };
    const offer = await pc.createOffer();
    if (phase !== "connecting") return;
    el("code").textContent = comparison(offer.sdp);
    await pc.setLocalDescription(offer);
    if (phase !== "connecting") return;
    const remote = { type: "answer", sdp: answer(code, offer.sdp) };
    if (code.stun) {
      show("Szukam publicznego adresu telefonu…");
      for (let i = 0; i < 80 && pc.iceGatheringState !== "complete"; i++) {
        if (phase !== "connecting") return;
        await new Promise(resolve => setTimeout(resolve, 100));
      }
      if (phase !== "connecting") return;
      let response;
      try {
        response = await phoneAnswer(pc.localDescription.sdp, code.secret);
      } catch {
        return end("Brak publicznego adresu IPv4 telefonu. Sprawdź STUN lub użyj wspólnego Wi-Fi.");
      }
      if (phase !== "connecting") return;
      clearTimeout(timer);
      timer = setTimeout(() => end("Odpowiedź wygasła. Użyj nowego kodu."), 100000);
      el("response").value = response;
      show("Komputer czeka na odpowiedź");
      screen("reply");
      el("resume").onclick = async () => {
        if (phase !== "connecting") return;
        el("resume").onclick = null;
        el("response").value = "";
        screen("");
        show("Sprawdzam połączenie bezpośrednie…");
        clearTimeout(timer);
        timer = setTimeout(() => end(nowhere), 25000);
        try { await pc.setRemoteDescription(remote); } catch { end(nowhere); }
      };
      return;
    }
    await pc.setRemoteDescription(remote);
  } catch {
    end("Ta przeglądarka nie obsługuje połączenia. Użyj Safari, Chrome albo Firefoksa.");
  }
};

async function start() {
  if (!fragment) {
    if (location.protocol !== "https:" || window.self !== window.top)
      return show("Potrzebny kod QR z komputera");
    el("intro").textContent = "Na komputerze wybierz „Kopiuj kod zamiast QR”. Nie udostępniaj go innym.";
    el("manual").hidden = false;
    el("use").onclick = () => {
      if (phase !== "start") return;
      fragment = el("invite").value.trim();
      el("invite").value = "";
      if (!fragment) return;
      el("manual").hidden = true;
      start();
    };
    return show("Połącz kodem");
  }
  try {
    if (window.self !== window.top) throw Error("Untrusted page");
    if (!window.RTCPeerConnection) throw Error("No WebRTC");
    engine = await createEngine(await (await fetch("./peerweft.wasm")).arrayBuffer());
    if (phase !== "start") return;
    try {
      const restricted = fragment.startsWith("p.");
      code = invitation(restricted ? fragment.slice(2) : fragment, engine);
      code.restricted = restricted;
    } catch (error) {
      if (location.protocol !== "https:") throw error;
      fragment = "";
      await start();
      return show("Nieprawidłowy kod. Wklej całe zaproszenie.");
    }
    fragment = "";
    if (((code.stun || code.restricted) && location.protocol !== "https:") || !trusted(code, location)) throw Error("Untrusted page");
    phase = "ready";
    el("intro").textContent = "Połącz się tylko z komputerem, z którego pochodzi kod.";
    if (code.stun) {
      el("intro").textContent = "Po wybraniu połączenia serwer STUN " + code.stun +
        " pozna Twój adres IP. Kontynuuj tylko, jeśli ufasz temu serwerowi i komputerowi.";
      el("connect").textContent = "Zgadzam się i łączę";
    }
    if (code.restricted) {
      if (!canRemember) return end("To zaproszenie wymaga przeglądarki z zapisanym certyfikatem.");
      el("mode").querySelector('[value=".pin"]').hidden = false;
      el("mode").value = ".pin";
      el("mode").disabled = true;
      el("identity").open = true;
      el("intro").textContent += " To zaproszenie wymaga użycia zapisanego certyfikatu telefonu.";
    }
    el("connect").hidden = el("stop").hidden = false;
    show("Kod jednorazowy");
  } catch {
    end("Kod jest nieprawidłowy albo ta przeglądarka nie obsługuje połączenia. Zeskanuj nowy kod.");
  }
}
start();
