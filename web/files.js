// The browser end of guest_files.py. Both directions work at the same time and
// carry one file each. A packet is a tag, the sender's file number and a body.
export const PART = 16384, TO_COMPUTER = 4 * 2 ** 30, TO_PHONE = 200 * 2 ** 20;
// Received files stay in browser memory until the person removes them.
export const HELD = 500 * 2 ** 20;
const [ROOM, SENT, CREDIT, RECEIVED, CONSUMED] = [0, 1, 2, 3, 4];
const encoder = new TextEncoder(), decoder = new TextDecoder("utf-8", { fatal: true });
const same = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);

// Bytes per second over the last few seconds, from the bytes that really moved.
// 0 means unknown: too early, finished or stalled.
export function meter(now = () => performance.now()) {
  const SPAN = 4000, STALL = 2500;
  let points = [];
  return {
    add(pos) {
      const time = now(), last = points.at(-1);
      if (last && pos < last.pos) points = [];
      // Many packets per second. Ten points a second are enough.
      if (points.length > 1 && time - points.at(-2).time < 100) points.pop();
      points.push({ pos, time });
      while (points.length > 2 && time - points[0].time > SPAN) points.shift();
    },
    rate() {
      const time = now(), first = points[0], last = points.at(-1);
      if (!last || time - last.time > STALL || last.time - first.time < 500) return 0;
      return (last.pos - first.pos) * 1000 / (last.time - first.time);
    }
  };
}

