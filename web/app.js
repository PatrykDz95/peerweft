import {transfers} from "./files.js";
import {createEngine} from "./engine.js";
import {invitation, comparison} from "./guest.js";

const el = id => document.getElementById(id);
const show = text => { el("status").textContent = text; };
let fragment = location.hash.slice(1);
history.replaceState(null, "", location.pathname);
let files, pc, channel, ticket, engine, timer, ended = false, verified = false;

function end(reason) {
  if (ended) return;
  ended = true;
  clearTimeout(timer);
  fragment = "";
  el("code").textContent = "";
  ticket?.close();
  files?.close();
  pc?.close();
  for (const id of ["live", "exchange", "start", "stop"]) el(id).hidden = true;
  for (const id of ["message", "offer", "answer"]) el(id).value = "";
  el("history").replaceChildren();
  show(reason);
}
el("stop").onclick = () => end("Sesja zakończona.");
addEventListener("pagehide", () => end("Zeskanuj nowy kod QR."));

function log(text, mine = false) {
  const box = el("history"), row = document.createElement("p");
  row.textContent = text;
  if (mine) row.className = "mine";
  box.append(row);
  if (box.children.length > 50) box.firstChild.remove();
  box.scrollTop = box.scrollHeight;
}
function send(text) {
  const bytes = new TextEncoder().encode(text);
  const h = engine.header(3, bytes.length);
  if (!h || channel.readyState !== "open" || channel.bufferedAmount > 65536) return false;
  const packet = new Uint8Array(8+bytes.length);
  packet.set(h); packet.set(bytes,8);
  channel.send(packet);
  return true;
}
function receive(event) {
  try {
    if (ended) return;
    if (!(event.data instanceof ArrayBuffer) || event.data.byteLength > 16393) throw Error();
    const data = new Uint8Array(event.data);
    if (data.length < 9 || engine.size(data.subarray(0,8)) !== data.length-8) throw Error();
    if (verified && data[3] === 4) {
      files.receive(data).catch(() => end("Przerwano transfer."));
      return;
    }
    if (data[3] !== 3) throw Error();
    const text = new TextDecoder("utf-8",{fatal:true}).decode(data.subarray(8));
    if (verified) return log(text);
    if (text !== "pong") throw Error();
    files = transfers(engine,channel,() => end("Przerwano transfer."));
    verified = true;
    clearTimeout(timer);
    timer = setTimeout(() => end("Sesja wygasła po 15 minutach."), 900000);
    el("live").hidden = false;
    show("Połączono bezpośrednio · WebRTC");
  } catch { end("Nieprawidłowe dane. Sesja zamknięta."); }
}
document.querySelector("form").onsubmit = event => {
  event.preventDefault();
  const field = el("message");
  if (verified && field.value.trim() && send(field.value)) {
    log(field.value,true);
    field.value = "";
  }
};
el("create").onclick = async () => {
  el("create").disabled = true;
  try {
    pc = new RTCPeerConnection({iceServers:[]});
    channel = pc.createDataChannel("peerweft-guest-v1");
    channel.binaryType = "arraybuffer";
    channel.onmessage = receive;
    channel.onopen = () => send("ping");
    channel.onclose = () => end("Połączenie zakończone.");
    pc.onconnectionstatechange = () => {
      if (pc.connectionState === "failed") end("Nie znaleziono trasy. Sprawdź wspólną sieć Wi-Fi.");
    };
    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    const token = await ticket.offer(offer.sdp);
    if (ended) return;
    el("code").textContent = await comparison(token);
    if (ended) return;
    el("offer").value = token;
    el("start").hidden = true;
    el("exchange").hidden = false;
    show("Oczekiwanie na odpowiedź");
  } catch { end("Nie udało się utworzyć oferty. Zeskanuj nowy kod."); }
};
el("copy").onclick = async () => {
  try { await navigator.clipboard.writeText(el("offer").value); show("Skopiowano ofertę"); }
  catch { el("offer").select(); show("Skopiuj zaznaczony tekst ręcznie."); }
};
el("connect").onclick = async () => {
  el("connect").disabled = true;
  try {
    const sdp = await ticket.answer(el("answer").value.trim(), true);
    el("exchange").hidden = true;
    el("offer").value = el("answer").value = "";
    show("Sprawdzanie połączenia…");
    await pc.setRemoteDescription({type:"answer",sdp});
  } catch {
    el("connect").disabled = false;
    if (!ended) show("Nieprawidłowa odpowiedź. Sprawdź zaproszenie.");
  }
};

async function start() {
  if (!fragment) return show("Potrzebny kod QR z komputera");
  try {
    if (window.self !== window.top || location.protocol !== "https:") throw Error();
    ticket = await invitation(fragment);
    timer = setTimeout(() => end("Zaproszenie wygasło."), Number(fragment.split(".")[0])*1000-Date.now());
    fragment = "";
    engine = await createEngine(await (await fetch("./peerweft.wasm")).arrayBuffer());
    if (ended || !window.RTCPeerConnection) throw Error();
    el("intro").textContent = "Utwórz ofertę tylko dla komputera, którego kod skanujesz. Oba urządzenia powinny być w tej samej sieci Wi-Fi.";
    el("create").disabled = false;
    el("stop").hidden = false;
    show("Zaproszenie jednorazowe");
  } catch { end("Sprawdź kod QR, połączenie HTTPS i obsługę WebRTC."); }
}
start();
