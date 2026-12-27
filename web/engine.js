// One private scratch area per Blood instance. Never return views into WASM.
export async function createEngine(bytes) {
  const { instance } = await WebAssembly.instantiate(bytes);
  const api = instance.exports;
  api.__wasm_call_ctors();
  const ptr = api.blood_alloc(32, 8);
  if (!ptr) throw new Error("Cannot allocate frame header");
  // Hash state, then room for one part of the data.
  const room = 65536, state = api.blood_alloc(104 + room, 8);
  if (!state) throw new Error("Cannot allocate hash state");
  const scratch = () => new Uint8Array(api.memory.buffer, ptr, 8);
  return Object.freeze({
    header(kind, size) {
      if (!Number.isInteger(kind) || kind < 0 || kind > 255 ||
          !Number.isSafeInteger(size) || size < 0) return null;
      return api.pw_frame(kind, BigInt(size), ptr, 8) ? scratch().slice() : null;
    },
    transfer(total) {
      if (!Number.isSafeInteger(total) || total < 0) throw Error("Invalid size");
      const record = new Uint8Array(api.memory.buffer, ptr + 8, 17);
      record.fill(0);
      function step(event, value) {
        const result = Number(api.pw_step(ptr+8,17,event,BigInt(value),0n,1));
        if (!result) throw Error("Invalid transfer");
        return result;
      }
      let next = step(1,total);
      return {
        get chunk() { return next >= 262145 ? 0 : next; },
        advance() { next = step(2,next); },
        finish() { if (step(3,1) !== 262146) throw Error("Incomplete"); }
      };
    },
    // Works without a secure context, unlike crypto.subtle.
    sha256(data) {
      const view = (at, n) => new Uint8Array(api.memory.buffer, at, n);
      const step = (op, n) => {
        if (!api.pw_hash(state, 104, op, state + 104, n)) throw Error("Hash failed");
      };
      step(0, 0);
      for (let at = 0; at < data.length; at += room) {
        const part = data.subarray(at, at + room);
        view(state + 104, part.length).set(part);
        step(1, part.length);
      }
      step(2, 0);
      return Array.from(view(state, 32), b => b.toString(16).padStart(2, "0")).join("");
    },
    size(header) {
      if (!(header instanceof Uint8Array) || header.length !== 8) return 0;
      scratch().set(header);
      return Number(api.pw_size(ptr, 8));
    },
  });
}