// send(packet) queues bytes. emit(kind, file, value) updates the page.
export function transfers(engine, send, emit) {
  const queue = [];
  let out = null, into = null, count = 0, pumping = false, all = false, held = 0, closed = false;

  function packet(tag, number, body = new Uint8Array()) {
    const bytes = new Uint8Array(2 + body.length);
    bytes[0] = tag.charCodeAt(0);
    bytes[1] = number;
    bytes.set(body, 2);
    send(bytes);
  }

  function offer() {
    while (!out && queue.length) {
      const file = queue.shift();
      if (file.size > TO_COMPUTER) {
        emit("unsuitable", file);
        continue;
      }
      out = Object.assign(file, { state: "offered", number: ++count % 256 });
      packet("O", file.number, encoder.encode(JSON.stringify(file.resume ? [file.name, file.size, "resume"] : [file.name, file.size])));
      emit("offered", file);
    }
  }
  function leave(kind) {
    const file = out;
    out = null;
    file.state = "done";
    file.block = file.blob = null;
    emit(kind, file);
    offer();
  }
  function abandon(kind) {
    packet("C", out.number);
    leave(kind);
  }
  async function pump() {
    if (pumping) return;
    pumping = true;
    try {
      while (!closed && out?.state === "sending") {
        const file = out, { rules } = file;
        if (rules.pos === file.size) {
          file.state = "receipt";
          packet("E", file.number, rules.digest());
          break;
        }
        const room = Math.min(rules.window(ROOM), rules.left);
        if (!room) break;
        if (file.at === file.block.length) {
          const size = rules.left;
          let block = null;
          try {
            block = new Uint8Array(await file.blob.slice(rules.pos, rules.pos + size).arrayBuffer());
          } catch { /* The file was changed or removed. */ }
          // The person may have cancelled during the read.
          if (closed || out !== file) continue;
          if (block?.length !== size) {
            abandon("failed");
            continue;
          }
          file.block = block;
          file.at = 0;
        }
        const data = file.block.subarray(file.at, file.at + room);
        file.at += data.length;
        if (!rules.window(SENT, data.length)) throw Error("Window");
        rules.add(data);
        packet("D", file.number, data);
        emit("progress", file, rules.pos);
      }
    } finally {
      pumping = false;
    }
  }

  function refuse(kind) {
    const file = into;
    into = null;
    packet("N", file.number);
    emit(kind, file);
  }
  function offered(number, body) {
    if (into || body.length > 4096) throw Error("Unexpected offer");
    const fields = JSON.parse(decoder.decode(body));
    if (!Array.isArray(fields) || fields.length !== 2) throw Error("Invalid offer");
    const [name, size] = fields;
    if (typeof name !== "string" || !name || name.length > 255 || /[\\/\x00-\x1f]/.test(name) ||
        !Number.isSafeInteger(size) || size < 0 || size > TO_PHONE) throw Error("Invalid offer");
    into = { name, size, number, state: "asked", incoming: true };
    if (held + size > HELD) refuse("full");
    else if (all) decide(true);
    else emit("asked", into);
  }
  function decide(answer) {
    if (into?.state !== "asked") return;
    if (!answer) return refuse("refused");
    all ||= answer === "all";
    Object.assign(into, { state: "receiving", rules: engine.file(1, into.size), parts: [], blocks: [] });
    packet("Y", into.number);
    emit("progress", into, 0);
  }
  function part(body) {
    const { rules } = into;
    if (!body.length || !rules.window(RECEIVED, body.length)) throw Error("Invalid part");
    rules.add(body);
    into.parts.push(body);
    if (rules.pos % 262144 === 0 || rules.pos === into.size) {
      // The browser may move finished blocks out of memory.
      into.blocks.push(new Blob(into.parts));
      into.parts = [];
    }
    const credit = rules.window(CONSUMED, body.length);
    if (credit) packet("K", into.number, encoder.encode(String(credit)));
    emit("progress", into, rules.pos);
  }
  function finished(body) {
    const file = into;
    if (file.rules.pos !== file.size || !same(body, file.rules.digest())) throw Error("Wrong digest");
    file.rules.finish();
    into = null;
    held += file.size;
    packet("V", file.number);
    emit("received", file, file.blocks);
    file.blocks = null;
  }

  return {
    add(files, resume = false, batch = null) {
      for (const blob of files) {
        const file = { blob, resume, batch, name: blob.name, size: blob.size, block: [], at: 0 };
        queue.push(file);
        emit("queued", file);
      }
      offer();
    },
    decide,
    // One file from either direction, or one that has not started yet.
    cancel(file) {
      const at = queue.indexOf(file);
      if (at >= 0) {
        queue.splice(at, 1);
        emit("stopped", file);
      } else if (file === out) abandon("stopped");
      else if (file === into) refuse("stopped");
    },
    forget(file) { held -= file.size; },
    close() {
      closed = true;
      queue.length = 0;
      out = into = null;
    },
    async receive(bytes) {
      if (closed) return;
      if (bytes.length < 2) throw Error("Short packet");
      const tag = String.fromCharCode(bytes[0]), number = bytes[1], body = bytes.subarray(2);
      if (tag === "O") offered(number, body);
      else if ("DEC".includes(tag)) {
        // Late packets of a file that was cancelled here.
        if (into?.number !== number) return;
        if (tag === "C") {
          const file = into;
          into = null;
          emit("stopped", file);
        } else if (into.state !== "receiving") throw Error("Not accepted");
        else if (tag === "D") part(body);
        else finished(body);
      } else if ("YNKV".includes(tag)) {
        if (out?.number !== number) return;
        if (tag === "N") leave(out.state === "offered" ? "declined" : "stopped");
        else if (tag === "Y" && out.state === "offered") {
          out.rules = engine.file(0, out.size);
          if (body.length) {
            const file = out;
            if (!file.resume || body.length !== 36) throw Error("Unexpected resume");
            const offset = new DataView(body.buffer, body.byteOffset, 4).getUint32(0);
            if (!offset || offset >= file.size || offset % 262144) throw Error("Invalid offset");
            file.state = "checking";
            emit("checking", file, offset);
            while (file.rules.pos < offset) {
              const start = file.rules.pos;
              let chunk;
              try {
                chunk = new Uint8Array(await file.blob.slice(start, start + 262144).arrayBuffer());
              } catch { /* Treat an unreadable prefix as a cancelled upload. */ }
              if (closed || out !== file) return;
              if (chunk?.length !== 262144) return abandon("failed");
              file.rules.add(chunk);
            }
            if (!same(file.rules.prefix(), body.subarray(4))) return abandon("changed");
          }
          out.state = "sending";
          await pump();
        } else if (tag === "K" && ["sending", "receipt"].includes(out.state)) {
          const credit = decoder.decode(body);
          if (!/^[1-9][0-9]{0,6}$/.test(credit) || !out.rules.window(CREDIT, Number(credit))) {
            throw Error("Invalid credit");
          }
          await pump();
        } else if (tag === "V" && out.state === "receipt") {
          out.rules.finish();
          leave("sent");
        } else throw Error("Unexpected reply");
      } else throw Error("Unknown packet");
    }
  };
}
