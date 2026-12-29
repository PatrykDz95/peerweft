// Private memory areas per Blood instance. Never return views into WASM.
const HASH = 104, WINDOW = 24, TRANSFER = 17, ROOM = 65536;

export async function createEngine(bytes) {
  const { instance } = await WebAssembly.instantiate(bytes);
  const api = instance.exports;
  api.__wasm_call_ctors();
  const alloc = n => {
    const at = api.blood_alloc(n, 8);
    if (!at) throw Error("Cannot allocate memory");
    return at;
  };
  // Memory can grow and detach older views, so make a view for each use.
  const view = (at, n) => new Uint8Array(api.memory.buffer, at, n);
  const ptr = alloc(8), room = alloc(ROOM);
  // One area for each direction, plus one for digests of whole buffers.
  const lanes = [0, 1, 2].map(() => alloc(HASH + WINDOW + TRANSFER));

  function hash(at) {
    const step = (op, n) => {
      if (!api.pw_hash(at, HASH, op, room, n)) throw Error("Hash failed");
    };
    step(0, 0);
    return {
      add(data) {
        for (let i = 0; i < data.length; i += ROOM) {
          const part = data.subarray(i, i + ROOM);
          view(room, part.length).set(part);
          step(1, part.length);
        }
      },
      finish() { step(2, 0); return view(at, 32).slice(); }
    };
  }
  function transfer(at, total) {
    if (!Number.isSafeInteger(total) || total < 0) throw Error("Invalid size");
    view(at, TRANSFER).fill(0);
    function step(event, value) {
      const result = Number(api.pw_step(at, TRANSFER, event, BigInt(value), 0n, 1));
      if (!result) throw Error("Invalid transfer");
      return result;
    }
    let next = step(1, total);
    return {
      get chunk() { return next > 262144 ? 0 : next; },
      advance() { next = step(2, next); },
      finish() { if (step(3, 1) !== 262146) throw Error("Incomplete"); }
    };
  }
  return Object.freeze({
    validGuestCode(text) {
      if (typeof text !== "string" || text.length > 131) return false;
      const bytes = new TextEncoder().encode(text);
      try {
        view(room, bytes.length).set(bytes);
        return api.pw_guest_code(room, bytes.length) === 1;
      } finally {
        view(room, bytes.length).fill(0);
        bytes.fill(0);
      }
    },
    header(kind, size) {
      if (!Number.isInteger(kind) || kind < 0 || kind > 255 ||
          !Number.isSafeInteger(size) || size < 0) return null;
      return api.pw_frame(kind, BigInt(size), ptr, 8) ? view(ptr, 8).slice() : null;
    },
    size(header) {
      if (!(header instanceof Uint8Array) || header.length !== 8) return 0;
      view(ptr, 8).set(header);
      return Number(api.pw_size(ptr, 8));
    },
    // Works without a secure context, unlike crypto.subtle.
    sha256(data) {
      const h = hash(lanes[2]);
      h.add(data);
      return h.finish();
    },
    // Rules for one file. Starting another in the same direction ends this one.
    file(direction, total) {
      const at = lanes[direction];
      const digest = hash(at), flow = transfer(at + HASH + WINDOW, total);
      view(at + HASH, WINDOW).fill(0);
      let pos = 0, boundary = flow.chunk;
      return {
        get pos() { return pos; },
        // What remains of the current Blood chunk. A part must not cross it.
        get left() { return boundary - pos; },
        window(op, n = 0) {
          return Number(api.pw_flow(at + HASH, WINDOW, op, BigInt(n)));
        },
        add(data) {
          if (!data.length || data.length > boundary - pos) throw Error("Invalid part");
          digest.add(data);
          pos += data.length;
          if (pos === boundary) {
            flow.advance();
            boundary += flow.chunk;
          }
        },
        prefix() {
          const saved = view(at, HASH).slice();
          try { return digest.finish(); }
          finally { view(at, HASH).set(saved); }
        },
        digest: () => digest.finish(),
        finish: () => flow.finish()
      };
    }
  });
}
