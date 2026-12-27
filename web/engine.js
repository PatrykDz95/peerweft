// One private scratch area per Blood instance. Never return views into WASM.
export async function createEngine(bytes) {
  const { instance } = await WebAssembly.instantiate(bytes);
  const api = instance.exports;
  api.__wasm_call_ctors();
  const ptr = api.blood_alloc(8, 8);
  if (!ptr) throw new Error("Cannot allocate frame header");
  const scratch = () => new Uint8Array(api.memory.buffer, ptr, 8);
  return Object.freeze({
    header(kind, size) {
      if (!Number.isInteger(kind) || kind < 0 || kind > 255 ||
          !Number.isSafeInteger(size) || size < 0) return null;
      return api.pw_frame(kind, BigInt(size), ptr, 8) ? scratch().slice() : null;
    },
    size(header) {
      if (!(header instanceof Uint8Array) || header.length !== 8) return 0;
      scratch().set(header);
      return Number(api.pw_size(ptr, 8));
    },
  });
}
