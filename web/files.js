const limit = 10*1024*1024, part = 16384;
const el = id => document.getElementById(id);
const progress = text => { el("progress").textContent = text; };
const hash = async data => Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", data)),
  b => b.toString(16).padStart(2,"0")).join("");

export function transfers(engine, channel, abort) {
  let offers = 0, total = 0;
  let state = "idle", data, flow, size, pos, boundary, digest, name, url;
  function send(tag, payload = new Uint8Array()) {
    const packet = new Uint8Array(9+payload.length);
    packet.set(engine.header(4, payload.length+1));
    packet[8] = tag.charCodeAt(0);
    packet.set(payload,9);
    channel.send(packet);
  }
  function begin() {
    if (++offers > 20 || (total += size) > 5*limit) throw Error("Session quota");
    flow = engine.transfer(size);
    boundary = flow.chunk;
    pos = 0;
    el("pick").disabled = true;
  }
  function step(n) {
    pos += n;
    if (pos === boundary) {
      flow.advance();
      boundary += flow.chunk;
      progress(Math.floor(100*pos/size) + "%");
    }
  }
  function reset(note) {
    data = flow = null;
    el("pick").disabled = false;
    el("decision").hidden = true;
    el("pick").value = "";
    state = "idle";
    progress(note);
  }
  el("pick").onchange = async () => {
    const file = el("pick").files[0];
    if (!file || state !== "idle") return;
    if (file.size > limit) return reset("Limit pliku to 10 MiB.");
    try {
      state = "hashing";
      size = file.size;
      begin();
      data = new Uint8Array(await file.arrayBuffer());
      digest = await hash(data);
      if (state !== "hashing") return;
      send("O",new TextEncoder().encode(JSON.stringify([file.name,size,digest])));
      state = "sending";
      progress("Czekam na zgodę komputera…");
    } catch { abort(); }
  };
  el("accept").onclick = () => {
    if (state !== "waiting") return;
    el("decision").hidden = true;
    state = "receiving";
    data = new Uint8Array(size);
    send("A");
  };
  el("refuse").onclick = () => {
    if (state !== "waiting") return;
    send("N");
    reset("Odrzucono plik.");
  };
  return {
    close() {
      if (url) URL.revokeObjectURL(url);
      reset("");
      state = "closed";
    },
    async receive(packet) {
      const tag = String.fromCharCode(packet[8]);
      const payload = packet.subarray(9);
      if (tag !== "O" && tag !== "D" && payload.length) throw Error();
      if (state === "idle" && tag === "O" && payload.length <= 2048) {
        const fields = JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(payload));
        if (!Array.isArray(fields) || fields.length !== 3) throw Error();
        [name,size,digest] = fields;
        if (typeof name !== "string" || !name || /[\\/\x00-\x1f]/.test(name) ||
            !Number.isSafeInteger(size) || size < 0 || size > limit ||
            typeof digest !== "string" || !/^[0-9a-f]{64}$/.test(digest)) throw Error();
        begin();
        state = "waiting";
        progress(name+" · "+size+" B");
        el("decision").hidden = false;
      } else if (state === "sending" && tag === "N" && pos === 0) {
        reset("Komputer odrzucił plik.");
      } else if (state === "sending" && tag === "A") {
        if (pos === size) {
          state = "receipt";
          send("E");
        } else {
          const chunk = data.subarray(pos,Math.min(boundary,pos+part));
          send("D",chunk);
          step(chunk.length);
        }
      } else if (state === "receiving" && tag === "D" && payload.length &&
                 payload.length === Math.min(part,boundary-pos)) {
        data.set(payload,pos);
        step(payload.length);
        send("A");
      } else if (state === "receiving" && tag === "E" && pos === size) {
        state = "checking";
        if (await hash(data) !== digest || state !== "checking") throw Error();
        flow.finish();
        if (url) URL.revokeObjectURL(url);
        url = URL.createObjectURL(new Blob([data],{type:"application/octet-stream"}));
        const link = el("download");
        link.href = url;
        link.download = name;
        link.textContent = "Pobierz · "+name;
        link.hidden = false;
        send("V");
        reset("Odebrano i sprawdzono plik. Pobierz go przed zamknięciem sesji.");
      } else if (state === "receipt" && tag === "V") {
        flow.finish();
        reset("Plik odebrany i sprawdzony.");
      } else throw Error();
    }
  };
}
