var Ai = Object.defineProperty;
var ki = (t, e, n) => e in t ? Ai(t, e, { enumerable: !0, configurable: !0, writable: !0, value: n }) : t[e] = n;
var ct = (t, e, n) => ki(t, typeof e != "symbol" ? e + "" : e, n);
const Pe = typeof globalThis == "object" && "crypto" in globalThis ? globalThis.crypto : void 0;
/*! noble-hashes - MIT License (c) 2022 Paul Miller (paulmillr.com) */
const bn = (t) => t instanceof Uint8Array, Ge = (t) => new DataView(t.buffer, t.byteOffset, t.byteLength), rt = (t, e) => t << 32 - e | t >>> e, Si = new Uint8Array(new Uint32Array([287454020]).buffer)[0] === 68;
if (!Si)
  throw new Error("Non little-endian hardware is not supported");
const _i = Array.from({ length: 256 }, (t, e) => e.toString(16).padStart(2, "0"));
function K(t) {
  if (!bn(t))
    throw new Error("Uint8Array expected");
  let e = "";
  for (let n = 0; n < t.length; n++)
    e += _i[t[n]];
  return e;
}
function Z(t) {
  if (typeof t != "string")
    throw new Error("hex string expected, got " + typeof t);
  const e = t.length;
  if (e % 2)
    throw new Error("padded hex string expected, got unpadded hex of length " + e);
  const n = new Uint8Array(e / 2);
  for (let r = 0; r < n.length; r++) {
    const o = r * 2, i = t.slice(o, o + 2), s = Number.parseInt(i, 16);
    if (Number.isNaN(s) || s < 0)
      throw new Error("Invalid byte sequence");
    n[r] = s;
  }
  return n;
}
function Ti(t) {
  if (typeof t != "string")
    throw new Error(`utf8ToBytes expected string, got ${typeof t}`);
  return new Uint8Array(new TextEncoder().encode(t));
}
function ee(t) {
  if (typeof t == "string" && (t = Ti(t)), !bn(t))
    throw new Error(`expected Uint8Array, got ${typeof t}`);
  return t;
}
function we(...t) {
  const e = new Uint8Array(t.reduce((r, o) => r + o.length, 0));
  let n = 0;
  return t.forEach((r) => {
    if (!bn(r))
      throw new Error("Uint8Array expected");
    e.set(r, n), n += r.length;
  }), e;
}
let Tr = class {
  // Safe version that clones internal state
  clone() {
    return this._cloneInto();
  }
};
function Br(t) {
  const e = (r) => t().update(ee(r)).digest(), n = t();
  return e.outputLen = n.outputLen, e.blockLen = n.blockLen, e.create = () => t(), e;
}
function St(t = 32) {
  if (Pe && typeof Pe.getRandomValues == "function")
    return Pe.getRandomValues(new Uint8Array(t));
  throw new Error("crypto.getRandomValues must be defined");
}
function or(t) {
  if (!Number.isSafeInteger(t) || t < 0)
    throw new Error(`Wrong positive integer: ${t}`);
}
function Lr(t, ...e) {
  if (!(t instanceof Uint8Array))
    throw new Error("Expected Uint8Array");
  if (e.length > 0 && !e.includes(t.length))
    throw new Error(`Expected Uint8Array of length ${e}, not of length=${t.length}`);
}
function Bi(t) {
  if (typeof t != "function" || typeof t.create != "function")
    throw new Error("Hash should be wrapped by utils.wrapConstructor");
  or(t.outputLen), or(t.blockLen);
}
function ue(t, e = !0) {
  if (t.destroyed)
    throw new Error("Hash instance has been destroyed");
  if (e && t.finished)
    throw new Error("Hash#digest() has already been called");
}
function Li(t, e) {
  Lr(t);
  const n = e.outputLen;
  if (t.length < n)
    throw new Error(`digestInto() expects output buffer of length at least ${n}`);
}
const je = typeof globalThis == "object" && "crypto" in globalThis ? globalThis.crypto : void 0;
/*! noble-hashes - MIT License (c) 2022 Paul Miller (paulmillr.com) */
const Ir = (t) => t instanceof Uint8Array, qe = (t) => new DataView(t.buffer, t.byteOffset, t.byteLength), ot = (t, e) => t << 32 - e | t >>> e, Ii = new Uint8Array(new Uint32Array([287454020]).buffer)[0] === 68;
if (!Ii)
  throw new Error("Non little-endian hardware is not supported");
function Ni(t) {
  if (typeof t != "string")
    throw new Error(`utf8ToBytes expected string, got ${typeof t}`);
  return new Uint8Array(new TextEncoder().encode(t));
}
function mn(t) {
  if (typeof t == "string" && (t = Ni(t)), !Ir(t))
    throw new Error(`expected Uint8Array, got ${typeof t}`);
  return t;
}
function $i(...t) {
  const e = new Uint8Array(t.reduce((r, o) => r + o.length, 0));
  let n = 0;
  return t.forEach((r) => {
    if (!Ir(r))
      throw new Error("Uint8Array expected");
    e.set(r, n), n += r.length;
  }), e;
}
class Nr {
  // Safe version that clones internal state
  clone() {
    return this._cloneInto();
  }
}
function Oi(t) {
  const e = (r) => t().update(mn(r)).digest(), n = t();
  return e.outputLen = n.outputLen, e.blockLen = n.blockLen, e.create = () => t(), e;
}
function $r(t = 32) {
  if (je && typeof je.getRandomValues == "function")
    return je.getRandomValues(new Uint8Array(t));
  throw new Error("crypto.getRandomValues must be defined");
}
function Ri(t, e, n, r) {
  if (typeof t.setBigUint64 == "function")
    return t.setBigUint64(e, n, r);
  const o = BigInt(32), i = BigInt(4294967295), s = Number(n >> o & i), c = Number(n & i), a = r ? 4 : 0, f = r ? 0 : 4;
  t.setUint32(e + a, s, r), t.setUint32(e + f, c, r);
}
let Ui = class extends Nr {
  constructor(e, n, r, o) {
    super(), this.blockLen = e, this.outputLen = n, this.padOffset = r, this.isLE = o, this.finished = !1, this.length = 0, this.pos = 0, this.destroyed = !1, this.buffer = new Uint8Array(e), this.view = qe(this.buffer);
  }
  update(e) {
    ue(this);
    const { view: n, buffer: r, blockLen: o } = this;
    e = mn(e);
    const i = e.length;
    for (let s = 0; s < i; ) {
      const c = Math.min(o - this.pos, i - s);
      if (c === o) {
        const a = qe(e);
        for (; o <= i - s; s += o)
          this.process(a, s);
        continue;
      }
      r.set(e.subarray(s, s + c), this.pos), this.pos += c, s += c, this.pos === o && (this.process(n, 0), this.pos = 0);
    }
    return this.length += e.length, this.roundClean(), this;
  }
  digestInto(e) {
    ue(this), Li(e, this), this.finished = !0;
    const { buffer: n, view: r, blockLen: o, isLE: i } = this;
    let { pos: s } = this;
    n[s++] = 128, this.buffer.subarray(s).fill(0), this.padOffset > o - s && (this.process(r, 0), s = 0);
    for (let u = s; u < o; u++)
      n[u] = 0;
    Ri(r, o - 8, BigInt(this.length * 8), i), this.process(r, 0);
    const c = qe(e), a = this.outputLen;
    if (a % 4)
      throw new Error("_sha2: outputLen should be aligned to 32bit");
    const f = a / 4, l = this.get();
    if (f > l.length)
      throw new Error("_sha2: outputLen bigger than state");
    for (let u = 0; u < f; u++)
      c.setUint32(4 * u, l[u], i);
  }
  digest() {
    const { buffer: e, outputLen: n } = this;
    this.digestInto(e);
    const r = e.slice(0, n);
    return this.destroy(), r;
  }
  _cloneInto(e) {
    e || (e = new this.constructor()), e.set(...this.get());
    const { blockLen: n, buffer: r, length: o, finished: i, destroyed: s, pos: c } = this;
    return e.length = o, e.pos = c, e.finished = i, e.destroyed = s, o % n && e.buffer.set(r), e;
  }
};
const Ci = (t, e, n) => t & e ^ ~t & n, Hi = (t, e, n) => t & e ^ t & n ^ e & n, Mi = /* @__PURE__ */ new Uint32Array([
  1116352408,
  1899447441,
  3049323471,
  3921009573,
  961987163,
  1508970993,
  2453635748,
  2870763221,
  3624381080,
  310598401,
  607225278,
  1426881987,
  1925078388,
  2162078206,
  2614888103,
  3248222580,
  3835390401,
  4022224774,
  264347078,
  604807628,
  770255983,
  1249150122,
  1555081692,
  1996064986,
  2554220882,
  2821834349,
  2952996808,
  3210313671,
  3336571891,
  3584528711,
  113926993,
  338241895,
  666307205,
  773529912,
  1294757372,
  1396182291,
  1695183700,
  1986661051,
  2177026350,
  2456956037,
  2730485921,
  2820302411,
  3259730800,
  3345764771,
  3516065817,
  3600352804,
  4094571909,
  275423344,
  430227734,
  506948616,
  659060556,
  883997877,
  958139571,
  1322822218,
  1537002063,
  1747873779,
  1955562222,
  2024104815,
  2227730452,
  2361852424,
  2428436474,
  2756734187,
  3204031479,
  3329325298
]), vt = /* @__PURE__ */ new Uint32Array([
  1779033703,
  3144134277,
  1013904242,
  2773480762,
  1359893119,
  2600822924,
  528734635,
  1541459225
]), Et = /* @__PURE__ */ new Uint32Array(64);
let Pi = class extends Ui {
  constructor() {
    super(64, 32, 8, !1), this.A = vt[0] | 0, this.B = vt[1] | 0, this.C = vt[2] | 0, this.D = vt[3] | 0, this.E = vt[4] | 0, this.F = vt[5] | 0, this.G = vt[6] | 0, this.H = vt[7] | 0;
  }
  get() {
    const { A: e, B: n, C: r, D: o, E: i, F: s, G: c, H: a } = this;
    return [e, n, r, o, i, s, c, a];
  }
  // prettier-ignore
  set(e, n, r, o, i, s, c, a) {
    this.A = e | 0, this.B = n | 0, this.C = r | 0, this.D = o | 0, this.E = i | 0, this.F = s | 0, this.G = c | 0, this.H = a | 0;
  }
  process(e, n) {
    for (let u = 0; u < 16; u++, n += 4)
      Et[u] = e.getUint32(n, !1);
    for (let u = 16; u < 64; u++) {
      const y = Et[u - 15], h = Et[u - 2], g = ot(y, 7) ^ ot(y, 18) ^ y >>> 3, d = ot(h, 17) ^ ot(h, 19) ^ h >>> 10;
      Et[u] = d + Et[u - 7] + g + Et[u - 16] | 0;
    }
    let { A: r, B: o, C: i, D: s, E: c, F: a, G: f, H: l } = this;
    for (let u = 0; u < 64; u++) {
      const y = ot(c, 6) ^ ot(c, 11) ^ ot(c, 25), h = l + y + Ci(c, a, f) + Mi[u] + Et[u] | 0, d = (ot(r, 2) ^ ot(r, 13) ^ ot(r, 22)) + Hi(r, o, i) | 0;
      l = f, f = a, a = c, c = s + h | 0, s = i, i = o, o = r, r = h + d | 0;
    }
    r = r + this.A | 0, o = o + this.B | 0, i = i + this.C | 0, s = s + this.D | 0, c = c + this.E | 0, a = a + this.F | 0, f = f + this.G | 0, l = l + this.H | 0, this.set(r, o, i, s, c, a, f, l);
  }
  roundClean() {
    Et.fill(0);
  }
  destroy() {
    this.set(0, 0, 0, 0, 0, 0, 0, 0), this.buffer.fill(0);
  }
};
const Ye = /* @__PURE__ */ Oi(() => new Pi());
/*! noble-curves - MIT License (c) 2022 Paul Miller (paulmillr.com) */
BigInt(0);
const Gi = BigInt(1), ji = BigInt(2), be = (t) => t instanceof Uint8Array, qi = /* @__PURE__ */ Array.from({ length: 256 }, (t, e) => e.toString(16).padStart(2, "0"));
function Vt(t) {
  if (!be(t))
    throw new Error("Uint8Array expected");
  let e = "";
  for (let n = 0; n < t.length; n++)
    e += qi[t[n]];
  return e;
}
function vn(t) {
  if (typeof t != "string")
    throw new Error("hex string expected, got " + typeof t);
  return BigInt(t === "" ? "0" : `0x${t}`);
}
function ne(t) {
  if (typeof t != "string")
    throw new Error("hex string expected, got " + typeof t);
  const e = t.length;
  if (e % 2)
    throw new Error("padded hex string expected, got unpadded hex of length " + e);
  const n = new Uint8Array(e / 2);
  for (let r = 0; r < n.length; r++) {
    const o = r * 2, i = t.slice(o, o + 2), s = Number.parseInt(i, 16);
    if (Number.isNaN(s) || s < 0)
      throw new Error("Invalid byte sequence");
    n[r] = s;
  }
  return n;
}
function J(t) {
  return vn(Vt(t));
}
function En(t) {
  if (!be(t))
    throw new Error("Uint8Array expected");
  return vn(Vt(Uint8Array.from(t).reverse()));
}
function Bt(t, e) {
  return ne(t.toString(16).padStart(e * 2, "0"));
}
function xn(t, e) {
  return Bt(t, e).reverse();
}
function W(t, e, n) {
  let r;
  if (typeof e == "string")
    try {
      r = ne(e);
    } catch (i) {
      throw new Error(`${t} must be valid hex string, got "${e}". Cause: ${i}`);
    }
  else if (be(e))
    r = Uint8Array.from(e);
  else
    throw new Error(`${t} must be hex string or Uint8Array`);
  const o = r.length;
  if (typeof n == "number" && o !== n)
    throw new Error(`${t} expected ${n} bytes, got ${o}`);
  return r;
}
function Pt(...t) {
  const e = new Uint8Array(t.reduce((r, o) => r + o.length, 0));
  let n = 0;
  return t.forEach((r) => {
    if (!be(r))
      throw new Error("Uint8Array expected");
    e.set(r, n), n += r.length;
  }), e;
}
const An = (t) => (ji << BigInt(t - 1)) - Gi, Ke = (t) => new Uint8Array(t), ir = (t) => Uint8Array.from(t);
function Or(t, e, n) {
  if (typeof t != "number" || t < 2)
    throw new Error("hashLen must be a number");
  if (typeof e != "number" || e < 2)
    throw new Error("qByteLen must be a number");
  if (typeof n != "function")
    throw new Error("hmacFn must be a function");
  let r = Ke(t), o = Ke(t), i = 0;
  const s = () => {
    r.fill(1), o.fill(0), i = 0;
  }, c = (...u) => n(o, r, ...u), a = (u = Ke()) => {
    o = c(ir([0]), u), r = c(), u.length !== 0 && (o = c(ir([1]), u), r = c());
  }, f = () => {
    if (i++ >= 1e3)
      throw new Error("drbg: tried 1000 values");
    let u = 0;
    const y = [];
    for (; u < e; ) {
      r = c();
      const h = r.slice();
      y.push(h), u += r.length;
    }
    return Pt(...y);
  };
  return (u, y) => {
    s(), a(u);
    let h;
    for (; !(h = y(f())); )
      a();
    return s(), h;
  };
}
const Ki = {
  bigint: (t) => typeof t == "bigint",
  function: (t) => typeof t == "function",
  boolean: (t) => typeof t == "boolean",
  string: (t) => typeof t == "string",
  stringOrUint8Array: (t) => typeof t == "string" || t instanceof Uint8Array,
  isSafeInteger: (t) => Number.isSafeInteger(t),
  array: (t) => Array.isArray(t),
  field: (t, e) => e.Fp.isValid(t),
  hash: (t) => typeof t == "function" && Number.isSafeInteger(t.outputLen)
};
function se(t, e, n = {}) {
  const r = (o, i, s) => {
    const c = Ki[i];
    if (typeof c != "function")
      throw new Error(`Invalid validator "${i}", expected function`);
    const a = t[o];
    if (!(s && a === void 0) && !c(a, t))
      throw new Error(`Invalid param ${String(o)}=${a} (${typeof a}), expected ${i}`);
  };
  for (const [o, i] of Object.entries(e))
    r(o, i, !1);
  for (const [o, i] of Object.entries(n))
    r(o, i, !0);
  return t;
}
const Di = /* @__PURE__ */ Object.freeze(/* @__PURE__ */ Object.defineProperty({
  __proto__: null,
  bitMask: An,
  bytesToHex: Vt,
  bytesToNumberBE: J,
  bytesToNumberLE: En,
  concatBytes: Pt,
  createHmacDrbg: Or,
  ensureBytes: W,
  hexToBytes: ne,
  hexToNumber: vn,
  numberToBytesBE: Bt,
  numberToBytesLE: xn,
  validateObject: se
}, Symbol.toStringTag, { value: "Module" }));
/*! noble-curves - MIT License (c) 2022 Paul Miller (paulmillr.com) */
const z = BigInt(0), D = BigInt(1), Rt = BigInt(2), zi = BigInt(3), Xe = BigInt(4), sr = BigInt(5), ar = BigInt(8);
BigInt(9);
BigInt(16);
function V(t, e) {
  const n = t % e;
  return n >= z ? n : e + n;
}
function Vi(t, e, n) {
  if (n <= z || e < z)
    throw new Error("Expected power/modulo > 0");
  if (n === D)
    return z;
  let r = D;
  for (; e > z; )
    e & D && (r = r * t % n), t = t * t % n, e >>= D;
  return r;
}
function X(t, e, n) {
  let r = t;
  for (; e-- > z; )
    r *= r, r %= n;
  return r;
}
function Qe(t, e) {
  if (t === z || e <= z)
    throw new Error(`invert: expected positive integers, got n=${t} mod=${e}`);
  let n = V(t, e), r = e, o = z, i = D;
  for (; n !== z; ) {
    const c = r / n, a = r % n, f = o - i * c;
    r = n, n = a, o = i, i = f;
  }
  if (r !== D)
    throw new Error("invert: does not exist");
  return V(o, e);
}
function Wi(t) {
  const e = (t - D) / Rt;
  let n, r, o;
  for (n = t - D, r = 0; n % Rt === z; n /= Rt, r++)
    ;
  for (o = Rt; o < t && Vi(o, e, t) !== t - D; o++)
    ;
  if (r === 1) {
    const s = (t + D) / Xe;
    return function(a, f) {
      const l = a.pow(f, s);
      if (!a.eql(a.sqr(l), f))
        throw new Error("Cannot find square root");
      return l;
    };
  }
  const i = (n + D) / Rt;
  return function(c, a) {
    if (c.pow(a, e) === c.neg(c.ONE))
      throw new Error("Cannot find square root");
    let f = r, l = c.pow(c.mul(c.ONE, o), n), u = c.pow(a, i), y = c.pow(a, n);
    for (; !c.eql(y, c.ONE); ) {
      if (c.eql(y, c.ZERO))
        return c.ZERO;
      let h = 1;
      for (let d = c.sqr(y); h < f && !c.eql(d, c.ONE); h++)
        d = c.sqr(d);
      const g = c.pow(l, D << BigInt(f - h - 1));
      l = c.sqr(g), u = c.mul(u, g), y = c.mul(y, l), f = h;
    }
    return u;
  };
}
function Fi(t) {
  if (t % Xe === zi) {
    const e = (t + D) / Xe;
    return function(r, o) {
      const i = r.pow(o, e);
      if (!r.eql(r.sqr(i), o))
        throw new Error("Cannot find square root");
      return i;
    };
  }
  if (t % ar === sr) {
    const e = (t - sr) / ar;
    return function(r, o) {
      const i = r.mul(o, Rt), s = r.pow(i, e), c = r.mul(o, s), a = r.mul(r.mul(c, Rt), s), f = r.mul(c, r.sub(a, r.ONE));
      if (!r.eql(r.sqr(f), o))
        throw new Error("Cannot find square root");
      return f;
    };
  }
  return Wi(t);
}
const Zi = [
  "create",
  "isValid",
  "is0",
  "neg",
  "inv",
  "sqrt",
  "sqr",
  "eql",
  "add",
  "sub",
  "mul",
  "pow",
  "div",
  "addN",
  "subN",
  "mulN",
  "sqrN"
];
function Ji(t) {
  const e = {
    ORDER: "bigint",
    MASK: "bigint",
    BYTES: "isSafeInteger",
    BITS: "isSafeInteger"
  }, n = Zi.reduce((r, o) => (r[o] = "function", r), e);
  return se(t, n);
}
function Yi(t, e, n) {
  if (n < z)
    throw new Error("Expected power > 0");
  if (n === z)
    return t.ONE;
  if (n === D)
    return e;
  let r = t.ONE, o = e;
  for (; n > z; )
    n & D && (r = t.mul(r, o)), o = t.sqr(o), n >>= D;
  return r;
}
function Xi(t, e) {
  const n = new Array(e.length), r = e.reduce((i, s, c) => t.is0(s) ? i : (n[c] = i, t.mul(i, s)), t.ONE), o = t.inv(r);
  return e.reduceRight((i, s, c) => t.is0(s) ? i : (n[c] = t.mul(i, n[c]), t.mul(i, s)), o), n;
}
function Rr(t, e) {
  const n = e !== void 0 ? e : t.toString(2).length, r = Math.ceil(n / 8);
  return { nBitLength: n, nByteLength: r };
}
function Qi(t, e, n = !1, r = {}) {
  if (t <= z)
    throw new Error(`Expected Field ORDER > 0, got ${t}`);
  const { nBitLength: o, nByteLength: i } = Rr(t, e);
  if (i > 2048)
    throw new Error("Field lengths over 2048 bytes are not supported");
  const s = Fi(t), c = Object.freeze({
    ORDER: t,
    BITS: o,
    BYTES: i,
    MASK: An(o),
    ZERO: z,
    ONE: D,
    create: (a) => V(a, t),
    isValid: (a) => {
      if (typeof a != "bigint")
        throw new Error(`Invalid field element: expected bigint, got ${typeof a}`);
      return z <= a && a < t;
    },
    is0: (a) => a === z,
    isOdd: (a) => (a & D) === D,
    neg: (a) => V(-a, t),
    eql: (a, f) => a === f,
    sqr: (a) => V(a * a, t),
    add: (a, f) => V(a + f, t),
    sub: (a, f) => V(a - f, t),
    mul: (a, f) => V(a * f, t),
    pow: (a, f) => Yi(c, a, f),
    div: (a, f) => V(a * Qe(f, t), t),
    // Same as above, but doesn't normalize
    sqrN: (a) => a * a,
    addN: (a, f) => a + f,
    subN: (a, f) => a - f,
    mulN: (a, f) => a * f,
    inv: (a) => Qe(a, t),
    sqrt: r.sqrt || ((a) => s(c, a)),
    invertBatch: (a) => Xi(c, a),
    // TODO: do we really need constant cmov?
    // We don't have const-time bigints anyway, so probably will be not very useful
    cmov: (a, f, l) => l ? f : a,
    toBytes: (a) => n ? xn(a, i) : Bt(a, i),
    fromBytes: (a) => {
      if (a.length !== i)
        throw new Error(`Fp.fromBytes: expected ${i}, got ${a.length}`);
      return n ? En(a) : J(a);
    }
  });
  return Object.freeze(c);
}
function Ur(t) {
  if (typeof t != "bigint")
    throw new Error("field order must be bigint");
  const e = t.toString(2).length;
  return Math.ceil(e / 8);
}
function Cr(t) {
  const e = Ur(t);
  return e + Math.ceil(e / 2);
}
function ts(t, e, n = !1) {
  const r = t.length, o = Ur(e), i = Cr(e);
  if (r < 16 || r < i || r > 1024)
    throw new Error(`expected ${i}-1024 bytes of input, got ${r}`);
  const s = n ? J(t) : En(t), c = V(s, e - D) + D;
  return n ? xn(c, o) : Bt(c, o);
}
/*! noble-curves - MIT License (c) 2022 Paul Miller (paulmillr.com) */
const es = BigInt(0), De = BigInt(1);
function ns(t, e) {
  const n = (o, i) => {
    const s = i.negate();
    return o ? s : i;
  }, r = (o) => {
    const i = Math.ceil(e / o) + 1, s = 2 ** (o - 1);
    return { windows: i, windowSize: s };
  };
  return {
    constTimeNegate: n,
    // non-const time multiplication ladder
    unsafeLadder(o, i) {
      let s = t.ZERO, c = o;
      for (; i > es; )
        i & De && (s = s.add(c)), c = c.double(), i >>= De;
      return s;
    },
    /**
     * Creates a wNAF precomputation window. Used for caching.
     * Default window size is set by `utils.precompute()` and is equal to 8.
     * Number of precomputed points depends on the curve size:
     * 2^(𝑊−1) * (Math.ceil(𝑛 / 𝑊) + 1), where:
     * - 𝑊 is the window size
     * - 𝑛 is the bitlength of the curve order.
     * For a 256-bit curve and window size 8, the number of precomputed points is 128 * 33 = 4224.
     * @returns precomputed point tables flattened to a single array
     */
    precomputeWindow(o, i) {
      const { windows: s, windowSize: c } = r(i), a = [];
      let f = o, l = f;
      for (let u = 0; u < s; u++) {
        l = f, a.push(l);
        for (let y = 1; y < c; y++)
          l = l.add(f), a.push(l);
        f = l.double();
      }
      return a;
    },
    /**
     * Implements ec multiplication using precomputed tables and w-ary non-adjacent form.
     * @param W window size
     * @param precomputes precomputed tables
     * @param n scalar (we don't check here, but should be less than curve order)
     * @returns real and fake (for const-time) points
     */
    wNAF(o, i, s) {
      const { windows: c, windowSize: a } = r(o);
      let f = t.ZERO, l = t.BASE;
      const u = BigInt(2 ** o - 1), y = 2 ** o, h = BigInt(o);
      for (let g = 0; g < c; g++) {
        const d = g * a;
        let p = Number(s & u);
        s >>= h, p > a && (p -= y, s += De);
        const w = d, v = d + Math.abs(p) - 1, S = g % 2 !== 0, L = p < 0;
        p === 0 ? l = l.add(n(S, i[w])) : f = f.add(n(L, i[v]));
      }
      return { p: f, f: l };
    },
    wNAFCached(o, i, s, c) {
      const a = o._WINDOW_SIZE || 1;
      let f = i.get(o);
      return f || (f = this.precomputeWindow(o, a), a !== 1 && i.set(o, c(f))), this.wNAF(a, f, s);
    }
  };
}
function Hr(t) {
  return Ji(t.Fp), se(t, {
    n: "bigint",
    h: "bigint",
    Gx: "field",
    Gy: "field"
  }, {
    nBitLength: "isSafeInteger",
    nByteLength: "isSafeInteger"
  }), Object.freeze({
    ...Rr(t.n, t.nBitLength),
    ...t,
    p: t.Fp.ORDER
  });
}
/*! noble-curves - MIT License (c) 2022 Paul Miller (paulmillr.com) */
function rs(t) {
  const e = Hr(t);
  se(e, {
    a: "field",
    b: "field"
  }, {
    allowedPrivateKeyLengths: "array",
    wrapPrivateKey: "boolean",
    isTorsionFree: "function",
    clearCofactor: "function",
    allowInfinityPoint: "boolean",
    fromBytes: "function",
    toBytes: "function"
  });
  const { endo: n, Fp: r, a: o } = e;
  if (n) {
    if (!r.eql(o, r.ZERO))
      throw new Error("Endomorphism can only be defined for Koblitz curves that have a=0");
    if (typeof n != "object" || typeof n.beta != "bigint" || typeof n.splitScalar != "function")
      throw new Error("Expected endomorphism with beta: bigint and splitScalar: function");
  }
  return Object.freeze({ ...e });
}
const { bytesToNumberBE: os, hexToBytes: is } = Di, Ut = {
  // asn.1 DER encoding utils
  Err: class extends Error {
    constructor(e = "") {
      super(e);
    }
  },
  _parseInt(t) {
    const { Err: e } = Ut;
    if (t.length < 2 || t[0] !== 2)
      throw new e("Invalid signature integer tag");
    const n = t[1], r = t.subarray(2, n + 2);
    if (!n || r.length !== n)
      throw new e("Invalid signature integer: wrong length");
    if (r[0] & 128)
      throw new e("Invalid signature integer: negative");
    if (r[0] === 0 && !(r[1] & 128))
      throw new e("Invalid signature integer: unnecessary leading zero");
    return { d: os(r), l: t.subarray(n + 2) };
  },
  toSig(t) {
    const { Err: e } = Ut, n = typeof t == "string" ? is(t) : t;
    if (!(n instanceof Uint8Array))
      throw new Error("ui8a expected");
    let r = n.length;
    if (r < 2 || n[0] != 48)
      throw new e("Invalid signature tag");
    if (n[1] !== r - 2)
      throw new e("Invalid signature: incorrect length");
    const { d: o, l: i } = Ut._parseInt(n.subarray(2)), { d: s, l: c } = Ut._parseInt(i);
    if (c.length)
      throw new e("Invalid signature: left bytes after parsing");
    return { r: o, s };
  },
  hexFromSig(t) {
    const e = (f) => Number.parseInt(f[0], 16) & 8 ? "00" + f : f, n = (f) => {
      const l = f.toString(16);
      return l.length & 1 ? `0${l}` : l;
    }, r = e(n(t.s)), o = e(n(t.r)), i = r.length / 2, s = o.length / 2, c = n(i), a = n(s);
    return `30${n(s + i + 4)}02${a}${o}02${c}${r}`;
  }
}, ft = BigInt(0), Q = BigInt(1);
BigInt(2);
const cr = BigInt(3);
BigInt(4);
function ss(t) {
  const e = rs(t), { Fp: n } = e, r = e.toBytes || ((g, d, p) => {
    const w = d.toAffine();
    return Pt(Uint8Array.from([4]), n.toBytes(w.x), n.toBytes(w.y));
  }), o = e.fromBytes || ((g) => {
    const d = g.subarray(1), p = n.fromBytes(d.subarray(0, n.BYTES)), w = n.fromBytes(d.subarray(n.BYTES, 2 * n.BYTES));
    return { x: p, y: w };
  });
  function i(g) {
    const { a: d, b: p } = e, w = n.sqr(g), v = n.mul(w, g);
    return n.add(n.add(v, n.mul(g, d)), p);
  }
  if (!n.eql(n.sqr(e.Gy), i(e.Gx)))
    throw new Error("bad generator point: equation left != right");
  function s(g) {
    return typeof g == "bigint" && ft < g && g < e.n;
  }
  function c(g) {
    if (!s(g))
      throw new Error("Expected valid bigint: 0 < bigint < curve.n");
  }
  function a(g) {
    const { allowedPrivateKeyLengths: d, nByteLength: p, wrapPrivateKey: w, n: v } = e;
    if (d && typeof g != "bigint") {
      if (g instanceof Uint8Array && (g = Vt(g)), typeof g != "string" || !d.includes(g.length))
        throw new Error("Invalid key");
      g = g.padStart(p * 2, "0");
    }
    let S;
    try {
      S = typeof g == "bigint" ? g : J(W("private key", g, p));
    } catch {
      throw new Error(`private key must be ${p} bytes, hex or bigint, not ${typeof g}`);
    }
    return w && (S = V(S, v)), c(S), S;
  }
  const f = /* @__PURE__ */ new Map();
  function l(g) {
    if (!(g instanceof u))
      throw new Error("ProjectivePoint expected");
  }
  class u {
    constructor(d, p, w) {
      if (this.px = d, this.py = p, this.pz = w, d == null || !n.isValid(d))
        throw new Error("x required");
      if (p == null || !n.isValid(p))
        throw new Error("y required");
      if (w == null || !n.isValid(w))
        throw new Error("z required");
    }
    // Does not validate if the point is on-curve.
    // Use fromHex instead, or call assertValidity() later.
    static fromAffine(d) {
      const { x: p, y: w } = d || {};
      if (!d || !n.isValid(p) || !n.isValid(w))
        throw new Error("invalid affine point");
      if (d instanceof u)
        throw new Error("projective point not allowed");
      const v = (S) => n.eql(S, n.ZERO);
      return v(p) && v(w) ? u.ZERO : new u(p, w, n.ONE);
    }
    get x() {
      return this.toAffine().x;
    }
    get y() {
      return this.toAffine().y;
    }
    /**
     * Takes a bunch of Projective Points but executes only one
     * inversion on all of them. Inversion is very slow operation,
     * so this improves performance massively.
     * Optimization: converts a list of projective points to a list of identical points with Z=1.
     */
    static normalizeZ(d) {
      const p = n.invertBatch(d.map((w) => w.pz));
      return d.map((w, v) => w.toAffine(p[v])).map(u.fromAffine);
    }
    /**
     * Converts hash string or Uint8Array to Point.
     * @param hex short/long ECDSA hex
     */
    static fromHex(d) {
      const p = u.fromAffine(o(W("pointHex", d)));
      return p.assertValidity(), p;
    }
    // Multiplies generator point by privateKey.
    static fromPrivateKey(d) {
      return u.BASE.multiply(a(d));
    }
    // "Private method", don't use it directly
    _setWindowSize(d) {
      this._WINDOW_SIZE = d, f.delete(this);
    }
    // A point on curve is valid if it conforms to equation.
    assertValidity() {
      if (this.is0()) {
        if (e.allowInfinityPoint && !n.is0(this.py))
          return;
        throw new Error("bad point: ZERO");
      }
      const { x: d, y: p } = this.toAffine();
      if (!n.isValid(d) || !n.isValid(p))
        throw new Error("bad point: x or y not FE");
      const w = n.sqr(p), v = i(d);
      if (!n.eql(w, v))
        throw new Error("bad point: equation left != right");
      if (!this.isTorsionFree())
        throw new Error("bad point: not in prime-order subgroup");
    }
    hasEvenY() {
      const { y: d } = this.toAffine();
      if (n.isOdd)
        return !n.isOdd(d);
      throw new Error("Field doesn't support isOdd");
    }
    /**
     * Compare one point to another.
     */
    equals(d) {
      l(d);
      const { px: p, py: w, pz: v } = this, { px: S, py: L, pz: _ } = d, E = n.eql(n.mul(p, _), n.mul(S, v)), x = n.eql(n.mul(w, _), n.mul(L, v));
      return E && x;
    }
    /**
     * Flips point to one corresponding to (x, -y) in Affine coordinates.
     */
    negate() {
      return new u(this.px, n.neg(this.py), this.pz);
    }
    // Renes-Costello-Batina exception-free doubling formula.
    // There is 30% faster Jacobian formula, but it is not complete.
    // https://eprint.iacr.org/2015/1060, algorithm 3
    // Cost: 8M + 3S + 3*a + 2*b3 + 15add.
    double() {
      const { a: d, b: p } = e, w = n.mul(p, cr), { px: v, py: S, pz: L } = this;
      let _ = n.ZERO, E = n.ZERO, x = n.ZERO, A = n.mul(v, v), M = n.mul(S, S), N = n.mul(L, L), T = n.mul(v, S);
      return T = n.add(T, T), x = n.mul(v, L), x = n.add(x, x), _ = n.mul(d, x), E = n.mul(w, N), E = n.add(_, E), _ = n.sub(M, E), E = n.add(M, E), E = n.mul(_, E), _ = n.mul(T, _), x = n.mul(w, x), N = n.mul(d, N), T = n.sub(A, N), T = n.mul(d, T), T = n.add(T, x), x = n.add(A, A), A = n.add(x, A), A = n.add(A, N), A = n.mul(A, T), E = n.add(E, A), N = n.mul(S, L), N = n.add(N, N), A = n.mul(N, T), _ = n.sub(_, A), x = n.mul(N, M), x = n.add(x, x), x = n.add(x, x), new u(_, E, x);
    }
    // Renes-Costello-Batina exception-free addition formula.
    // There is 30% faster Jacobian formula, but it is not complete.
    // https://eprint.iacr.org/2015/1060, algorithm 1
    // Cost: 12M + 0S + 3*a + 3*b3 + 23add.
    add(d) {
      l(d);
      const { px: p, py: w, pz: v } = this, { px: S, py: L, pz: _ } = d;
      let E = n.ZERO, x = n.ZERO, A = n.ZERO;
      const M = e.a, N = n.mul(e.b, cr);
      let T = n.mul(p, S), U = n.mul(w, L), C = n.mul(v, _), P = n.add(p, w), b = n.add(S, L);
      P = n.mul(P, b), b = n.add(T, U), P = n.sub(P, b), b = n.add(p, v);
      let m = n.add(S, _);
      return b = n.mul(b, m), m = n.add(T, C), b = n.sub(b, m), m = n.add(w, v), E = n.add(L, _), m = n.mul(m, E), E = n.add(U, C), m = n.sub(m, E), A = n.mul(M, b), E = n.mul(N, C), A = n.add(E, A), E = n.sub(U, A), A = n.add(U, A), x = n.mul(E, A), U = n.add(T, T), U = n.add(U, T), C = n.mul(M, C), b = n.mul(N, b), U = n.add(U, C), C = n.sub(T, C), C = n.mul(M, C), b = n.add(b, C), T = n.mul(U, b), x = n.add(x, T), T = n.mul(m, b), E = n.mul(P, E), E = n.sub(E, T), T = n.mul(P, U), A = n.mul(m, A), A = n.add(A, T), new u(E, x, A);
    }
    subtract(d) {
      return this.add(d.negate());
    }
    is0() {
      return this.equals(u.ZERO);
    }
    wNAF(d) {
      return h.wNAFCached(this, f, d, (p) => {
        const w = n.invertBatch(p.map((v) => v.pz));
        return p.map((v, S) => v.toAffine(w[S])).map(u.fromAffine);
      });
    }
    /**
     * Non-constant-time multiplication. Uses double-and-add algorithm.
     * It's faster, but should only be used when you don't care about
     * an exposed private key e.g. sig verification, which works over *public* keys.
     */
    multiplyUnsafe(d) {
      const p = u.ZERO;
      if (d === ft)
        return p;
      if (c(d), d === Q)
        return this;
      const { endo: w } = e;
      if (!w)
        return h.unsafeLadder(this, d);
      let { k1neg: v, k1: S, k2neg: L, k2: _ } = w.splitScalar(d), E = p, x = p, A = this;
      for (; S > ft || _ > ft; )
        S & Q && (E = E.add(A)), _ & Q && (x = x.add(A)), A = A.double(), S >>= Q, _ >>= Q;
      return v && (E = E.negate()), L && (x = x.negate()), x = new u(n.mul(x.px, w.beta), x.py, x.pz), E.add(x);
    }
    /**
     * Constant time multiplication.
     * Uses wNAF method. Windowed method may be 10% faster,
     * but takes 2x longer to generate and consumes 2x memory.
     * Uses precomputes when available.
     * Uses endomorphism for Koblitz curves.
     * @param scalar by which the point would be multiplied
     * @returns New point
     */
    multiply(d) {
      c(d);
      let p = d, w, v;
      const { endo: S } = e;
      if (S) {
        const { k1neg: L, k1: _, k2neg: E, k2: x } = S.splitScalar(p);
        let { p: A, f: M } = this.wNAF(_), { p: N, f: T } = this.wNAF(x);
        A = h.constTimeNegate(L, A), N = h.constTimeNegate(E, N), N = new u(n.mul(N.px, S.beta), N.py, N.pz), w = A.add(N), v = M.add(T);
      } else {
        const { p: L, f: _ } = this.wNAF(p);
        w = L, v = _;
      }
      return u.normalizeZ([w, v])[0];
    }
    /**
     * Efficiently calculate `aP + bQ`. Unsafe, can expose private key, if used incorrectly.
     * Not using Strauss-Shamir trick: precomputation tables are faster.
     * The trick could be useful if both P and Q are not G (not in our case).
     * @returns non-zero affine point
     */
    multiplyAndAddUnsafe(d, p, w) {
      const v = u.BASE, S = (_, E) => E === ft || E === Q || !_.equals(v) ? _.multiplyUnsafe(E) : _.multiply(E), L = S(this, p).add(S(d, w));
      return L.is0() ? void 0 : L;
    }
    // Converts Projective point to affine (x, y) coordinates.
    // Can accept precomputed Z^-1 - for example, from invertBatch.
    // (x, y, z) ∋ (x=x/z, y=y/z)
    toAffine(d) {
      const { px: p, py: w, pz: v } = this, S = this.is0();
      d == null && (d = S ? n.ONE : n.inv(v));
      const L = n.mul(p, d), _ = n.mul(w, d), E = n.mul(v, d);
      if (S)
        return { x: n.ZERO, y: n.ZERO };
      if (!n.eql(E, n.ONE))
        throw new Error("invZ was invalid");
      return { x: L, y: _ };
    }
    isTorsionFree() {
      const { h: d, isTorsionFree: p } = e;
      if (d === Q)
        return !0;
      if (p)
        return p(u, this);
      throw new Error("isTorsionFree() has not been declared for the elliptic curve");
    }
    clearCofactor() {
      const { h: d, clearCofactor: p } = e;
      return d === Q ? this : p ? p(u, this) : this.multiplyUnsafe(e.h);
    }
    toRawBytes(d = !0) {
      return this.assertValidity(), r(u, this, d);
    }
    toHex(d = !0) {
      return Vt(this.toRawBytes(d));
    }
  }
  u.BASE = new u(e.Gx, e.Gy, n.ONE), u.ZERO = new u(n.ZERO, n.ONE, n.ZERO);
  const y = e.nBitLength, h = ns(u, e.endo ? Math.ceil(y / 2) : y);
  return {
    CURVE: e,
    ProjectivePoint: u,
    normPrivateKeyToScalar: a,
    weierstrassEquation: i,
    isWithinCurveOrder: s
  };
}
function as(t) {
  const e = Hr(t);
  return se(e, {
    hash: "hash",
    hmac: "function",
    randomBytes: "function"
  }, {
    bits2int: "function",
    bits2int_modN: "function",
    lowS: "boolean"
  }), Object.freeze({ lowS: !0, ...e });
}
function cs(t) {
  const e = as(t), { Fp: n, n: r } = e, o = n.BYTES + 1, i = 2 * n.BYTES + 1;
  function s(b) {
    return ft < b && b < n.ORDER;
  }
  function c(b) {
    return V(b, r);
  }
  function a(b) {
    return Qe(b, r);
  }
  const { ProjectivePoint: f, normPrivateKeyToScalar: l, weierstrassEquation: u, isWithinCurveOrder: y } = ss({
    ...e,
    toBytes(b, m, k) {
      const I = m.toAffine(), B = n.toBytes(I.x), $ = Pt;
      return k ? $(Uint8Array.from([m.hasEvenY() ? 2 : 3]), B) : $(Uint8Array.from([4]), B, n.toBytes(I.y));
    },
    fromBytes(b) {
      const m = b.length, k = b[0], I = b.subarray(1);
      if (m === o && (k === 2 || k === 3)) {
        const B = J(I);
        if (!s(B))
          throw new Error("Point is not on curve");
        const $ = u(B);
        let H = n.sqrt($);
        const R = (H & Q) === Q;
        return (k & 1) === 1 !== R && (H = n.neg(H)), { x: B, y: H };
      } else if (m === i && k === 4) {
        const B = n.fromBytes(I.subarray(0, n.BYTES)), $ = n.fromBytes(I.subarray(n.BYTES, 2 * n.BYTES));
        return { x: B, y: $ };
      } else
        throw new Error(`Point of length ${m} was invalid. Expected ${o} compressed bytes or ${i} uncompressed bytes`);
    }
  }), h = (b) => Vt(Bt(b, e.nByteLength));
  function g(b) {
    const m = r >> Q;
    return b > m;
  }
  function d(b) {
    return g(b) ? c(-b) : b;
  }
  const p = (b, m, k) => J(b.slice(m, k));
  class w {
    constructor(m, k, I) {
      this.r = m, this.s = k, this.recovery = I, this.assertValidity();
    }
    // pair (bytes of r, bytes of s)
    static fromCompact(m) {
      const k = e.nByteLength;
      return m = W("compactSignature", m, k * 2), new w(p(m, 0, k), p(m, k, 2 * k));
    }
    // DER encoded ECDSA signature
    // https://bitcoin.stackexchange.com/questions/57644/what-are-the-parts-of-a-bitcoin-transaction-input-script
    static fromDER(m) {
      const { r: k, s: I } = Ut.toSig(W("DER", m));
      return new w(k, I);
    }
    assertValidity() {
      if (!y(this.r))
        throw new Error("r must be 0 < r < CURVE.n");
      if (!y(this.s))
        throw new Error("s must be 0 < s < CURVE.n");
    }
    addRecoveryBit(m) {
      return new w(this.r, this.s, m);
    }
    recoverPublicKey(m) {
      const { r: k, s: I, recovery: B } = this, $ = x(W("msgHash", m));
      if (B == null || ![0, 1, 2, 3].includes(B))
        throw new Error("recovery id invalid");
      const H = B === 2 || B === 3 ? k + e.n : k;
      if (H >= n.ORDER)
        throw new Error("recovery id 2 or 3 invalid");
      const R = B & 1 ? "03" : "02", tt = f.fromHex(R + h(H)), bt = a(H), Gt = c(-$ * bt), Xt = c(I * bt), mt = f.BASE.multiplyAndAddUnsafe(tt, Gt, Xt);
      if (!mt)
        throw new Error("point at infinify");
      return mt.assertValidity(), mt;
    }
    // Signatures should be low-s, to prevent malleability.
    hasHighS() {
      return g(this.s);
    }
    normalizeS() {
      return this.hasHighS() ? new w(this.r, c(-this.s), this.recovery) : this;
    }
    // DER-encoded
    toDERRawBytes() {
      return ne(this.toDERHex());
    }
    toDERHex() {
      return Ut.hexFromSig({ r: this.r, s: this.s });
    }
    // padded bytes of r, then padded bytes of s
    toCompactRawBytes() {
      return ne(this.toCompactHex());
    }
    toCompactHex() {
      return h(this.r) + h(this.s);
    }
  }
  const v = {
    isValidPrivateKey(b) {
      try {
        return l(b), !0;
      } catch {
        return !1;
      }
    },
    normPrivateKeyToScalar: l,
    /**
     * Produces cryptographically secure private key from random of size
     * (groupLen + ceil(groupLen / 2)) with modulo bias being negligible.
     */
    randomPrivateKey: () => {
      const b = Cr(e.n);
      return ts(e.randomBytes(b), e.n);
    },
    /**
     * Creates precompute table for an arbitrary EC point. Makes point "cached".
     * Allows to massively speed-up `point.multiply(scalar)`.
     * @returns cached point
     * @example
     * const fast = utils.precompute(8, ProjectivePoint.fromHex(someonesPubKey));
     * fast.multiply(privKey); // much faster ECDH now
     */
    precompute(b = 8, m = f.BASE) {
      return m._setWindowSize(b), m.multiply(BigInt(3)), m;
    }
  };
  function S(b, m = !0) {
    return f.fromPrivateKey(b).toRawBytes(m);
  }
  function L(b) {
    const m = b instanceof Uint8Array, k = typeof b == "string", I = (m || k) && b.length;
    return m ? I === o || I === i : k ? I === 2 * o || I === 2 * i : b instanceof f;
  }
  function _(b, m, k = !0) {
    if (L(b))
      throw new Error("first arg must be private key");
    if (!L(m))
      throw new Error("second arg must be public key");
    return f.fromHex(m).multiply(l(b)).toRawBytes(k);
  }
  const E = e.bits2int || function(b) {
    const m = J(b), k = b.length * 8 - e.nBitLength;
    return k > 0 ? m >> BigInt(k) : m;
  }, x = e.bits2int_modN || function(b) {
    return c(E(b));
  }, A = An(e.nBitLength);
  function M(b) {
    if (typeof b != "bigint")
      throw new Error("bigint expected");
    if (!(ft <= b && b < A))
      throw new Error(`bigint expected < 2^${e.nBitLength}`);
    return Bt(b, e.nByteLength);
  }
  function N(b, m, k = T) {
    if (["recovered", "canonical"].some(($t) => $t in k))
      throw new Error("sign() legacy options not supported");
    const { hash: I, randomBytes: B } = e;
    let { lowS: $, prehash: H, extraEntropy: R } = k;
    $ == null && ($ = !0), b = W("msgHash", b), H && (b = W("prehashed msgHash", I(b)));
    const tt = x(b), bt = l(m), Gt = [M(bt), M(tt)];
    if (R != null) {
      const $t = R === !0 ? B(n.BYTES) : R;
      Gt.push(W("extraEntropy", $t));
    }
    const Xt = Pt(...Gt), mt = tt;
    function Me($t) {
      const jt = E($t);
      if (!y(jt))
        return;
      const er = a(jt), nt = f.BASE.multiply(jt).toAffine(), qt = c(nt.x);
      if (qt === ft)
        return;
      const ae = c(er * c(mt + qt * bt));
      if (ae === ft)
        return;
      let nr = (nt.x === qt ? 0 : 2) | Number(nt.y & Q), rr = ae;
      return $ && g(ae) && (rr = d(ae), nr ^= 1), new w(qt, rr, nr);
    }
    return { seed: Xt, k2sig: Me };
  }
  const T = { lowS: e.lowS, prehash: !1 }, U = { lowS: e.lowS, prehash: !1 };
  function C(b, m, k = T) {
    const { seed: I, k2sig: B } = N(b, m, k), $ = e;
    return Or($.hash.outputLen, $.nByteLength, $.hmac)(I, B);
  }
  f.BASE._setWindowSize(8);
  function P(b, m, k, I = U) {
    const B = b;
    if (m = W("msgHash", m), k = W("publicKey", k), "strict" in I)
      throw new Error("options.strict was renamed to lowS");
    const { lowS: $, prehash: H } = I;
    let R, tt;
    try {
      if (typeof B == "string" || B instanceof Uint8Array)
        try {
          R = w.fromDER(B);
        } catch (nt) {
          if (!(nt instanceof Ut.Err))
            throw nt;
          R = w.fromCompact(B);
        }
      else if (typeof B == "object" && typeof B.r == "bigint" && typeof B.s == "bigint") {
        const { r: nt, s: qt } = B;
        R = new w(nt, qt);
      } else
        throw new Error("PARSE");
      tt = f.fromHex(k);
    } catch (nt) {
      if (nt.message === "PARSE")
        throw new Error("signature must be Signature instance, Uint8Array or hex string");
      return !1;
    }
    if ($ && R.hasHighS())
      return !1;
    H && (m = e.hash(m));
    const { r: bt, s: Gt } = R, Xt = x(m), mt = a(Gt), Me = c(Xt * mt), $t = c(bt * mt), jt = f.BASE.multiplyAndAddUnsafe(tt, Me, $t)?.toAffine();
    return jt ? c(jt.x) === bt : !1;
  }
  return {
    CURVE: e,
    getPublicKey: S,
    getSharedSecret: _,
    sign: C,
    verify: P,
    ProjectivePoint: f,
    Signature: w,
    utils: v
  };
}
let Mr = class extends Nr {
  constructor(e, n) {
    super(), this.finished = !1, this.destroyed = !1, Bi(e);
    const r = mn(n);
    if (this.iHash = e.create(), typeof this.iHash.update != "function")
      throw new Error("Expected instance of class which extends utils.Hash");
    this.blockLen = this.iHash.blockLen, this.outputLen = this.iHash.outputLen;
    const o = this.blockLen, i = new Uint8Array(o);
    i.set(r.length > o ? e.create().update(r).digest() : r);
    for (let s = 0; s < i.length; s++)
      i[s] ^= 54;
    this.iHash.update(i), this.oHash = e.create();
    for (let s = 0; s < i.length; s++)
      i[s] ^= 106;
    this.oHash.update(i), i.fill(0);
  }
  update(e) {
    return ue(this), this.iHash.update(e), this;
  }
  digestInto(e) {
    ue(this), Lr(e, this.outputLen), this.finished = !0, this.iHash.digestInto(e), this.oHash.update(e), this.oHash.digestInto(e), this.destroy();
  }
  digest() {
    const e = new Uint8Array(this.oHash.outputLen);
    return this.digestInto(e), e;
  }
  _cloneInto(e) {
    e || (e = Object.create(Object.getPrototypeOf(this), {}));
    const { oHash: n, iHash: r, finished: o, destroyed: i, blockLen: s, outputLen: c } = this;
    return e = e, e.finished = o, e.destroyed = i, e.blockLen = s, e.outputLen = c, e.oHash = n._cloneInto(e.oHash), e.iHash = r._cloneInto(e.iHash), e;
  }
  destroy() {
    this.destroyed = !0, this.oHash.destroy(), this.iHash.destroy();
  }
};
const Pr = (t, e, n) => new Mr(t, e).update(n).digest();
Pr.create = (t, e) => new Mr(t, e);
/*! noble-curves - MIT License (c) 2022 Paul Miller (paulmillr.com) */
function fs(t) {
  return {
    hash: t,
    hmac: (e, ...n) => Pr(t, e, $i(...n)),
    randomBytes: $r
  };
}
function us(t, e) {
  const n = (r) => cs({ ...t, ...fs(r) });
  return Object.freeze({ ...n(e), create: n });
}
/*! noble-curves - MIT License (c) 2022 Paul Miller (paulmillr.com) */
const me = BigInt("0xfffffffffffffffffffffffffffffffffffffffffffffffffffffffefffffc2f"), le = BigInt("0xfffffffffffffffffffffffffffffffebaaedce6af48a03bbfd25e8cd0364141"), Gr = BigInt(1), de = BigInt(2), fr = (t, e) => (t + e / de) / e;
function jr(t) {
  const e = me, n = BigInt(3), r = BigInt(6), o = BigInt(11), i = BigInt(22), s = BigInt(23), c = BigInt(44), a = BigInt(88), f = t * t * t % e, l = f * f * t % e, u = X(l, n, e) * l % e, y = X(u, n, e) * l % e, h = X(y, de, e) * f % e, g = X(h, o, e) * h % e, d = X(g, i, e) * g % e, p = X(d, c, e) * d % e, w = X(p, a, e) * p % e, v = X(w, c, e) * d % e, S = X(v, n, e) * l % e, L = X(S, s, e) * g % e, _ = X(L, r, e) * f % e, E = X(_, de, e);
  if (!tn.eql(tn.sqr(E), t))
    throw new Error("Cannot find square root");
  return E;
}
const tn = Qi(me, void 0, void 0, { sqrt: jr }), Ft = us({
  a: BigInt(0),
  b: BigInt(7),
  Fp: tn,
  n: le,
  // Base point (x, y) aka generator point
  Gx: BigInt("55066263022277343669578718895168534326250603453777594175500187360389116729240"),
  Gy: BigInt("32670510020758816978083085130507043184471273380659243275938904335757337482424"),
  h: BigInt(1),
  lowS: !0,
  /**
   * secp256k1 belongs to Koblitz curves: it has efficiently computable endomorphism.
   * Endomorphism uses 2x less RAM, speeds up precomputation by 2x and ECDH / key recovery by 20%.
   * For precomputed wNAF it trades off 1/2 init time & 1/3 ram for 20% perf hit.
   * Explanation: https://gist.github.com/paulmillr/eb670806793e84df628a7c434a873066
   */
  endo: {
    beta: BigInt("0x7ae96a2b657c07106e64479eac3434e99cf0497512f58995c1396c28719501ee"),
    splitScalar: (t) => {
      const e = le, n = BigInt("0x3086d221a7d46bcde86c90e49284eb15"), r = -Gr * BigInt("0xe4437ed6010e88286f547fa90abfe4c3"), o = BigInt("0x114ca50f7a8e2f3f657c1108d9d44cfd8"), i = n, s = BigInt("0x100000000000000000000000000000000"), c = fr(i * t, e), a = fr(-r * t, e);
      let f = V(t - c * n - a * o, e), l = V(-c * r - a * i, e);
      const u = f > s, y = l > s;
      if (u && (f = e - f), y && (l = e - l), f > s || l > s)
        throw new Error("splitScalar: Endomorphism failed, k=" + t);
      return { k1neg: u, k1: f, k2neg: y, k2: l };
    }
  }
}, Ye), ve = BigInt(0), qr = (t) => typeof t == "bigint" && ve < t && t < me, ls = (t) => typeof t == "bigint" && ve < t && t < le, ur = {};
function he(t, ...e) {
  let n = ur[t];
  if (n === void 0) {
    const r = Ye(Uint8Array.from(t, (o) => o.charCodeAt(0)));
    n = Pt(r, r), ur[t] = n;
  }
  return Ye(Pt(n, ...e));
}
const kn = (t) => t.toRawBytes(!0).slice(1), en = (t) => Bt(t, 32), ze = (t) => V(t, me), re = (t) => V(t, le), Sn = Ft.ProjectivePoint, ds = (t, e, n) => Sn.BASE.multiplyAndAddUnsafe(t, e, n);
function nn(t) {
  let e = Ft.utils.normPrivateKeyToScalar(t), n = Sn.fromPrivateKey(e);
  return { scalar: n.hasEvenY() ? e : re(-e), bytes: kn(n) };
}
function Kr(t) {
  if (!qr(t))
    throw new Error("bad x: need 0 < x < p");
  const e = ze(t * t), n = ze(e * t + BigInt(7));
  let r = jr(n);
  r % de !== ve && (r = ze(-r));
  const o = new Sn(t, r, Gr);
  return o.assertValidity(), o;
}
function Dr(...t) {
  return re(J(he("BIP0340/challenge", ...t)));
}
function hs(t) {
  return nn(t).bytes;
}
function ps(t, e, n = $r(32)) {
  const r = W("message", t), { bytes: o, scalar: i } = nn(e), s = W("auxRand", n, 32), c = en(i ^ J(he("BIP0340/aux", s))), a = he("BIP0340/nonce", c, o, r), f = re(J(a));
  if (f === ve)
    throw new Error("sign failed: k is zero");
  const { bytes: l, scalar: u } = nn(f), y = Dr(l, o, r), h = new Uint8Array(64);
  if (h.set(l, 0), h.set(en(re(u + y * i)), 32), !zr(h, r, o))
    throw new Error("sign: Invalid signature produced");
  return h;
}
function zr(t, e, n) {
  const r = W("signature", t, 64), o = W("message", e), i = W("publicKey", n, 32);
  try {
    const s = Kr(J(i)), c = J(r.subarray(0, 32));
    if (!qr(c))
      return !1;
    const a = J(r.subarray(32, 64));
    if (!ls(a))
      return !1;
    const f = Dr(en(c), kn(s), o), l = ds(s, a, re(-f));
    return !(!l || !l.hasEvenY() || l.toAffine().x !== c);
  } catch {
    return !1;
  }
}
const Dt = {
  getPublicKey: hs,
  sign: ps,
  verify: zr,
  utils: {
    randomPrivateKey: Ft.utils.randomPrivateKey,
    lift_x: Kr,
    pointToBytes: kn,
    numberToBytesBE: Bt,
    bytesToNumberBE: J,
    taggedHash: he,
    mod: V
  }
};
function rn(t) {
  if (!Number.isSafeInteger(t) || t < 0)
    throw new Error(`Wrong positive integer: ${t}`);
}
function gs(t) {
  if (typeof t != "boolean")
    throw new Error(`Expected boolean, not ${t}`);
}
function Vr(t, ...e) {
  if (!(t instanceof Uint8Array))
    throw new Error("Expected Uint8Array");
  if (e.length > 0 && !e.includes(t.length))
    throw new Error(`Expected Uint8Array of length ${e}, not of length=${t.length}`);
}
function ys(t) {
  if (typeof t != "function" || typeof t.create != "function")
    throw new Error("Hash should be wrapped by utils.wrapConstructor");
  rn(t.outputLen), rn(t.blockLen);
}
function ws(t, e = !0) {
  if (t.destroyed)
    throw new Error("Hash instance has been destroyed");
  if (e && t.finished)
    throw new Error("Hash#digest() has already been called");
}
function bs(t, e) {
  Vr(t);
  const n = e.outputLen;
  if (t.length < n)
    throw new Error(`digestInto() expects output buffer of length at least ${n}`);
}
const it = {
  number: rn,
  bool: gs,
  bytes: Vr,
  hash: ys,
  exists: ws,
  output: bs
};
function ms(t, e, n, r) {
  if (typeof t.setBigUint64 == "function")
    return t.setBigUint64(e, n, r);
  const o = BigInt(32), i = BigInt(4294967295), s = Number(n >> o & i), c = Number(n & i), a = r ? 4 : 0, f = r ? 0 : 4;
  t.setUint32(e + a, s, r), t.setUint32(e + f, c, r);
}
class vs extends Tr {
  constructor(e, n, r, o) {
    super(), this.blockLen = e, this.outputLen = n, this.padOffset = r, this.isLE = o, this.finished = !1, this.length = 0, this.pos = 0, this.destroyed = !1, this.buffer = new Uint8Array(e), this.view = Ge(this.buffer);
  }
  update(e) {
    it.exists(this);
    const { view: n, buffer: r, blockLen: o } = this;
    e = ee(e);
    const i = e.length;
    for (let s = 0; s < i; ) {
      const c = Math.min(o - this.pos, i - s);
      if (c === o) {
        const a = Ge(e);
        for (; o <= i - s; s += o)
          this.process(a, s);
        continue;
      }
      r.set(e.subarray(s, s + c), this.pos), this.pos += c, s += c, this.pos === o && (this.process(n, 0), this.pos = 0);
    }
    return this.length += e.length, this.roundClean(), this;
  }
  digestInto(e) {
    it.exists(this), it.output(e, this), this.finished = !0;
    const { buffer: n, view: r, blockLen: o, isLE: i } = this;
    let { pos: s } = this;
    n[s++] = 128, this.buffer.subarray(s).fill(0), this.padOffset > o - s && (this.process(r, 0), s = 0);
    for (let u = s; u < o; u++)
      n[u] = 0;
    ms(r, o - 8, BigInt(this.length * 8), i), this.process(r, 0);
    const c = Ge(e), a = this.outputLen;
    if (a % 4)
      throw new Error("_sha2: outputLen should be aligned to 32bit");
    const f = a / 4, l = this.get();
    if (f > l.length)
      throw new Error("_sha2: outputLen bigger than state");
    for (let u = 0; u < f; u++)
      c.setUint32(4 * u, l[u], i);
  }
  digest() {
    const { buffer: e, outputLen: n } = this;
    this.digestInto(e);
    const r = e.slice(0, n);
    return this.destroy(), r;
  }
  _cloneInto(e) {
    e || (e = new this.constructor()), e.set(...this.get());
    const { blockLen: n, buffer: r, length: o, finished: i, destroyed: s, pos: c } = this;
    return e.length = o, e.pos = c, e.finished = i, e.destroyed = s, o % n && e.buffer.set(r), e;
  }
}
const Es = (t, e, n) => t & e ^ ~t & n, xs = (t, e, n) => t & e ^ t & n ^ e & n, As = new Uint32Array([
  1116352408,
  1899447441,
  3049323471,
  3921009573,
  961987163,
  1508970993,
  2453635748,
  2870763221,
  3624381080,
  310598401,
  607225278,
  1426881987,
  1925078388,
  2162078206,
  2614888103,
  3248222580,
  3835390401,
  4022224774,
  264347078,
  604807628,
  770255983,
  1249150122,
  1555081692,
  1996064986,
  2554220882,
  2821834349,
  2952996808,
  3210313671,
  3336571891,
  3584528711,
  113926993,
  338241895,
  666307205,
  773529912,
  1294757372,
  1396182291,
  1695183700,
  1986661051,
  2177026350,
  2456956037,
  2730485921,
  2820302411,
  3259730800,
  3345764771,
  3516065817,
  3600352804,
  4094571909,
  275423344,
  430227734,
  506948616,
  659060556,
  883997877,
  958139571,
  1322822218,
  1537002063,
  1747873779,
  1955562222,
  2024104815,
  2227730452,
  2361852424,
  2428436474,
  2756734187,
  3204031479,
  3329325298
]), xt = new Uint32Array([
  1779033703,
  3144134277,
  1013904242,
  2773480762,
  1359893119,
  2600822924,
  528734635,
  1541459225
]), At = new Uint32Array(64);
class Wr extends vs {
  constructor() {
    super(64, 32, 8, !1), this.A = xt[0] | 0, this.B = xt[1] | 0, this.C = xt[2] | 0, this.D = xt[3] | 0, this.E = xt[4] | 0, this.F = xt[5] | 0, this.G = xt[6] | 0, this.H = xt[7] | 0;
  }
  get() {
    const { A: e, B: n, C: r, D: o, E: i, F: s, G: c, H: a } = this;
    return [e, n, r, o, i, s, c, a];
  }
  // prettier-ignore
  set(e, n, r, o, i, s, c, a) {
    this.A = e | 0, this.B = n | 0, this.C = r | 0, this.D = o | 0, this.E = i | 0, this.F = s | 0, this.G = c | 0, this.H = a | 0;
  }
  process(e, n) {
    for (let u = 0; u < 16; u++, n += 4)
      At[u] = e.getUint32(n, !1);
    for (let u = 16; u < 64; u++) {
      const y = At[u - 15], h = At[u - 2], g = rt(y, 7) ^ rt(y, 18) ^ y >>> 3, d = rt(h, 17) ^ rt(h, 19) ^ h >>> 10;
      At[u] = d + At[u - 7] + g + At[u - 16] | 0;
    }
    let { A: r, B: o, C: i, D: s, E: c, F: a, G: f, H: l } = this;
    for (let u = 0; u < 64; u++) {
      const y = rt(c, 6) ^ rt(c, 11) ^ rt(c, 25), h = l + y + Es(c, a, f) + As[u] + At[u] | 0, d = (rt(r, 2) ^ rt(r, 13) ^ rt(r, 22)) + xs(r, o, i) | 0;
      l = f, f = a, a = c, c = s + h | 0, s = i, i = o, o = r, r = h + d | 0;
    }
    r = r + this.A | 0, o = o + this.B | 0, i = i + this.C | 0, s = s + this.D | 0, c = c + this.E | 0, a = a + this.F | 0, f = f + this.G | 0, l = l + this.H | 0, this.set(r, o, i, s, c, a, f, l);
  }
  roundClean() {
    At.fill(0);
  }
  destroy() {
    this.set(0, 0, 0, 0, 0, 0, 0, 0), this.buffer.fill(0);
  }
}
class ks extends Wr {
  constructor() {
    super(), this.A = -1056596264, this.B = 914150663, this.C = 812702999, this.D = -150054599, this.E = -4191439, this.F = 1750603025, this.G = 1694076839, this.H = -1090891868, this.outputLen = 28;
  }
}
const Zt = Br(() => new Wr());
Br(() => new ks());
/*! scure-base - MIT License (c) 2022 Paul Miller (paulmillr.com) */
function Jt(t) {
  if (!Number.isSafeInteger(t))
    throw new Error(`Wrong integer: ${t}`);
}
function pt(...t) {
  const e = (o, i) => (s) => o(i(s)), n = Array.from(t).reverse().reduce((o, i) => o ? e(o, i.encode) : i.encode, void 0), r = t.reduce((o, i) => o ? e(o, i.decode) : i.decode, void 0);
  return { encode: n, decode: r };
}
function gt(t) {
  return {
    encode: (e) => {
      if (!Array.isArray(e) || e.length && typeof e[0] != "number")
        throw new Error("alphabet.encode input should be an array of numbers");
      return e.map((n) => {
        if (Jt(n), n < 0 || n >= t.length)
          throw new Error(`Digit index outside alphabet: ${n} (alphabet: ${t.length})`);
        return t[n];
      });
    },
    decode: (e) => {
      if (!Array.isArray(e) || e.length && typeof e[0] != "string")
        throw new Error("alphabet.decode input should be array of strings");
      return e.map((n) => {
        if (typeof n != "string")
          throw new Error(`alphabet.decode: not string element=${n}`);
        const r = t.indexOf(n);
        if (r === -1)
          throw new Error(`Unknown letter: "${n}". Allowed: ${t}`);
        return r;
      });
    }
  };
}
function yt(t = "") {
  if (typeof t != "string")
    throw new Error("join separator should be string");
  return {
    encode: (e) => {
      if (!Array.isArray(e) || e.length && typeof e[0] != "string")
        throw new Error("join.encode input should be array of strings");
      for (let n of e)
        if (typeof n != "string")
          throw new Error(`join.encode: non-string input=${n}`);
      return e.join(t);
    },
    decode: (e) => {
      if (typeof e != "string")
        throw new Error("join.decode input should be string");
      return e.split(t);
    }
  };
}
function Ee(t, e = "=") {
  if (Jt(t), typeof e != "string")
    throw new Error("padding chr should be string");
  return {
    encode(n) {
      if (!Array.isArray(n) || n.length && typeof n[0] != "string")
        throw new Error("padding.encode input should be array of strings");
      for (let r of n)
        if (typeof r != "string")
          throw new Error(`padding.encode: non-string input=${r}`);
      for (; n.length * t % 8; )
        n.push(e);
      return n;
    },
    decode(n) {
      if (!Array.isArray(n) || n.length && typeof n[0] != "string")
        throw new Error("padding.encode input should be array of strings");
      for (let o of n)
        if (typeof o != "string")
          throw new Error(`padding.decode: non-string input=${o}`);
      let r = n.length;
      if (r * t % 8)
        throw new Error("Invalid padding: string should have whole number of bytes");
      for (; r > 0 && n[r - 1] === e; r--)
        if (!((r - 1) * t % 8))
          throw new Error("Invalid padding: string has too much padding");
      return n.slice(0, r);
    }
  };
}
function Fr(t) {
  if (typeof t != "function")
    throw new Error("normalize fn should be function");
  return { encode: (e) => e, decode: (e) => t(e) };
}
function lr(t, e, n) {
  if (e < 2)
    throw new Error(`convertRadix: wrong from=${e}, base cannot be less than 2`);
  if (n < 2)
    throw new Error(`convertRadix: wrong to=${n}, base cannot be less than 2`);
  if (!Array.isArray(t))
    throw new Error("convertRadix: data should be array");
  if (!t.length)
    return [];
  let r = 0;
  const o = [], i = Array.from(t);
  for (i.forEach((s) => {
    if (Jt(s), s < 0 || s >= e)
      throw new Error(`Wrong integer: ${s}`);
  }); ; ) {
    let s = 0, c = !0;
    for (let a = r; a < i.length; a++) {
      const f = i[a], l = e * s + f;
      if (!Number.isSafeInteger(l) || e * s / e !== s || l - f !== e * s)
        throw new Error("convertRadix: carry overflow");
      if (s = l % n, i[a] = Math.floor(l / n), !Number.isSafeInteger(i[a]) || i[a] * n + s !== l)
        throw new Error("convertRadix: carry overflow");
      if (c)
        i[a] ? c = !1 : r = a;
      else continue;
    }
    if (o.push(s), c)
      break;
  }
  for (let s = 0; s < t.length - 1 && t[s] === 0; s++)
    o.push(0);
  return o.reverse();
}
const Zr = (t, e) => e ? Zr(e, t % e) : t, pe = (t, e) => t + (e - Zr(t, e));
function on(t, e, n, r) {
  if (!Array.isArray(t))
    throw new Error("convertRadix2: data should be array");
  if (e <= 0 || e > 32)
    throw new Error(`convertRadix2: wrong from=${e}`);
  if (n <= 0 || n > 32)
    throw new Error(`convertRadix2: wrong to=${n}`);
  if (pe(e, n) > 32)
    throw new Error(`convertRadix2: carry overflow from=${e} to=${n} carryBits=${pe(e, n)}`);
  let o = 0, i = 0;
  const s = 2 ** n - 1, c = [];
  for (const a of t) {
    if (Jt(a), a >= 2 ** e)
      throw new Error(`convertRadix2: invalid data word=${a} from=${e}`);
    if (o = o << e | a, i + e > 32)
      throw new Error(`convertRadix2: carry overflow pos=${i} from=${e}`);
    for (i += e; i >= n; i -= n)
      c.push((o >> i - n & s) >>> 0);
    o &= 2 ** i - 1;
  }
  if (o = o << n - i & s, !r && i >= e)
    throw new Error("Excess padding");
  if (!r && o)
    throw new Error(`Non-zero padding: ${o}`);
  return r && i > 0 && c.push(o >>> 0), c;
}
function Ss(t) {
  return Jt(t), {
    encode: (e) => {
      if (!(e instanceof Uint8Array))
        throw new Error("radix.encode input should be Uint8Array");
      return lr(Array.from(e), 2 ** 8, t);
    },
    decode: (e) => {
      if (!Array.isArray(e) || e.length && typeof e[0] != "number")
        throw new Error("radix.decode input should be array of strings");
      return Uint8Array.from(lr(e, t, 2 ** 8));
    }
  };
}
function Nt(t, e = !1) {
  if (Jt(t), t <= 0 || t > 32)
    throw new Error("radix2: bits should be in (0..32]");
  if (pe(8, t) > 32 || pe(t, 8) > 32)
    throw new Error("radix2: carry overflow");
  return {
    encode: (n) => {
      if (!(n instanceof Uint8Array))
        throw new Error("radix2.encode input should be Uint8Array");
      return on(Array.from(n), 8, t, !e);
    },
    decode: (n) => {
      if (!Array.isArray(n) || n.length && typeof n[0] != "number")
        throw new Error("radix2.decode input should be array of strings");
      return Uint8Array.from(on(n, t, 8, e));
    }
  };
}
function dr(t) {
  if (typeof t != "function")
    throw new Error("unsafeWrapper fn should be function");
  return function(...e) {
    try {
      return t.apply(null, e);
    } catch {
    }
  };
}
const _s = pt(Nt(4), gt("0123456789ABCDEF"), yt("")), Ts = pt(Nt(5), gt("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"), Ee(5), yt(""));
pt(Nt(5), gt("0123456789ABCDEFGHIJKLMNOPQRSTUV"), Ee(5), yt(""));
pt(Nt(5), gt("0123456789ABCDEFGHJKMNPQRSTVWXYZ"), yt(""), Fr((t) => t.toUpperCase().replace(/O/g, "0").replace(/[IL]/g, "1")));
const dt = pt(Nt(6), gt("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"), Ee(6), yt("")), Bs = pt(Nt(6), gt("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"), Ee(6), yt("")), _n = (t) => pt(Ss(58), gt(t), yt("")), sn = _n("123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz");
_n("123456789abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ");
_n("rpshnaf39wBUDNEGHJKLM4PQRST7VWXYZ2bcdeCg65jkm8oFqi1tuvAxyz");
const hr = [0, 2, 3, 5, 6, 7, 9, 10, 11], Ls = {
  encode(t) {
    let e = "";
    for (let n = 0; n < t.length; n += 8) {
      const r = t.subarray(n, n + 8);
      e += sn.encode(r).padStart(hr[r.length], "1");
    }
    return e;
  },
  decode(t) {
    let e = [];
    for (let n = 0; n < t.length; n += 11) {
      const r = t.slice(n, n + 11), o = hr.indexOf(r.length), i = sn.decode(r);
      for (let s = 0; s < i.length - o; s++)
        if (i[s] !== 0)
          throw new Error("base58xmr: wrong padding");
      e = e.concat(Array.from(i.slice(i.length - o)));
    }
    return Uint8Array.from(e);
  }
}, an = pt(gt("qpzry9x8gf2tvdw0s3jn54khce6mua7l"), yt("")), pr = [996825010, 642813549, 513874426, 1027748829, 705979059];
function Qt(t) {
  const e = t >> 25;
  let n = (t & 33554431) << 5;
  for (let r = 0; r < pr.length; r++)
    (e >> r & 1) === 1 && (n ^= pr[r]);
  return n;
}
function gr(t, e, n = 1) {
  const r = t.length;
  let o = 1;
  for (let i = 0; i < r; i++) {
    const s = t.charCodeAt(i);
    if (s < 33 || s > 126)
      throw new Error(`Invalid prefix (${t})`);
    o = Qt(o) ^ s >> 5;
  }
  o = Qt(o);
  for (let i = 0; i < r; i++)
    o = Qt(o) ^ t.charCodeAt(i) & 31;
  for (let i of e)
    o = Qt(o) ^ i;
  for (let i = 0; i < 6; i++)
    o = Qt(o);
  return o ^= n, an.encode(on([o % 2 ** 30], 30, 5, !1));
}
function Jr(t) {
  const e = t === "bech32" ? 1 : 734539939, n = Nt(5), r = n.decode, o = n.encode, i = dr(r);
  function s(l, u, y = 90) {
    if (typeof l != "string")
      throw new Error(`bech32.encode prefix should be string, not ${typeof l}`);
    if (!Array.isArray(u) || u.length && typeof u[0] != "number")
      throw new Error(`bech32.encode words should be array of numbers, not ${typeof u}`);
    const h = l.length + 7 + u.length;
    if (y !== !1 && h > y)
      throw new TypeError(`Length ${h} exceeds limit ${y}`);
    return l = l.toLowerCase(), `${l}1${an.encode(u)}${gr(l, u, e)}`;
  }
  function c(l, u = 90) {
    if (typeof l != "string")
      throw new Error(`bech32.decode input should be string, not ${typeof l}`);
    if (l.length < 8 || u !== !1 && l.length > u)
      throw new TypeError(`Wrong string length: ${l.length} (${l}). Expected (8..${u})`);
    const y = l.toLowerCase();
    if (l !== y && l !== l.toUpperCase())
      throw new Error("String must be lowercase or uppercase");
    l = y;
    const h = l.lastIndexOf("1");
    if (h === 0 || h === -1)
      throw new Error('Letter "1" must be present between prefix and data only');
    const g = l.slice(0, h), d = l.slice(h + 1);
    if (d.length < 6)
      throw new Error("Data must be at least 6 characters long");
    const p = an.decode(d).slice(0, -6), w = gr(g, p, e);
    if (!d.endsWith(w))
      throw new Error(`Invalid checksum in ${l}: expected "${w}"`);
    return { prefix: g, words: p };
  }
  const a = dr(c);
  function f(l) {
    const { prefix: u, words: y } = c(l, !1);
    return { prefix: u, words: y, bytes: r(y) };
  }
  return { encode: s, decode: c, decodeToBytes: f, decodeUnsafe: a, fromWords: r, fromWordsUnsafe: i, toWords: o };
}
const Wt = Jr("bech32");
Jr("bech32m");
const Is = {
  encode: (t) => new TextDecoder().decode(t),
  decode: (t) => new TextEncoder().encode(t)
}, Ns = pt(Nt(4), gt("0123456789abcdef"), yt(""), Fr((t) => {
  if (typeof t != "string" || t.length % 2)
    throw new TypeError(`hex.decode: expected string, got ${typeof t} with length ${t.length}`);
  return t.toLowerCase();
})), $s = {
  utf8: Is,
  hex: Ns,
  base16: _s,
  base32: Ts,
  base64: dt,
  base64url: Bs,
  base58: sn,
  base58xmr: Ls
};
`${Object.keys($s).join(", ")}`;
function Ve(t) {
  if (!Number.isSafeInteger(t) || t < 0)
    throw new Error(`positive integer expected, not ${t}`);
}
function yr(t) {
  if (typeof t != "boolean")
    throw new Error(`boolean expected, not ${t}`);
}
function Os(t) {
  return t instanceof Uint8Array || t != null && typeof t == "object" && t.constructor.name === "Uint8Array";
}
function ut(t, ...e) {
  if (!Os(t))
    throw new Error("Uint8Array expected");
  if (e.length > 0 && !e.includes(t.length))
    throw new Error(`Uint8Array expected of length ${e}, not of length=${t.length}`);
}
/*! noble-ciphers - MIT License (c) 2023 Paul Miller (paulmillr.com) */
const F = (t) => new Uint32Array(t.buffer, t.byteOffset, Math.floor(t.byteLength / 4)), Rs = new Uint8Array(new Uint32Array([287454020]).buffer)[0] === 68;
if (!Rs)
  throw new Error("Non little-endian hardware is not supported");
function Us(t, e) {
  if (e == null || typeof e != "object")
    throw new Error("options must be defined");
  return Object.assign(t, e);
}
function Cs(t, e) {
  if (t.length !== e.length)
    return !1;
  let n = 0;
  for (let r = 0; r < t.length; r++)
    n |= t[r] ^ e[r];
  return n === 0;
}
const Hs = /* @__NO_SIDE_EFFECTS__ */ (t, e) => (Object.assign(e, t), e), Tt = 16, Ms = 283;
function Tn(t) {
  return t << 1 ^ Ms & -(t >> 7);
}
function zt(t, e) {
  let n = 0;
  for (; e > 0; e >>= 1)
    n ^= t & -(e & 1), t = Tn(t);
  return n;
}
const cn = /* @__PURE__ */ (() => {
  let t = new Uint8Array(256);
  for (let n = 0, r = 1; n < 256; n++, r ^= Tn(r))
    t[n] = r;
  const e = new Uint8Array(256);
  e[0] = 99;
  for (let n = 0; n < 255; n++) {
    let r = t[255 - n];
    r |= r << 8, e[t[n]] = (r ^ r >> 4 ^ r >> 5 ^ r >> 6 ^ r >> 7 ^ 99) & 255;
  }
  return e;
})(), Ps = /* @__PURE__ */ cn.map((t, e) => cn.indexOf(e)), Gs = (t) => t << 24 | t >>> 8, We = (t) => t << 8 | t >>> 24;
function Yr(t, e) {
  if (t.length !== 256)
    throw new Error("Wrong sbox length");
  const n = new Uint32Array(256).map((f, l) => e(t[l])), r = n.map(We), o = r.map(We), i = o.map(We), s = new Uint32Array(256 * 256), c = new Uint32Array(256 * 256), a = new Uint16Array(256 * 256);
  for (let f = 0; f < 256; f++)
    for (let l = 0; l < 256; l++) {
      const u = f * 256 + l;
      s[u] = n[f] ^ r[l], c[u] = o[f] ^ i[l], a[u] = t[f] << 8 | t[l];
    }
  return { sbox: t, sbox2: a, T0: n, T1: r, T2: o, T3: i, T01: s, T23: c };
}
const Bn = /* @__PURE__ */ Yr(cn, (t) => zt(t, 3) << 24 | t << 16 | t << 8 | zt(t, 2)), Xr = /* @__PURE__ */ Yr(Ps, (t) => zt(t, 11) << 24 | zt(t, 13) << 16 | zt(t, 9) << 8 | zt(t, 14)), js = /* @__PURE__ */ (() => {
  const t = new Uint8Array(16);
  for (let e = 0, n = 1; e < 16; e++, n = Tn(n))
    t[e] = n;
  return t;
})();
function Qr(t) {
  ut(t);
  const e = t.length;
  if (![16, 24, 32].includes(e))
    throw new Error(`aes: wrong key size: should be 16, 24 or 32, got: ${e}`);
  const { sbox2: n } = Bn, r = F(t), o = r.length, i = (c) => st(n, c, c, c, c), s = new Uint32Array(e + 28);
  s.set(r);
  for (let c = o; c < s.length; c++) {
    let a = s[c - 1];
    c % o === 0 ? a = i(Gs(a)) ^ js[c / o - 1] : o > 6 && c % o === 4 && (a = i(a)), s[c] = s[c - o] ^ a;
  }
  return s;
}
function qs(t) {
  const e = Qr(t), n = e.slice(), r = e.length, { sbox2: o } = Bn, { T0: i, T1: s, T2: c, T3: a } = Xr;
  for (let f = 0; f < r; f += 4)
    for (let l = 0; l < 4; l++)
      n[f + l] = e[r - f - 4 + l];
  e.fill(0);
  for (let f = 4; f < r - 4; f++) {
    const l = n[f], u = st(o, l, l, l, l);
    n[f] = i[u & 255] ^ s[u >>> 8 & 255] ^ c[u >>> 16 & 255] ^ a[u >>> 24];
  }
  return n;
}
function _t(t, e, n, r, o, i) {
  return t[n << 8 & 65280 | r >>> 8 & 255] ^ e[o >>> 8 & 65280 | i >>> 24 & 255];
}
function st(t, e, n, r, o) {
  return t[e & 255 | n & 65280] | t[r >>> 16 & 255 | o >>> 16 & 65280] << 16;
}
function wr(t, e, n, r, o) {
  const { sbox2: i, T01: s, T23: c } = Bn;
  let a = 0;
  e ^= t[a++], n ^= t[a++], r ^= t[a++], o ^= t[a++];
  const f = t.length / 4 - 2;
  for (let g = 0; g < f; g++) {
    const d = t[a++] ^ _t(s, c, e, n, r, o), p = t[a++] ^ _t(s, c, n, r, o, e), w = t[a++] ^ _t(s, c, r, o, e, n), v = t[a++] ^ _t(s, c, o, e, n, r);
    e = d, n = p, r = w, o = v;
  }
  const l = t[a++] ^ st(i, e, n, r, o), u = t[a++] ^ st(i, n, r, o, e), y = t[a++] ^ st(i, r, o, e, n), h = t[a++] ^ st(i, o, e, n, r);
  return { s0: l, s1: u, s2: y, s3: h };
}
function Ks(t, e, n, r, o) {
  const { sbox2: i, T01: s, T23: c } = Xr;
  let a = 0;
  e ^= t[a++], n ^= t[a++], r ^= t[a++], o ^= t[a++];
  const f = t.length / 4 - 2;
  for (let g = 0; g < f; g++) {
    const d = t[a++] ^ _t(s, c, e, o, r, n), p = t[a++] ^ _t(s, c, n, e, o, r), w = t[a++] ^ _t(s, c, r, n, e, o), v = t[a++] ^ _t(s, c, o, r, n, e);
    e = d, n = p, r = w, o = v;
  }
  const l = t[a++] ^ st(i, e, o, r, n), u = t[a++] ^ st(i, n, e, o, r), y = t[a++] ^ st(i, r, n, e, o), h = t[a++] ^ st(i, o, r, n, e);
  return { s0: l, s1: u, s2: y, s3: h };
}
function to(t, e) {
  if (!e)
    return new Uint8Array(t);
  if (ut(e), e.length < t)
    throw new Error(`aes: wrong destination length, expected at least ${t}, got: ${e.length}`);
  return e;
}
function Ds(t) {
  if (ut(t), t.length % Tt !== 0)
    throw new Error(`aes/(cbc-ecb).decrypt ciphertext should consist of blocks with size ${Tt}`);
}
function zs(t, e, n) {
  let r = t.length;
  const o = r % Tt;
  if (!e && o !== 0)
    throw new Error("aec/(cbc-ecb): unpadded plaintext with disabled padding");
  const i = F(t);
  if (e) {
    let a = Tt - o;
    a || (a = Tt), r = r + a;
  }
  const s = to(r, n), c = F(s);
  return { b: i, o: c, out: s };
}
function Vs(t, e) {
  if (!e)
    return t;
  const n = t.length;
  if (!n)
    throw new Error("aes/pcks5: empty ciphertext not allowed");
  const r = t[n - 1];
  if (r <= 0 || r > 16)
    throw new Error(`aes/pcks5: wrong padding byte: ${r}`);
  const o = t.subarray(0, -r);
  for (let i = 0; i < r; i++)
    if (t[n - i - 1] !== r)
      throw new Error("aes/pcks5: wrong padding");
  return o;
}
function Ws(t) {
  const e = new Uint8Array(16), n = F(e);
  e.set(t);
  const r = Tt - t.length;
  for (let o = Tt - r; o < Tt; o++)
    e[o] = r;
  return n;
}
const eo = /* @__PURE__ */ Hs({ blockSize: 16, nonceLength: 16 }, function(e, n, r = {}) {
  ut(e), ut(n, 16);
  const o = !r.disablePadding;
  return {
    encrypt: (i, s) => {
      const c = Qr(e), { b: a, o: f, out: l } = zs(i, o, s), u = F(n);
      let y = u[0], h = u[1], g = u[2], d = u[3], p = 0;
      for (; p + 4 <= a.length; )
        y ^= a[p + 0], h ^= a[p + 1], g ^= a[p + 2], d ^= a[p + 3], { s0: y, s1: h, s2: g, s3: d } = wr(c, y, h, g, d), f[p++] = y, f[p++] = h, f[p++] = g, f[p++] = d;
      if (o) {
        const w = Ws(i.subarray(p * 4));
        y ^= w[0], h ^= w[1], g ^= w[2], d ^= w[3], { s0: y, s1: h, s2: g, s3: d } = wr(c, y, h, g, d), f[p++] = y, f[p++] = h, f[p++] = g, f[p++] = d;
      }
      return c.fill(0), l;
    },
    decrypt: (i, s) => {
      Ds(i);
      const c = qs(e), a = F(n), f = to(i.length, s), l = F(i), u = F(f);
      let y = a[0], h = a[1], g = a[2], d = a[3];
      for (let p = 0; p + 4 <= l.length; ) {
        const w = y, v = h, S = g, L = d;
        y = l[p + 0], h = l[p + 1], g = l[p + 2], d = l[p + 3];
        const { s0: _, s1: E, s2: x, s3: A } = Ks(c, y, h, g, d);
        u[p++] = _ ^ w, u[p++] = E ^ v, u[p++] = x ^ S, u[p++] = A ^ L;
      }
      return c.fill(0), Vs(f, o);
    }
  };
}), no = (t) => Uint8Array.from(t.split("").map((e) => e.charCodeAt(0))), Fs = no("expand 16-byte k"), Zs = no("expand 32-byte k"), Js = F(Fs), ro = F(Zs);
ro.slice();
function O(t, e) {
  return t << e | t >>> 32 - e;
}
function fn(t) {
  return t.byteOffset % 4 === 0;
}
const ce = 64, Ys = 16, oo = 2 ** 32 - 1, br = new Uint32Array();
function Xs(t, e, n, r, o, i, s, c) {
  const a = o.length, f = new Uint8Array(ce), l = F(f), u = fn(o) && fn(i), y = u ? F(o) : br, h = u ? F(i) : br;
  for (let g = 0; g < a; s++) {
    if (t(e, n, r, l, s, c), s >= oo)
      throw new Error("arx: counter overflow");
    const d = Math.min(ce, a - g);
    if (u && d === ce) {
      const p = g / 4;
      if (g % 4 !== 0)
        throw new Error("arx: invalid block position");
      for (let w = 0, v; w < Ys; w++)
        v = p + w, h[v] = y[v] ^ l[w];
      g += ce;
      continue;
    }
    for (let p = 0, w; p < d; p++)
      w = g + p, i[w] = o[w] ^ f[p];
    g += d;
  }
}
function Qs(t, e) {
  const { allowShortKeys: n, extendNonceFn: r, counterLength: o, counterRight: i, rounds: s } = Us({ allowShortKeys: !1, counterLength: 8, counterRight: !1, rounds: 20 }, e);
  if (typeof t != "function")
    throw new Error("core must be a function");
  return Ve(o), Ve(s), yr(i), yr(n), (c, a, f, l, u = 0) => {
    ut(c), ut(a), ut(f);
    const y = f.length;
    if (l || (l = new Uint8Array(y)), ut(l), Ve(u), u < 0 || u >= oo)
      throw new Error("arx: counter overflow");
    if (l.length < y)
      throw new Error(`arx: output (${l.length}) is shorter than data (${y})`);
    const h = [];
    let g = c.length, d, p;
    if (g === 32)
      d = c.slice(), h.push(d), p = ro;
    else if (g === 16 && n)
      d = new Uint8Array(32), d.set(c), d.set(c, 16), p = Js, h.push(d);
    else
      throw new Error(`arx: invalid 32-byte key, got length=${g}`);
    fn(a) || (a = a.slice(), h.push(a));
    const w = F(d);
    if (r) {
      if (a.length !== 24)
        throw new Error("arx: extended nonce must be 24 bytes");
      r(p, w, F(a.subarray(0, 16)), w), a = a.subarray(16);
    }
    const v = 16 - o;
    if (v !== a.length)
      throw new Error(`arx: nonce must be ${v} or 16 bytes`);
    if (v !== 12) {
      const L = new Uint8Array(12);
      L.set(a, i ? 0 : 12 - a.length), a = L, h.push(a);
    }
    const S = F(a);
    for (Xs(t, p, w, S, f, l, u, s); h.length > 0; )
      h.pop().fill(0);
    return l;
  };
}
function ta(t, e, n, r, o, i = 20) {
  let s = t[0], c = t[1], a = t[2], f = t[3], l = e[0], u = e[1], y = e[2], h = e[3], g = e[4], d = e[5], p = e[6], w = e[7], v = o, S = n[0], L = n[1], _ = n[2], E = s, x = c, A = a, M = f, N = l, T = u, U = y, C = h, P = g, b = d, m = p, k = w, I = v, B = S, $ = L, H = _;
  for (let tt = 0; tt < i; tt += 2)
    E = E + N | 0, I = O(I ^ E, 16), P = P + I | 0, N = O(N ^ P, 12), E = E + N | 0, I = O(I ^ E, 8), P = P + I | 0, N = O(N ^ P, 7), x = x + T | 0, B = O(B ^ x, 16), b = b + B | 0, T = O(T ^ b, 12), x = x + T | 0, B = O(B ^ x, 8), b = b + B | 0, T = O(T ^ b, 7), A = A + U | 0, $ = O($ ^ A, 16), m = m + $ | 0, U = O(U ^ m, 12), A = A + U | 0, $ = O($ ^ A, 8), m = m + $ | 0, U = O(U ^ m, 7), M = M + C | 0, H = O(H ^ M, 16), k = k + H | 0, C = O(C ^ k, 12), M = M + C | 0, H = O(H ^ M, 8), k = k + H | 0, C = O(C ^ k, 7), E = E + T | 0, H = O(H ^ E, 16), m = m + H | 0, T = O(T ^ m, 12), E = E + T | 0, H = O(H ^ E, 8), m = m + H | 0, T = O(T ^ m, 7), x = x + U | 0, I = O(I ^ x, 16), k = k + I | 0, U = O(U ^ k, 12), x = x + U | 0, I = O(I ^ x, 8), k = k + I | 0, U = O(U ^ k, 7), A = A + C | 0, B = O(B ^ A, 16), P = P + B | 0, C = O(C ^ P, 12), A = A + C | 0, B = O(B ^ A, 8), P = P + B | 0, C = O(C ^ P, 7), M = M + N | 0, $ = O($ ^ M, 16), b = b + $ | 0, N = O(N ^ b, 12), M = M + N | 0, $ = O($ ^ M, 8), b = b + $ | 0, N = O(N ^ b, 7);
  let R = 0;
  r[R++] = s + E | 0, r[R++] = c + x | 0, r[R++] = a + A | 0, r[R++] = f + M | 0, r[R++] = l + N | 0, r[R++] = u + T | 0, r[R++] = y + U | 0, r[R++] = h + C | 0, r[R++] = g + P | 0, r[R++] = d + b | 0, r[R++] = p + m | 0, r[R++] = w + k | 0, r[R++] = v + I | 0, r[R++] = S + B | 0, r[R++] = L + $ | 0, r[R++] = _ + H | 0;
}
const io = /* @__PURE__ */ Qs(ta, {
  counterRight: !1,
  counterLength: 4,
  allowShortKeys: !1
});
class so extends Tr {
  constructor(e, n) {
    super(), this.finished = !1, this.destroyed = !1, it.hash(e);
    const r = ee(n);
    if (this.iHash = e.create(), typeof this.iHash.update != "function")
      throw new Error("Expected instance of class which extends utils.Hash");
    this.blockLen = this.iHash.blockLen, this.outputLen = this.iHash.outputLen;
    const o = this.blockLen, i = new Uint8Array(o);
    i.set(r.length > o ? e.create().update(r).digest() : r);
    for (let s = 0; s < i.length; s++)
      i[s] ^= 54;
    this.iHash.update(i), this.oHash = e.create();
    for (let s = 0; s < i.length; s++)
      i[s] ^= 106;
    this.oHash.update(i), i.fill(0);
  }
  update(e) {
    return it.exists(this), this.iHash.update(e), this;
  }
  digestInto(e) {
    it.exists(this), it.bytes(e, this.outputLen), this.finished = !0, this.iHash.digestInto(e), this.oHash.update(e), this.oHash.digestInto(e), this.destroy();
  }
  digest() {
    const e = new Uint8Array(this.oHash.outputLen);
    return this.digestInto(e), e;
  }
  _cloneInto(e) {
    e || (e = Object.create(Object.getPrototypeOf(this), {}));
    const { oHash: n, iHash: r, finished: o, destroyed: i, blockLen: s, outputLen: c } = this;
    return e = e, e.finished = o, e.destroyed = i, e.blockLen = s, e.outputLen = c, e.oHash = n._cloneInto(e.oHash), e.iHash = r._cloneInto(e.iHash), e;
  }
  destroy() {
    this.destroyed = !0, this.oHash.destroy(), this.iHash.destroy();
  }
}
const xe = (t, e, n) => new so(t, e).update(n).digest();
xe.create = (t, e) => new so(t, e);
function ea(t, e, n) {
  return it.hash(t), xe(t, ee(n), ee(e));
}
const Fe = new Uint8Array([0]), mr = new Uint8Array();
function na(t, e, n, r = 32) {
  if (it.hash(t), it.number(r), r > 255 * t.outputLen)
    throw new Error("Length should be <= 255*HashLen");
  const o = Math.ceil(r / t.outputLen);
  n === void 0 && (n = mr);
  const i = new Uint8Array(o * t.outputLen), s = xe.create(t, e), c = s._cloneInto(), a = new Uint8Array(s.outputLen);
  for (let f = 0; f < o; f++)
    Fe[0] = f + 1, c.update(f === 0 ? mr : a).update(n).update(Fe).digestInto(a), i.set(a, t.outputLen * f), s._cloneInto(c);
  return s.destroy(), c.destroy(), a.fill(0), Fe.fill(0), i.slice(0, r);
}
var ra = Object.defineProperty, q = (t, e) => {
  for (var n in e)
    ra(t, n, { get: e[n], enumerable: !0 });
}, Kt = Symbol("verified"), oa = (t) => t instanceof Object;
function Ln(t) {
  if (!oa(t) || typeof t.kind != "number" || typeof t.content != "string" || typeof t.created_at != "number" || typeof t.pubkey != "string" || !t.pubkey.match(/^[a-f0-9]{64}$/) || !Array.isArray(t.tags))
    return !1;
  for (let e = 0; e < t.tags.length; e++) {
    let n = t.tags[e];
    if (!Array.isArray(n))
      return !1;
    for (let r = 0; r < n.length; r++)
      if (typeof n[r] == "object")
        return !1;
  }
  return !0;
}
var ia = {};
q(ia, {
  Queue: () => fa,
  QueueNode: () => ao,
  binarySearch: () => In,
  insertEventIntoAscendingList: () => ca,
  insertEventIntoDescendingList: () => aa,
  normalizeURL: () => sa,
  utf8Decoder: () => lt,
  utf8Encoder: () => et
});
var lt = new TextDecoder("utf-8"), et = new TextEncoder();
function sa(t) {
  t.indexOf("://") === -1 && (t = "wss://" + t);
  let e = new URL(t);
  return e.pathname = e.pathname.replace(/\/+/g, "/"), e.pathname.endsWith("/") && (e.pathname = e.pathname.slice(0, -1)), (e.port === "80" && e.protocol === "ws:" || e.port === "443" && e.protocol === "wss:") && (e.port = ""), e.searchParams.sort(), e.hash = "", e.toString();
}
function aa(t, e) {
  const [n, r] = In(t, (o) => e.id === o.id ? 0 : e.created_at === o.created_at ? -1 : o.created_at - e.created_at);
  return r || t.splice(n, 0, e), t;
}
function ca(t, e) {
  const [n, r] = In(t, (o) => e.id === o.id ? 0 : e.created_at === o.created_at ? -1 : e.created_at - o.created_at);
  return r || t.splice(n, 0, e), t;
}
function In(t, e) {
  let n = 0, r = t.length - 1;
  for (; n <= r; ) {
    const o = Math.floor((n + r) / 2), i = e(t[o]);
    if (i === 0)
      return [o, !0];
    i < 0 ? r = o - 1 : n = o + 1;
  }
  return [n, !1];
}
var ao = class {
  constructor(t) {
    ct(this, "value");
    ct(this, "next", null);
    ct(this, "prev", null);
    this.value = t;
  }
}, fa = class {
  constructor() {
    ct(this, "first");
    ct(this, "last");
    this.first = null, this.last = null;
  }
  enqueue(t) {
    const e = new ao(t);
    return this.last ? this.last === this.first ? (this.last = e, this.last.prev = this.first, this.first.next = e) : (e.prev = this.last, this.last.next = e, this.last = e) : (this.first = e, this.last = e), !0;
  }
  dequeue() {
    if (!this.first)
      return null;
    if (this.first === this.last) {
      const e = this.first;
      return this.first = null, this.last = null, e.value;
    }
    const t = this.first;
    return this.first = t.next, t.value;
  }
}, ua = class {
  generateSecretKey() {
    return Dt.utils.randomPrivateKey();
  }
  getPublicKey(t) {
    return K(Dt.getPublicKey(t));
  }
  finalizeEvent(t, e) {
    const n = t;
    return n.pubkey = K(Dt.getPublicKey(e)), n.id = Ct(n), n.sig = K(Dt.sign(Ct(n), e)), n[Kt] = !0, n;
  }
  verifyEvent(t) {
    if (typeof t[Kt] == "boolean")
      return t[Kt];
    const e = Ct(t);
    if (e !== t.id)
      return t[Kt] = !1, !1;
    try {
      const n = Dt.verify(t.sig, e, t.pubkey);
      return t[Kt] = n, n;
    } catch {
      return t[Kt] = !1, !1;
    }
  }
};
function la(t) {
  if (!Ln(t))
    throw new Error("can't serialize event with wrong or missing properties");
  return JSON.stringify([0, t.pubkey, t.created_at, t.kind, t.tags, t.content]);
}
function Ct(t) {
  let e = Zt(et.encode(la(t)));
  return K(e);
}
var Ae = new ua(), da = Ae.generateSecretKey, Y = Ae.getPublicKey, at = Ae.finalizeEvent, Ht = Ae.verifyEvent, ha = {};
q(ha, {
  Application: () => gc,
  BadgeAward: () => xa,
  BadgeDefinition: () => cc,
  BlockedRelaysList: () => Va,
  BookmarkList: () => Ka,
  Bookmarksets: () => ic,
  Calendar: () => xc,
  CalendarEventRSVP: () => Ac,
  ChannelCreation: () => po,
  ChannelHideMessage: () => wo,
  ChannelMessage: () => yo,
  ChannelMetadata: () => go,
  ChannelMuteUser: () => bo,
  ClassifiedListing: () => bc,
  ClientAuth: () => vo,
  CommunitiesList: () => Da,
  CommunityDefinition: () => _c,
  CommunityPostApproval: () => $a,
  Contacts: () => ma,
  CreateOrUpdateProduct: () => lc,
  CreateOrUpdateStall: () => uc,
  Curationsets: () => sc,
  Date: () => vc,
  DirectMessageRelaysList: () => Ja,
  DraftClassifiedListing: () => mc,
  DraftLong: () => hc,
  Emojisets: () => pc,
  EncryptedDirectMessage: () => va,
  EventDeletion: () => Ea,
  FileMetadata: () => _a,
  FileServerPreference: () => Ya,
  Followsets: () => nc,
  GenericRepost: () => ka,
  Genericlists: () => rc,
  GiftWrap: () => mo,
  HTTPAuth: () => On,
  Handlerinformation: () => Sc,
  Handlerrecommendation: () => kc,
  Highlights: () => Pa,
  InterestsList: () => Fa,
  Interestsets: () => fc,
  JobFeedback: () => Ua,
  JobRequest: () => Oa,
  JobResult: () => Ra,
  Label: () => Na,
  LightningPubRPC: () => Qa,
  LiveChatMessage: () => Ta,
  LiveEvent: () => yc,
  LongFormArticle: () => dc,
  Metadata: () => ya,
  Mutelist: () => Ga,
  NWCWalletInfo: () => Xa,
  NWCWalletRequest: () => Eo,
  NWCWalletResponse: () => tc,
  NostrConnect: () => ec,
  OpenTimestamps: () => Sa,
  Pinlist: () => ja,
  PrivateDirectMessage: () => Aa,
  ProblemTracker: () => Ba,
  ProfileBadges: () => ac,
  PublicChatsList: () => za,
  Reaction: () => $n,
  RecommendRelay: () => ba,
  RelayList: () => qa,
  Relaysets: () => oc,
  Report: () => La,
  Reporting: () => Ia,
  Repost: () => Nn,
  Seal: () => ho,
  SearchRelaysList: () => Wa,
  ShortTextNote: () => wa,
  Time: () => Ec,
  UserEmojiList: () => Za,
  UserStatuses: () => wc,
  Zap: () => Ma,
  ZapGoal: () => Ca,
  ZapRequest: () => Ha,
  classifyKind: () => pa,
  isEphemeralKind: () => uo,
  isKind: () => ga,
  isParameterizedReplaceableKind: () => lo,
  isRegularKind: () => co,
  isReplaceableKind: () => fo
});
function co(t) {
  return 1e3 <= t && t < 1e4 || [1, 2, 4, 5, 6, 7, 8, 16, 40, 41, 42, 43, 44].includes(t);
}
function fo(t) {
  return [0, 3].includes(t) || 1e4 <= t && t < 2e4;
}
function uo(t) {
  return 2e4 <= t && t < 3e4;
}
function lo(t) {
  return 3e4 <= t && t < 4e4;
}
function pa(t) {
  return co(t) ? "regular" : fo(t) ? "replaceable" : uo(t) ? "ephemeral" : lo(t) ? "parameterized" : "unknown";
}
function ga(t, e) {
  const n = e instanceof Array ? e : [e];
  return Ln(t) && n.includes(t.kind) || !1;
}
var ya = 0, wa = 1, ba = 2, ma = 3, va = 4, Ea = 5, Nn = 6, $n = 7, xa = 8, ho = 13, Aa = 14, ka = 16, po = 40, go = 41, yo = 42, wo = 43, bo = 44, Sa = 1040, mo = 1059, _a = 1063, Ta = 1311, Ba = 1971, La = 1984, Ia = 1984, Na = 1985, $a = 4550, Oa = 5999, Ra = 6999, Ua = 7e3, Ca = 9041, Ha = 9734, Ma = 9735, Pa = 9802, Ga = 1e4, ja = 10001, qa = 10002, Ka = 10003, Da = 10004, za = 10005, Va = 10006, Wa = 10007, Fa = 10015, Za = 10030, Ja = 10050, Ya = 10096, Xa = 13194, Qa = 21e3, vo = 22242, Eo = 23194, tc = 23195, ec = 24133, On = 27235, nc = 3e4, rc = 30001, oc = 30002, ic = 30003, sc = 30004, ac = 30008, cc = 30009, fc = 30015, uc = 30017, lc = 30018, dc = 30023, hc = 30024, pc = 30030, gc = 30078, yc = 30311, wc = 30315, bc = 30402, mc = 30403, vc = 31922, Ec = 31923, xc = 31924, Ac = 31925, kc = 31989, Sc = 31990, _c = 34550, Tc = {};
q(Tc, {
  getHex64: () => Rn,
  getInt: () => xo,
  getSubscriptionId: () => Bc,
  matchEventId: () => Lc,
  matchEventKind: () => Nc,
  matchEventPubkey: () => Ic
});
function Rn(t, e) {
  let n = e.length + 3, r = t.indexOf(`"${e}":`) + n, o = t.slice(r).indexOf('"') + r + 1;
  return t.slice(o, o + 64);
}
function xo(t, e) {
  let n = e.length, r = t.indexOf(`"${e}":`) + n + 3, o = t.slice(r), i = Math.min(o.indexOf(","), o.indexOf("}"));
  return parseInt(o.slice(0, i), 10);
}
function Bc(t) {
  let e = t.slice(0, 22).indexOf('"EVENT"');
  if (e === -1)
    return null;
  let n = t.slice(e + 7 + 1).indexOf('"');
  if (n === -1)
    return null;
  let r = e + 7 + 1 + n, o = t.slice(r + 1, 80).indexOf('"');
  if (o === -1)
    return null;
  let i = r + 1 + o;
  return t.slice(r + 1, i);
}
function Lc(t, e) {
  return e === Rn(t, "id");
}
function Ic(t, e) {
  return e === Rn(t, "pubkey");
}
function Nc(t, e) {
  return e === xo(t, "kind");
}
var $c = {};
q($c, {
  makeAuthEvent: () => Oc
});
function Oc(t, e) {
  return {
    kind: vo,
    created_at: Math.floor(Date.now() / 1e3),
    tags: [
      ["relay", t],
      ["challenge", e]
    ],
    content: ""
  };
}
var Rc;
try {
  Rc = WebSocket;
} catch {
}
var Uc;
try {
  Uc = WebSocket;
} catch {
}
var Cc = {};
q(Cc, {
  BECH32_REGEX: () => Ao,
  Bech32MaxSize: () => Un,
  NostrTypeGuard: () => Hc,
  decode: () => ke,
  encodeBytes: () => _e,
  naddrEncode: () => Dc,
  neventEncode: () => Kc,
  noteEncode: () => jc,
  nprofileEncode: () => qc,
  npubEncode: () => Gc,
  nsecEncode: () => Pc
});
var Hc = {
  isNProfile: (t) => /^nprofile1[a-z\d]+$/.test(t || ""),
  isNEvent: (t) => /^nevent1[a-z\d]+$/.test(t || ""),
  isNAddr: (t) => /^naddr1[a-z\d]+$/.test(t || ""),
  isNSec: (t) => /^nsec1[a-z\d]{58}$/.test(t || ""),
  isNPub: (t) => /^npub1[a-z\d]{58}$/.test(t || ""),
  isNote: (t) => /^note1[a-z\d]+$/.test(t || ""),
  isNcryptsec: (t) => /^ncryptsec1[a-z\d]+$/.test(t || "")
}, Un = 5e3, Ao = /[\x21-\x7E]{1,83}1[023456789acdefghjklmnpqrstuvwxyz]{6,}/;
function Mc(t) {
  const e = new Uint8Array(4);
  return e[0] = t >> 24 & 255, e[1] = t >> 16 & 255, e[2] = t >> 8 & 255, e[3] = t & 255, e;
}
function ke(t) {
  let { prefix: e, words: n } = Wt.decode(t, Un), r = new Uint8Array(Wt.fromWords(n));
  switch (e) {
    case "nprofile": {
      let o = Ze(r);
      if (!o[0]?.[0])
        throw new Error("missing TLV 0 for nprofile");
      if (o[0][0].length !== 32)
        throw new Error("TLV 0 should be 32 bytes");
      return {
        type: "nprofile",
        data: {
          pubkey: K(o[0][0]),
          relays: o[1] ? o[1].map((i) => lt.decode(i)) : []
        }
      };
    }
    case "nevent": {
      let o = Ze(r);
      if (!o[0]?.[0])
        throw new Error("missing TLV 0 for nevent");
      if (o[0][0].length !== 32)
        throw new Error("TLV 0 should be 32 bytes");
      if (o[2] && o[2][0].length !== 32)
        throw new Error("TLV 2 should be 32 bytes");
      if (o[3] && o[3][0].length !== 4)
        throw new Error("TLV 3 should be 4 bytes");
      return {
        type: "nevent",
        data: {
          id: K(o[0][0]),
          relays: o[1] ? o[1].map((i) => lt.decode(i)) : [],
          author: o[2]?.[0] ? K(o[2][0]) : void 0,
          kind: o[3]?.[0] ? parseInt(K(o[3][0]), 16) : void 0
        }
      };
    }
    case "naddr": {
      let o = Ze(r);
      if (!o[0]?.[0])
        throw new Error("missing TLV 0 for naddr");
      if (!o[2]?.[0])
        throw new Error("missing TLV 2 for naddr");
      if (o[2][0].length !== 32)
        throw new Error("TLV 2 should be 32 bytes");
      if (!o[3]?.[0])
        throw new Error("missing TLV 3 for naddr");
      if (o[3][0].length !== 4)
        throw new Error("TLV 3 should be 4 bytes");
      return {
        type: "naddr",
        data: {
          identifier: lt.decode(o[0][0]),
          pubkey: K(o[2][0]),
          kind: parseInt(K(o[3][0]), 16),
          relays: o[1] ? o[1].map((i) => lt.decode(i)) : []
        }
      };
    }
    case "nsec":
      return { type: e, data: r };
    case "npub":
    case "note":
      return { type: e, data: K(r) };
    default:
      throw new Error(`unknown prefix ${e}`);
  }
}
function Ze(t) {
  let e = {}, n = t;
  for (; n.length > 0; ) {
    let r = n[0], o = n[1], i = n.slice(2, 2 + o);
    if (n = n.slice(2 + o), i.length < o)
      throw new Error(`not enough data to read on TLV ${r}`);
    e[r] = e[r] || [], e[r].push(i);
  }
  return e;
}
function Pc(t) {
  return _e("nsec", t);
}
function Gc(t) {
  return _e("npub", Z(t));
}
function jc(t) {
  return _e("note", Z(t));
}
function Se(t, e) {
  let n = Wt.toWords(e);
  return Wt.encode(t, n, Un);
}
function _e(t, e) {
  return Se(t, e);
}
function qc(t) {
  let e = Cn({
    0: [Z(t.pubkey)],
    1: (t.relays || []).map((n) => et.encode(n))
  });
  return Se("nprofile", e);
}
function Kc(t) {
  let e;
  t.kind !== void 0 && (e = Mc(t.kind));
  let n = Cn({
    0: [Z(t.id)],
    1: (t.relays || []).map((r) => et.encode(r)),
    2: t.author ? [Z(t.author)] : [],
    3: e ? [new Uint8Array(e)] : []
  });
  return Se("nevent", n);
}
function Dc(t) {
  let e = new ArrayBuffer(4);
  new DataView(e).setUint32(0, t.kind, !1);
  let n = Cn({
    0: [et.encode(t.identifier)],
    1: (t.relays || []).map((r) => et.encode(r)),
    2: [Z(t.pubkey)],
    3: [new Uint8Array(e)]
  });
  return Se("naddr", n);
}
function Cn(t) {
  let e = [];
  return Object.entries(t).reverse().forEach(([n, r]) => {
    r.forEach((o) => {
      let i = new Uint8Array(o.length + 2);
      i.set([parseInt(n)], 0), i.set([o.length], 1), i.set(o, 2), e.push(i);
    });
  }), we(...e);
}
var zc = {};
q(zc, {
  decrypt: () => Vc,
  encrypt: () => ko
});
async function ko(t, e, n) {
  const r = t instanceof Uint8Array ? K(t) : t, o = Ft.getSharedSecret(r, "02" + e), i = So(o);
  let s = Uint8Array.from(St(16)), c = et.encode(n), a = eo(i, s).encrypt(c), f = dt.encode(new Uint8Array(a)), l = dt.encode(new Uint8Array(s.buffer));
  return `${f}?iv=${l}`;
}
async function Vc(t, e, n) {
  const r = t instanceof Uint8Array ? K(t) : t;
  let [o, i] = n.split("?iv="), s = Ft.getSharedSecret(r, "02" + e), c = So(s), a = dt.decode(i), f = dt.decode(o), l = eo(c, a).decrypt(f);
  return lt.decode(l);
}
function So(t) {
  return t.slice(1, 33);
}
var Wc = {};
q(Wc, {
  NIP05_REGEX: () => Hn,
  isNip05: () => Fc,
  isValid: () => Yc,
  queryProfile: () => _o,
  searchDomain: () => Jc,
  useFetchImplementation: () => Zc
});
var Hn = /^(?:([\w.+-]+)@)?([\w_-]+(\.[\w_-]+)+)$/, Fc = (t) => Hn.test(t || ""), Te;
try {
  Te = fetch;
} catch {
}
function Zc(t) {
  Te = t;
}
async function Jc(t, e = "") {
  try {
    const n = `https://${t}/.well-known/nostr.json?name=${e}`, r = await Te(n, { redirect: "manual" });
    if (r.status !== 200)
      throw Error("Wrong response code");
    return (await r.json()).names;
  } catch {
    return {};
  }
}
async function _o(t) {
  const e = t.match(Hn);
  if (!e)
    return null;
  const [, n = "_", r] = e;
  try {
    const o = `https://${r}/.well-known/nostr.json?name=${n}`, i = await Te(o, { redirect: "manual" });
    if (i.status !== 200)
      throw Error("Wrong response code");
    const s = await i.json(), c = s.names[n];
    return c ? { pubkey: c, relays: s.relays?.[c] } : null;
  } catch {
    return null;
  }
}
async function Yc(t, e) {
  const n = await _o(e);
  return n ? n.pubkey === t : !1;
}
var Xc = {};
q(Xc, {
  parse: () => Qc
});
function Qc(t) {
  const e = {
    reply: void 0,
    root: void 0,
    mentions: [],
    profiles: [],
    quotes: []
  };
  let n, r;
  for (let o = t.tags.length - 1; o >= 0; o--) {
    const i = t.tags[o];
    if (i[0] === "e" && i[1]) {
      const [s, c, a, f, l] = i, u = {
        id: c,
        relays: a ? [a] : [],
        author: l
      };
      if (f === "root") {
        e.root = u;
        continue;
      }
      if (f === "reply") {
        e.reply = u;
        continue;
      }
      if (f === "mention") {
        e.mentions.push(u);
        continue;
      }
      n ? r = u : n = u, e.mentions.push(u);
      continue;
    }
    if (i[0] === "q" && i[1]) {
      const [s, c, a] = i;
      e.quotes.push({
        id: c,
        relays: a ? [a] : []
      });
    }
    if (i[0] === "p" && i[1]) {
      e.profiles.push({
        pubkey: i[1],
        relays: i[2] ? [i[2]] : []
      });
      continue;
    }
  }
  return e.root || (e.root = r || n || e.reply), e.reply || (e.reply = n || e.root), [e.reply, e.root].forEach((o) => {
    if (!o)
      return;
    let i = e.mentions.indexOf(o);
    if (i !== -1 && e.mentions.splice(i, 1), o.author) {
      let s = e.profiles.find((c) => c.pubkey === o.author);
      s && s.relays && (o.relays || (o.relays = []), s.relays.forEach((c) => {
        o.relays?.indexOf(c) === -1 && o.relays.push(c);
      }), s.relays = o.relays);
    }
  }), e.mentions.forEach((o) => {
    if (o.author) {
      let i = e.profiles.find((s) => s.pubkey === o.author);
      i && i.relays && (o.relays || (o.relays = []), i.relays.forEach((s) => {
        o.relays.indexOf(s) === -1 && o.relays.push(s);
      }), i.relays = o.relays);
    }
  }), e;
}
var tf = {};
q(tf, {
  fetchRelayInformation: () => nf,
  useFetchImplementation: () => ef
});
var To;
try {
  To = fetch;
} catch {
}
function ef(t) {
  To = t;
}
async function nf(t) {
  return await (await fetch(t.replace("ws://", "http://").replace("wss://", "https://"), {
    headers: { Accept: "application/nostr+json" }
  })).json();
}
var rf = {};
q(rf, {
  fastEventHash: () => Lo,
  getPow: () => Bo,
  minePow: () => of
});
function Bo(t) {
  let e = 0;
  for (let n = 0; n < 64; n += 8) {
    const r = parseInt(t.substring(n, n + 8), 16);
    if (r === 0)
      e += 32;
    else {
      e += Math.clz32(r);
      break;
    }
  }
  return e;
}
function of(t, e) {
  let n = 0;
  const r = t, o = ["nonce", n.toString(), e.toString()];
  for (r.tags.push(o); ; ) {
    const i = Math.floor((/* @__PURE__ */ new Date()).getTime() / 1e3);
    if (i !== r.created_at && (n = 0, r.created_at = i), o[1] = (++n).toString(), r.id = Lo(r), Bo(r.id) >= e)
      break;
  }
  return r;
}
function Lo(t) {
  return K(
    Zt(et.encode(JSON.stringify([0, t.pubkey, t.created_at, t.kind, t.tags, t.content])))
  );
}
var sf = {};
q(sf, {
  finishRepostEvent: () => af,
  getRepostedEvent: () => cf,
  getRepostedEventPointer: () => Io
});
function af(t, e, n, r) {
  return at(
    {
      kind: Nn,
      tags: [...t.tags ?? [], ["e", e.id, n], ["p", e.pubkey]],
      content: t.content === "" ? "" : JSON.stringify(e),
      created_at: t.created_at
    },
    r
  );
}
function Io(t) {
  if (t.kind !== Nn)
    return;
  let e, n;
  for (let r = t.tags.length - 1; r >= 0 && (e === void 0 || n === void 0); r--) {
    const o = t.tags[r];
    o.length >= 2 && (o[0] === "e" && e === void 0 ? e = o : o[0] === "p" && n === void 0 && (n = o));
  }
  if (e !== void 0)
    return {
      id: e[1],
      relays: [e[2], n?.[2]].filter((r) => typeof r == "string"),
      author: n?.[1]
    };
}
function cf(t, { skipVerification: e } = {}) {
  const n = Io(t);
  if (n === void 0 || t.content === "")
    return;
  let r;
  try {
    r = JSON.parse(t.content);
  } catch {
    return;
  }
  if (r.id === n.id && !(!e && !Ht(r)))
    return r;
}
var ff = {};
q(ff, {
  NOSTR_URI_REGEX: () => Be,
  parse: () => lf,
  test: () => uf
});
var Be = new RegExp(`nostr:(${Ao.source})`);
function uf(t) {
  return typeof t == "string" && new RegExp(`^${Be.source}$`).test(t);
}
function lf(t) {
  const e = t.match(new RegExp(`^${Be.source}$`));
  if (!e)
    throw new Error(`Invalid Nostr URI: ${t}`);
  return {
    uri: e[0],
    value: e[1],
    decoded: ke(e[1])
  };
}
var df = {};
q(df, {
  finishReactionEvent: () => hf,
  getReactedEventPointer: () => pf
});
function hf(t, e, n) {
  const r = e.tags.filter((o) => o.length >= 2 && (o[0] === "e" || o[0] === "p"));
  return at(
    {
      ...t,
      kind: $n,
      tags: [...t.tags ?? [], ...r, ["e", e.id], ["p", e.pubkey]],
      content: t.content ?? "+"
    },
    n
  );
}
function pf(t) {
  if (t.kind !== $n)
    return;
  let e, n;
  for (let r = t.tags.length - 1; r >= 0 && (e === void 0 || n === void 0); r--) {
    const o = t.tags[r];
    o.length >= 2 && (o[0] === "e" && e === void 0 ? e = o : o[0] === "p" && n === void 0 && (n = o));
  }
  if (!(e === void 0 || n === void 0))
    return {
      id: e[1],
      relays: [e[2], n[2]].filter((r) => r !== void 0),
      author: n[1]
    };
}
var gf = {};
q(gf, {
  matchAll: () => yf,
  regex: () => Mn,
  replaceAll: () => wf
});
var Mn = () => new RegExp(`\\b${Be.source}\\b`, "g");
function* yf(t) {
  const e = t.matchAll(Mn());
  for (const n of e)
    try {
      const [r, o] = n;
      yield {
        uri: r,
        value: o,
        decoded: ke(o),
        start: n.index,
        end: n.index + r.length
      };
    } catch {
    }
}
function wf(t, e) {
  return t.replaceAll(Mn(), (n, r) => e({
    uri: n,
    value: r,
    decoded: ke(r)
  }));
}
var bf = {};
q(bf, {
  channelCreateEvent: () => mf,
  channelHideMessageEvent: () => xf,
  channelMessageEvent: () => Ef,
  channelMetadataEvent: () => vf,
  channelMuteUserEvent: () => Af
});
var mf = (t, e) => {
  let n;
  if (typeof t.content == "object")
    n = JSON.stringify(t.content);
  else if (typeof t.content == "string")
    n = t.content;
  else
    return;
  return at(
    {
      kind: po,
      tags: [...t.tags ?? []],
      content: n,
      created_at: t.created_at
    },
    e
  );
}, vf = (t, e) => {
  let n;
  if (typeof t.content == "object")
    n = JSON.stringify(t.content);
  else if (typeof t.content == "string")
    n = t.content;
  else
    return;
  return at(
    {
      kind: go,
      tags: [["e", t.channel_create_event_id], ...t.tags ?? []],
      content: n,
      created_at: t.created_at
    },
    e
  );
}, Ef = (t, e) => {
  const n = [["e", t.channel_create_event_id, t.relay_url, "root"]];
  return t.reply_to_channel_message_event_id && n.push(["e", t.reply_to_channel_message_event_id, t.relay_url, "reply"]), at(
    {
      kind: yo,
      tags: [...n, ...t.tags ?? []],
      content: t.content,
      created_at: t.created_at
    },
    e
  );
}, xf = (t, e) => {
  let n;
  if (typeof t.content == "object")
    n = JSON.stringify(t.content);
  else if (typeof t.content == "string")
    n = t.content;
  else
    return;
  return at(
    {
      kind: wo,
      tags: [["e", t.channel_message_event_id], ...t.tags ?? []],
      content: n,
      created_at: t.created_at
    },
    e
  );
}, Af = (t, e) => {
  let n;
  if (typeof t.content == "object")
    n = JSON.stringify(t.content);
  else if (typeof t.content == "string")
    n = t.content;
  else
    return;
  return at(
    {
      kind: bo,
      tags: [["p", t.pubkey_to_mute], ...t.tags ?? []],
      content: n,
      created_at: t.created_at
    },
    e
  );
}, kf = {};
q(kf, {
  EMOJI_SHORTCODE_REGEX: () => No,
  matchAll: () => Sf,
  regex: () => Pn,
  replaceAll: () => _f
});
var No = /:(\w+):/, Pn = () => new RegExp(`\\B${No.source}\\B`, "g");
function* Sf(t) {
  const e = t.matchAll(Pn());
  for (const n of e)
    try {
      const [r, o] = n;
      yield {
        shortcode: r,
        name: o,
        start: n.index,
        end: n.index + r.length
      };
    } catch {
    }
}
function _f(t, e) {
  return t.replaceAll(Pn(), (n, r) => e({
    shortcode: n,
    name: r
  }));
}
var Tf = {};
q(Tf, {
  useFetchImplementation: () => Bf,
  validateGithub: () => Lf
});
var Gn;
try {
  Gn = fetch;
} catch {
}
function Bf(t) {
  Gn = t;
}
async function Lf(t, e, n) {
  try {
    return await (await Gn(`https://gist.github.com/${e}/${n}/raw`)).text() === `Verifying that I control the following Nostr public key: ${t}`;
  } catch {
    return !1;
  }
}
var wt = {};
q(wt, {
  decrypt: () => Dn,
  encrypt: () => Kn,
  getConversationKey: () => jn,
  v2: () => Rf
});
var $o = 1, Oo = 65535;
function jn(t, e) {
  const n = Ft.getSharedSecret(t, "02" + e).subarray(1, 33);
  return ea(Zt, n, "nip44-v2");
}
function Ro(t, e) {
  const n = na(Zt, t, e, 76);
  return {
    chacha_key: n.subarray(0, 32),
    chacha_nonce: n.subarray(32, 44),
    hmac_key: n.subarray(44, 76)
  };
}
function qn(t) {
  if (!Number.isSafeInteger(t) || t < 1)
    throw new Error("expected positive integer");
  if (t <= 32)
    return 32;
  const e = 1 << Math.floor(Math.log2(t - 1)) + 1, n = e <= 256 ? 32 : e / 8;
  return n * (Math.floor((t - 1) / n) + 1);
}
function If(t) {
  if (!Number.isSafeInteger(t) || t < $o || t > Oo)
    throw new Error("invalid plaintext size: must be between 1 and 65535 bytes");
  const e = new Uint8Array(2);
  return new DataView(e.buffer).setUint16(0, t, !1), e;
}
function Nf(t) {
  const e = et.encode(t), n = e.length, r = If(n), o = new Uint8Array(qn(n) - n);
  return we(r, e, o);
}
function $f(t) {
  const e = new DataView(t.buffer).getUint16(0), n = t.subarray(2, 2 + e);
  if (e < $o || e > Oo || n.length !== e || t.length !== 2 + qn(e))
    throw new Error("invalid padding");
  return lt.decode(n);
}
function Uo(t, e, n) {
  if (n.length !== 32)
    throw new Error("AAD associated data must be 32 bytes");
  const r = we(n, e);
  return xe(Zt, t, r);
}
function Of(t) {
  if (typeof t != "string")
    throw new Error("payload must be a valid string");
  const e = t.length;
  if (e < 132 || e > 87472)
    throw new Error("invalid payload length: " + e);
  if (t[0] === "#")
    throw new Error("unknown encryption version");
  let n;
  try {
    n = dt.decode(t);
  } catch (i) {
    throw new Error("invalid base64: " + i.message);
  }
  const r = n.length;
  if (r < 99 || r > 65603)
    throw new Error("invalid data length: " + r);
  const o = n[0];
  if (o !== 2)
    throw new Error("unknown encryption version " + o);
  return {
    nonce: n.subarray(1, 33),
    ciphertext: n.subarray(33, -32),
    mac: n.subarray(-32)
  };
}
function Kn(t, e, n = St(32)) {
  const { chacha_key: r, chacha_nonce: o, hmac_key: i } = Ro(e, n), s = Nf(t), c = io(r, o, s), a = Uo(i, c, n);
  return dt.encode(we(new Uint8Array([2]), n, c, a));
}
function Dn(t, e) {
  const { nonce: n, ciphertext: r, mac: o } = Of(t), { chacha_key: i, chacha_nonce: s, hmac_key: c } = Ro(e, n), a = Uo(c, r, n);
  if (!Cs(a, o))
    throw new Error("invalid MAC");
  const f = io(i, s, r);
  return $f(f);
}
var Rf = {
  utils: {
    getConversationKey: jn,
    calcPaddedLen: qn
  },
  encrypt: Kn,
  decrypt: Dn
}, Uf = {};
q(Uf, {
  makeNwcRequestEvent: () => Hf,
  parseConnectionString: () => Cf
});
function Cf(t) {
  const { pathname: e, searchParams: n } = new URL(t), r = e, o = n.get("relay"), i = n.get("secret");
  if (!r || !o || !i)
    throw new Error("invalid connection string");
  return { pubkey: r, relay: o, secret: i };
}
async function Hf(t, e, n) {
  const o = await ko(e, t, JSON.stringify({
    method: "pay_invoice",
    params: {
      invoice: n
    }
  })), i = {
    kind: Eo,
    created_at: Math.round(Date.now() / 1e3),
    content: o,
    tags: [["p", t]]
  };
  return at(i, e);
}
var Mf = {};
q(Mf, {
  getZapEndpoint: () => Gf,
  makeZapReceipt: () => Kf,
  makeZapRequest: () => jf,
  useFetchImplementation: () => Pf,
  validateZapRequest: () => qf
});
var zn;
try {
  zn = fetch;
} catch {
}
function Pf(t) {
  zn = t;
}
async function Gf(t) {
  try {
    let e = "", { lud06: n, lud16: r } = JSON.parse(t.content);
    if (n) {
      let { words: s } = Wt.decode(n, 1e3), c = Wt.fromWords(s);
      e = lt.decode(c);
    } else if (r) {
      let [s, c] = r.split("@");
      e = new URL(`/.well-known/lnurlp/${s}`, `https://${c}`).toString();
    } else
      return null;
    let i = await (await zn(e)).json();
    if (i.allowsNostr && i.nostrPubkey)
      return i.callback;
  } catch {
  }
  return null;
}
function jf({
  profile: t,
  event: e,
  amount: n,
  relays: r,
  comment: o = ""
}) {
  if (!n)
    throw new Error("amount not given");
  if (!t)
    throw new Error("profile not given");
  let i = {
    kind: 9734,
    created_at: Math.round(Date.now() / 1e3),
    content: o,
    tags: [
      ["p", t],
      ["amount", n.toString()],
      ["relays", ...r]
    ]
  };
  return e && i.tags.push(["e", e]), i;
}
function qf(t) {
  let e;
  try {
    e = JSON.parse(t);
  } catch {
    return "Invalid zap request JSON.";
  }
  if (!Ln(e))
    return "Zap request is not a valid Nostr event.";
  if (!Ht(e))
    return "Invalid signature on zap request.";
  let n = e.tags.find(([i, s]) => i === "p" && s);
  if (!n)
    return "Zap request doesn't have a 'p' tag.";
  if (!n[1].match(/^[a-f0-9]{64}$/))
    return "Zap request 'p' tag is not valid hex.";
  let r = e.tags.find(([i, s]) => i === "e" && s);
  return r && !r[1].match(/^[a-f0-9]{64}$/) ? "Zap request 'e' tag is not valid hex." : e.tags.find(([i, s]) => i === "relays" && s) ? null : "Zap request doesn't have a 'relays' tag.";
}
function Kf({
  zapRequest: t,
  preimage: e,
  bolt11: n,
  paidAt: r
}) {
  let o = JSON.parse(t), i = o.tags.filter(([c]) => c === "e" || c === "p" || c === "a"), s = {
    kind: 9735,
    created_at: Math.round(r.getTime() / 1e3),
    content: "",
    tags: [...i, ["P", o.pubkey], ["bolt11", n], ["description", t]]
  };
  return e && s.tags.push(["preimage", e]), s;
}
var Df = {};
q(Df, {
  createRumor: () => Go,
  createSeal: () => jo,
  createWrap: () => qo,
  unwrapEvent: () => Ko,
  unwrapManyEvents: () => Wf,
  wrapEvent: () => un,
  wrapManyEvents: () => Vf
});
var zf = 2 * 24 * 60 * 60, Co = () => Math.round(Date.now() / 1e3), Ho = () => Math.round(Co() - Math.random() * zf), Mo = (t, e) => jn(t, e), Po = (t, e, n) => Kn(JSON.stringify(t), Mo(e, n)), vr = (t, e) => JSON.parse(Dn(t.content, Mo(e, t.pubkey)));
function Go(t, e) {
  const n = {
    created_at: Co(),
    content: "",
    tags: [],
    ...t,
    pubkey: Y(e)
  };
  return n.id = Ct(n), n;
}
function jo(t, e, n) {
  return at(
    {
      kind: ho,
      content: Po(t, e, n),
      created_at: Ho(),
      tags: []
    },
    e
  );
}
function qo(t, e) {
  const n = da();
  return at(
    {
      kind: mo,
      content: Po(t, n, e),
      created_at: Ho(),
      tags: [["p", e]]
    },
    n
  );
}
function un(t, e, n) {
  const r = Go(t, e), o = jo(r, e, n);
  return qo(o, n);
}
function Vf(t, e, n) {
  if (!n || n.length === 0)
    throw new Error("At least one recipient is required.");
  const r = Y(e), o = [un(t, e, r)];
  return n.forEach((i) => {
    o.push(un(t, e, i));
  }), o;
}
function Ko(t, e) {
  const n = vr(t, e);
  return vr(n, e);
}
function Wf(t, e) {
  let n = [];
  return t.forEach((r) => {
    n.push(Ko(r, e));
  }), n.sort((r, o) => r.created_at - o.created_at), n;
}
var Ff = {};
q(Ff, {
  getToken: () => Zf,
  hashPayload: () => Vn,
  unpackEventFromToken: () => zo,
  validateEvent: () => Yo,
  validateEventKind: () => Wo,
  validateEventMethodTag: () => Zo,
  validateEventPayloadTag: () => Jo,
  validateEventTimestamp: () => Vo,
  validateEventUrlTag: () => Fo,
  validateToken: () => Jf
});
var Do = "Nostr ";
async function Zf(t, e, n, r = !1, o) {
  const i = {
    kind: On,
    tags: [
      ["u", t],
      ["method", e]
    ],
    created_at: Math.round((/* @__PURE__ */ new Date()).getTime() / 1e3),
    content: ""
  };
  o && i.tags.push(["payload", Vn(o)]);
  const s = await n(i);
  return (r ? Do : "") + dt.encode(et.encode(JSON.stringify(s)));
}
async function Jf(t, e, n) {
  const r = await zo(t).catch((i) => {
    throw i;
  });
  return await Yo(r, e, n).catch((i) => {
    throw i;
  });
}
async function zo(t) {
  if (!t)
    throw new Error("Missing token");
  t = t.replace(Do, "");
  const e = lt.decode(dt.decode(t));
  if (!e || e.length === 0 || !e.startsWith("{"))
    throw new Error("Invalid token");
  return JSON.parse(e);
}
function Vo(t) {
  return t.created_at ? Math.round((/* @__PURE__ */ new Date()).getTime() / 1e3) - t.created_at < 60 : !1;
}
function Wo(t) {
  return t.kind === On;
}
function Fo(t, e) {
  const n = t.tags.find((r) => r[0] === "u");
  return n ? n.length > 0 && n[1] === e : !1;
}
function Zo(t, e) {
  const n = t.tags.find((r) => r[0] === "method");
  return n ? n.length > 0 && n[1].toLowerCase() === e.toLowerCase() : !1;
}
function Vn(t) {
  const e = Zt(et.encode(JSON.stringify(t)));
  return K(e);
}
function Jo(t, e) {
  const n = t.tags.find((o) => o[0] === "payload");
  if (!n)
    return !1;
  const r = Vn(e);
  return n.length > 0 && n[1] === r;
}
async function Yo(t, e, n, r) {
  if (!Ht(t))
    throw new Error("Invalid nostr event, signature invalid");
  if (!Wo(t))
    throw new Error("Invalid nostr event, kind invalid");
  if (!Vo(t))
    throw new Error("Invalid nostr event, created_at timestamp invalid");
  if (!Fo(t, e))
    throw new Error("Invalid nostr event, url tag invalid");
  if (!Zo(t, n))
    throw new Error("Invalid nostr event, method tag invalid");
  if (r && typeof r == "object" && Object.keys(r).length > 0 && !Jo(t, r))
    throw new Error("Invalid nostr event, payload tag does not match request body hash");
  return !0;
}
const Xo = 13, Yf = /^[0-9a-f]{64}$/, j = (t) => typeof t == "string" && Yf.test(t);
function ht(t) {
  if (!t || typeof t != "object") return !1;
  const e = t;
  if (!j(e.pubkey) || !j(e.id) || typeof e.sig != "string" || !Number.isInteger(e.created_at) || !Number.isInteger(e.kind) || typeof e.content != "string" || !Array.isArray(e.tags)) return !1;
  try {
    return Ct(e) === e.id && Ht({ ...e });
  } catch {
    return !1;
  }
}
function Wn(t) {
  if (!t || typeof t != "object") throw new Error("the rumor is not an event");
  const e = t;
  if (!j(e.pubkey)) throw new Error("the rumor has no author");
  if (!Number.isInteger(e.created_at) || !Number.isInteger(e.kind) || typeof e.content != "string" || !Array.isArray(e.tags) || !e.tags.every((r) => Array.isArray(r) && r.every((o) => typeof o == "string"))) throw new Error("the rumor is not an event");
  const n = {};
  for (const [r, o] of Object.entries(e)) r !== "id" && r !== "sig" && (n[r] = o);
  return { ...n, id: Ct(n) };
}
const Xf = (t) => ({ id: t.id, pubkey: t.pubkey, created_at: t.created_at, kind: t.kind, tags: t.tags, content: t.content }), Er = (t) => JSON.stringify(Xf(t));
function Qo(t, e, n) {
  const r = { kind: e.kind, created_at: e.created_at, tags: e.tags, content: e.content, pubkey: Y(t) };
  return r.id = Ct(r), r.sig = K(Dt.sign(r.id, t, n ?? St(32))), r;
}
const Qf = 8570, Lt = 8571, Le = 8572, tu = 20, ti = 6e4, eu = 4e4, ge = 900, nu = 300, ru = /^[1-9][0-9]{0,8}$/, ou = (t) => new TextEncoder().encode(t).length, ei = (t, e) => t.tags.filter((n) => n[0] === e && typeof n[1] == "string").map((n) => n[1]), xr = (t, e) => {
  const n = ei(t, e);
  return n.length === 1 ? n[0] : void 0;
}, ni = (t, e) => wt.v2.utils.getConversationKey(t, e), ri = () => Math.floor(Date.now() / 1e3), iu = (t, e) => t?.nonce?.(e);
function su(t, e) {
  if (!ht(t) || t.kind !== Qf || t.pubkey !== e || t.content !== "") return null;
  const n = xr(t, "p"), r = xr(t, "n"), o = ei(t, "prev");
  if (!j(n) || !r || !ru.test(r)) return null;
  const i = Number(r);
  if (i === 1 ? o.length !== 0 : o.length !== 1 || !j(o[0])) return null;
  const s = [], c = [];
  for (const a of t.tags) {
    if (a[0] !== "device") continue;
    if (!j(a[1]) || a.length > 3 || a[2] === "self" && a[1] !== n) return null;
    if (a.length === 3 && a[2] !== "reader" && a[2] !== "self") continue;
    const f = a[2] === "reader" ? c : s;
    if (s.includes(a[1]) || c.includes(a[1])) return null;
    f.push(a[1]);
  }
  return s.length > tu || t.tags.some((a) => a[0] === "device" && a[2] === "self") && s.length !== 1 ? null : { id: t.id, account: n, n: i, ...i > 1 ? { prev: o[0] } : {}, devices: s, readers: c, created_at: t.created_at };
}
const au = (t) => [...t.devices, ...t.readers], cu = (t, e, n, r, o = 0) => {
  if (ou(Er(e)) > eu) throw new Error("the message is too long to encrypt");
  return Qo(t, { kind: Xo, created_at: r?.sealAt ?? r?.at ?? ri(), tags: [], content: wt.v2.encrypt(Er(e), ni(t, n), iu(r, o)) }, r?.aux);
};
function fu(t, e, n, r, o, i = []) {
  const s = Wn(e);
  return { kind: Le, created_at: o?.at ?? ri(), tags: [["h", r], ["d", n], ...[...new Set(i)].filter(j).map((c) => ["p", c])], content: JSON.stringify(cu(t, s, n, o, 0)) };
}
function uu(t, e) {
  let n;
  try {
    n = JSON.parse(e);
  } catch {
    throw new Error("the seal is not an event");
  }
  if (!ht(n) || n.kind !== Xo) throw new Error("the seal is not signed");
  let r;
  try {
    r = Wn(JSON.parse(wt.v2.decrypt(n.content, ni(Z(t), n.pubkey))));
  } catch {
    throw new Error("the seal does not open with this key");
  }
  return { seal: n, rumor: r };
}
function lu(t, e, n = Le) {
  if (!ht(e) || e.kind !== n) throw new Error("not a message");
  return uu(t, e.content);
}
const Fn = 1985, oe = "belfry/device", Zn = "member-device", Jn = 30 * 86400, Yn = 37 * 86400, Ie = "group", Ne = "thread", ie = "g:", $e = (t, e) => wt.v2.utils.getConversationKey(t, e), Oe = (t, e) => t.tags.filter((n) => n[0] === e), G = (t, e) => {
  const n = Oe(t, e);
  return n.length === 1 ? n[0][1] : void 0;
}, Xn = /^[1-9][0-9]{0,8}$/, oi = (t, e) => t?.nonce?.(e), Yt = () => Math.floor(Date.now() / 1e3), ln = (t, e) => t.id < e.id ? -1 : t.id > e.id ? 1 : 0, Re = (t) => Y(Z(t)), du = (t, e, n, r, o) => ({
  kind: Fn,
  created_at: o,
  content: "",
  tags: [["L", oe], ["l", Zn, oe], ["p", t], ["device", e], ["list", t, String(n)], ["h", r]]
});
function ye(t, e) {
  if (!ht(t) || t.kind !== Fn || t.pubkey !== e || G(t, "L") !== oe || !t.tags.some((s) => s[0] === "l" && s[1] === Zn && s[2] === oe)) return "proof";
  const n = G(t, "p"), r = G(t, "device"), o = G(t, "h"), i = Oe(t, "list");
  return !j(n) || !j(r) || !o || i.length !== 1 || i[0][1] !== n || !Xn.test(i[0][2] ?? "") ? "proof" : { id: t.id, account: n, device: r, group: o, listN: Number(i[0][2]), at: t.created_at };
}
const Ue = (t) => ["proof", JSON.stringify(t)];
function Qn(t) {
  const e = Oe(t, "proof");
  if (e.length === 1)
    try {
      return JSON.parse(e[0][1]);
    } catch {
      return;
    }
}
function hu(t, e, n) {
  return !ht(t) || t.kind !== 39002 && t.kind !== 39001 || t.pubkey !== e || G(t, "d") !== n ? null : new Set(t.tags.filter((r) => r[0] === "p" && j(r[1])).map((r) => r[1]));
}
function Ce(t, e, n, r, o, i) {
  const s = ye(t, i.belfry);
  if (typeof s == "string") return s;
  if (s.device !== e) return "proof_device";
  if (s.account !== n) return "proof_account";
  if (s.group !== r) return "proof_group";
  if (s.at > o + ge || o - s.at > Yn) return "proof_old";
  const c = i.knownListN?.(n, o);
  return c !== void 0 && s.listN < c ? "proof_behind" : i.members.has(n) ? s : "not_member";
}
const ii = (t) => JSON.stringify(t);
function si(t, e, n, r, o = 0) {
  const i = {};
  let s = o;
  for (const c of [...new Set(n)].sort()) i[c] = wt.v2.encrypt(e, $e(t, c), oi(r, s++));
  return i;
}
const pu = (t) => K(t?.oneTime ?? St(32));
function ai(t, e, n, r, o, i, s, c) {
  const a = Re(n), f = Y(t), l = c?.at ?? Yt(), u = [["h", e], ["d", a], ["n", String(r)], ...o ? [["prev", o]] : []], y = Qo(t, { kind: Lt, created_at: l, tags: u, content: "" }, c?.aux), h = JSON.stringify({ ...si(t, ii({ k: n, K: a, h: e, n: r }), i, c), maker: f, declare: y });
  if (new TextEncoder().encode(h).length > ti) throw new Error("too many devices for one announcement");
  return { kind: Lt, created_at: l, content: h, tags: [["h", e], ["d", a], ["role", Ie], ["n", String(r)], ...o ? [["prev", o]] : [], ["maker", f], Ue(s)] };
}
function dn(t, e, n, r = Yt()) {
  if (!ht(t) || t.kind !== Lt || G(t, "role") !== Ie) return "shape";
  const o = G(t, "h"), i = G(t, "d"), s = G(t, "n"), c = G(t, "prev"), a = G(t, "maker");
  if (o !== e || !j(i) || !Xn.test(s ?? "") || !j(a) || c !== void 0 && !j(c)) return "shape";
  const f = Number(s);
  if (f === 1 != (c === void 0)) return "shape";
  if (t.created_at > r + ge) return "future";
  let l;
  try {
    l = JSON.parse(t.content);
  } catch {
    return "shape";
  }
  if (!l || typeof l != "object" || l.maker !== a) return "shape";
  const u = l.declare;
  if (!ht(u) || u.kind !== Lt || u.pubkey !== a || G(u, "h") !== o || G(u, "d") !== i || G(u, "n") !== s || G(u, "prev") !== c || u.created_at > r + ge) return "declare";
  const y = Ce(Qn(t), a, t.pubkey, e, u.created_at, n);
  if (typeof y == "string") return y;
  const h = Object.keys(l).filter(j).sort();
  return { id: t.id, group: e, Gp: i, n: f, ...c ? { prev: c } : {}, maker: a, account: t.pubkey, at: u.created_at, devices: h };
}
const gu = (t, e) => {
  const n = [...new Set(e)].sort();
  return n.length === t.devices.length && n.every((r, o) => r === t.devices[o]);
};
function hn(t, e, n) {
  let r;
  try {
    r = JSON.parse(e.content);
  } catch {
    throw new Error("entry");
  }
  const o = r[Y(t)];
  if (typeof o != "string") return null;
  let i;
  try {
    i = JSON.parse(wt.v2.decrypt(o, $e(t, n.maker)));
  } catch {
    throw new Error("entry");
  }
  if (!j(i.k) || i.K !== n.Gp || i.h !== n.group || i.n !== n.n || Re(i.k) !== n.Gp) throw new Error("entry");
  return { Gs: i.k, Gp: n.Gp, group: n.group, n: n.n };
}
function ci(t, e = []) {
  if (!t.length) return null;
  const n = /* @__PURE__ */ new Map(), r = new Set(e);
  for (const s of t) (s.n === 1 || r.has(s.id)) && n.set(s.id, s);
  for (let s = !0; s; ) {
    s = !1;
    for (const c of t) {
      if (n.has(c.id) || !c.prev) continue;
      const a = n.get(c.prev);
      (a && a.n === c.n - 1 || !a && r.has(c.prev)) && (n.set(c.id, c), s = !0);
    }
  }
  const o = n.size ? [...n.values()] : t, i = Math.max(...o.map((s) => s.n));
  return o.filter((s) => s.n === i).sort(ln)[0];
}
const fi = (t, e = Yt()) => e - t.at > Yn;
function ui(t, e, n = Yt()) {
  if (!t) return ["no_key"];
  const r = new Set(e), o = new Set(t.devices), i = [];
  return n - t.at >= Jn && i.push("old"), [...r].some((s) => !o.has(s)) && i.push("device_added"), [...o].some((s) => !r.has(s)) && i.push("device_removed"), i;
}
function Ot(t, e, n, r, o, i, s) {
  const c = Re(n), a = Y(t), f = i?.at ?? Yt(), l = ii({ k: n, K: c, h: e }), u = {};
  r.group && (u[ie + r.group.Gp] = wt.v2.encrypt(l, $e(t, r.group.Gp), oi(i, 0))), Object.assign(u, si(t, l, r.devices, i, 1));
  const y = JSON.stringify({ ...u, maker: a });
  if (new TextEncoder().encode(y).length > ti) throw new Error("too many devices for one envelope");
  return {
    kind: Lt,
    created_at: f,
    content: y,
    tags: [
      ["h", e],
      ["d", c],
      ["role", Ne],
      ["maker", a],
      ...r.group ? [["for", r.group.id, r.group.Gp, String(r.group.n)]] : [],
      ...s ? [["prev-thread", s]] : [],
      Ue(o)
    ]
  };
}
function li(t, e, n, r = Yt()) {
  if (!ht(t) || t.kind !== Lt || G(t, "role") !== Ne) return "shape";
  const o = G(t, "d"), i = G(t, "maker"), s = G(t, "prev-thread");
  if (G(t, "h") !== e || !j(o) || !j(i) || s !== void 0 && !j(s)) return "shape";
  const c = Oe(t, "for");
  if (c.length > 1 || c[0] && (!c[0][1] || !j(c[0][2]) || !Xn.test(c[0][3] ?? ""))) return "shape";
  if (t.created_at > r + ge) return "future";
  let a;
  try {
    a = JSON.parse(t.content);
  } catch {
    return "shape";
  }
  if (!a || typeof a != "object" || a.maker !== i) return "shape";
  const f = Object.keys(a).filter((u) => u.startsWith(ie));
  if (f.length > 1 || f[0] && (!c[0] || f[0] !== ie + c[0][2]) || c[0] && !f[0]) return "shape";
  const l = Ce(Qn(t), i, t.pubkey, e, t.created_at, n);
  return typeof l == "string" ? l : {
    id: t.id,
    thread: e,
    Tp: o,
    maker: i,
    account: t.pubkey,
    at: t.created_at,
    ...c[0] ? { for: { group: c[0][1], Gp: c[0][2], n: Number(c[0][3]) }, gEntry: f[0] } : {},
    ...s ? { prevThread: s } : {},
    devices: Object.keys(a).filter(j).sort()
  };
}
function pn(t, e, n) {
  let r;
  try {
    r = JSON.parse(t.content);
  } catch {
    throw new Error("entry");
  }
  let o, i;
  if ("device" in n)
    i = n.device, o = r[Y(n.device)];
  else {
    if (!e.for || e.for.Gp !== n.group.Gp || e.for.group !== n.group.group) return null;
    i = Z(n.group.Gs), o = r[ie + n.group.Gp];
  }
  if (typeof o != "string") return null;
  let s;
  try {
    s = JSON.parse(wt.v2.decrypt(o, $e(i, e.maker)));
  } catch {
    throw new Error("entry");
  }
  if (!j(s.k) || s.K !== e.Tp || s.h !== e.thread || Re(s.k) !== e.Tp) throw new Error("entry");
  return { Ts: s.k, Tp: e.Tp, thread: e.thread };
}
function fe(t) {
  const e = /* @__PURE__ */ new Map();
  for (const r of t) if (r.prevThread) {
    const o = e.get(r.prevThread) ?? [];
    o.push(r), e.set(r.prevThread, o);
  }
  if (!t.some((r) => !r.prevThread)) return null;
  let n = t.filter((r) => !r.prevThread).sort(ln)[0].Tp;
  for (let r = 0; r < t.length; r++) {
    const o = (e.get(n) ?? []).filter((i) => i.Tp !== n).sort(ln)[0];
    if (!o) break;
    n = o.Tp;
  }
  return n;
}
function di(t, e, n, r, o, i, s = []) {
  const c = fu(t, e, n, r, i);
  return { ...c, tags: [...c.tags, ...s, Ue(o)] };
}
function hi(t, e, n, r) {
  if (!ht(e) || e.kind !== Le || G(e, "h") !== n) return "shape";
  let o;
  try {
    o = lu(t, e);
  } catch {
    return "entry";
  }
  if (e.pubkey !== o.rumor.pubkey || G(o.rumor, "h") !== n || o.rumor.created_at > e.created_at + nu) return "shape";
  const i = Ce(Qn(e), o.seal.pubkey, o.rumor.pubkey, n, e.created_at, r);
  return typeof i == "string" ? i : o;
}
const Uu = /* @__PURE__ */ Object.freeze(/* @__PURE__ */ Object.defineProperty({
  __proto__: null,
  G_ENTRY: ie,
  LABEL: Fn,
  LABEL_MEMBER: Zn,
  LABEL_NS: oe,
  ROLE_GROUP: Ie,
  ROLE_THREAD: Ne,
  ROTATE_AGE: Jn,
  STALE: Yn,
  checkAnnouncement: dn,
  checkProof: Ce,
  checkThreadEnvelope: li,
  currentGroupKey: ci,
  currentThreadKey: fe,
  entriesMatch: gu,
  groupAnnouncement: ai,
  isStale: fi,
  membersOf: hu,
  newGroupSecret: pu,
  openAnnouncement: hn,
  openThreadEnvelope: pn,
  proofTag: Ue,
  proofTemplate: du,
  readProof: ye,
  readThreadMessage: hi,
  rotationDue: ui,
  threadEnvelope: Ot,
  threadMessage: di
}, Symbol.toStringTag, { value: "Module" })), Mt = (t) => !!t && t.startsWith("pod-apply-"), tr = (t) => !!t && t.startsWith("pod-hosts-"), Ar = (t) => Mt(t) || tr(t), yu = /* @__PURE__ */ new Set([1069]), kr = "enc-gk";
class pi extends Error {
  constructor() {
    super("held: the hosts have no key yet");
  }
}
const gn = (t) => /(^|\D)(403|404)(\D|$)|not_member/.test(String(t?.message ?? t));
class wu {
  constructor(e) {
    ct(this, "s", { g: {}, t: {}, held: {}, labels: {} });
    ct(this, "loaded", null);
    ct(this, "busy", /* @__PURE__ */ new Map());
    this.io = e;
  }
  /** everything this engine makes is dated by IO's clock */
  at() {
    return { at: this.io.now() };
  }
  load() {
    return this.loaded ?? (this.loaded = this.io.load(kr).then((e) => {
      e && typeof e == "object" && (this.s = { g: e.g ?? {}, t: e.t ?? {}, held: e.held ?? {}, labels: e.labels ?? {} });
    }));
  }
  save() {
    return this.io.save(kr, this.s);
  }
  /** one at a time per name (two tabs aside: the relay's tie rule settles those) */
  once(e, n) {
    const r = this.busy.get(e);
    if (r) return r;
    const o = n().finally(() => this.busy.delete(e));
    return this.busy.set(e, o), o;
  }
  // ---- trust and labels ---------------------------------------------------------------------------
  /** The members a group's labels are checked against. A participant can't read the hosts group's
   *  39002: the hosts are the admins of its own thread, kept in the thread's 39002 (VIA). */
  trust(e, n) {
    const r = this.io.members(e) ?? (n ? this.io.members(n) : void 0);
    return r ? { belfry: this.io.belfry(), members: r, knownListN: (o, i) => this.io.knownListN(o, i) } : null;
  }
  /** My device's label in GROUP: kept, asked again when 30 days old (a reader refuses one over 37 days before what it proves). */
  async myLabel(e) {
    const n = this.s.labels[e], r = n && ye(n, this.io.belfry()), o = this.io.knownListN(this.io.me(), this.io.now());
    if (n && r && typeof r != "string" && this.io.now() - n.created_at < Jn && (o === void 0 || r.listN >= o)) return n;
    const i = await this.io.label(e), s = ye(i, this.io.belfry());
    if (typeof s == "string" || s.device !== this.io.device.pub || s.group !== e || s.account !== this.io.me()) throw new Error("proof: the belfry’s label is not for this device");
    return this.s.labels[e] = i, await this.save(), i;
  }
  /** a read said proof_behind for my own label: ask again next time */
  dropLabel(e) {
    delete this.s.labels[e], this.save();
  }
  // ---- the group key (§5) ----------------------------------------------------------------------------
  announcements(e, n) {
    const r = this.trust(e, n);
    if (!r) return null;
    const o = /* @__PURE__ */ new Map(), i = [];
    for (const s of this.io.events(e, [Lt])) {
      if (!s.tags.some((a) => a[0] === "role" && a[1] === Ie)) continue;
      const c = dn(s, e, r, this.io.now());
      typeof c != "string" && (i.push(c), o.set(c.id, s));
    }
    return { valid: i, raw: o };
  }
  /** The current group key of HOSTS and, when this device has its entry, its secret (held). */
  current(e, n) {
    var c, a;
    const r = this.announcements(e, n);
    if (!r) return null;
    const o = this.s.g[e] ?? [], i = ci(r.valid, o.map((f) => f.ann));
    if (!i) return null;
    let s = o.find((f) => f.Gp === i.Gp);
    if (!s)
      try {
        const f = hn(this.io.device.secret, r.raw.get(i.id), i);
        f && (s = { Gs: f.Gs, Gp: f.Gp, n: f.n, ann: i.id }, ((c = this.s.g)[e] ?? (c[e] = [])).push(s), this.save());
      } catch {
      }
    for (const f of r.valid) if (f.id !== i.id && !o.some((l) => l.Gp === f.Gp))
      try {
        const l = hn(this.io.device.secret, r.raw.get(f.id), f);
        l && (((a = this.s.g)[e] ?? (a[e] = [])).push({ Gs: l.Gs, Gp: l.Gp, n: l.n, ann: f.id }), this.save());
      } catch {
      }
    return { a: i, key: s };
  }
  groupSecret(e, n) {
    return this.s.g[e]?.find((r) => r.Gp === n);
  }
  /** §5 rotation, by a member's device: when due, after a random wait, only if nobody did it meanwhile.
   *  Returns why it rotated ([] when not). DEVICES: every member's current devices. */
  rotate(e) {
    return this.once("rotate:" + e, async () => {
      var u;
      const n = this.io.members(e);
      if (!n?.has(this.io.me())) return [];
      const r = await this.io.devicesOf([...n]);
      if (!r || !r.includes(this.io.device.pub)) return [];
      const o = this.current(e), i = ui(o?.a ?? null, r, this.io.now());
      if (!i.length) return [];
      if (await this.io.wait(Math.floor(Math.random() * 2e4)), await this.io.refresh(e), (this.current(e)?.a.id ?? null) !== (o?.a.id ?? null)) return [];
      const c = K(St(32)), a = (o?.a.n ?? 0) + 1, f = ai(this.io.device.secret, e, c, a, o?.a.id, r, await this.myLabel(e), this.at()), l = await this.io.publish(f);
      return ((u = this.s.g)[e] ?? (u[e] = [])).push({ Gs: c, Gp: Y(Z(c)), n: a, ann: l.id }), await this.save(), i;
    });
  }
  // ---- the thread key (§6) ----------------------------------------------------------------------------
  threadEnvelopes(e) {
    const n = this.trust(e);
    if (!n) return null;
    const r = /* @__PURE__ */ new Map(), o = [];
    for (const i of this.io.events(e, [Lt])) {
      if (!i.tags.some((c) => c[0] === "role" && c[1] === Ne)) continue;
      const s = li(i, e, n, this.io.now());
      typeof s != "string" && (o.push(s), r.set(s.id, i));
    }
    return { valid: o, raw: r };
  }
  /** Open every envelope of THREAD this device can (its own entry, or a hosts' key it holds). */
  openThread(e) {
    var i;
    const n = this.threadEnvelopes(e);
    if (!n) return [];
    const r = (i = this.s.t)[e] ?? (i[e] = []);
    let o = !1;
    for (const s of n.valid) {
      if (r.some((f) => f.Tp === s.Tp)) continue;
      const c = n.raw.get(s.id);
      let a = null;
      try {
        a = pn(c, s, { device: this.io.device.secret });
      } catch {
      }
      if (!a && s.for) {
        let f = this.groupSecret(s.for.group, s.for.Gp);
        if (!f && tr(s.for.group) && (this.current(s.for.group), f = this.groupSecret(s.for.group, s.for.Gp)), f) try {
          a = pn(c, s, { group: { Gs: f.Gs, Gp: f.Gp, group: s.for.group, n: f.n } });
        } catch {
        }
      }
      a && (r.push({ Ts: a.Ts, Tp: a.Tp, at: s.at }), o = !0);
    }
    return o && this.save(), n.valid;
  }
  /** The thread's current key this device holds, or null. */
  threadKey(e) {
    const n = this.openThread(e), r = fe(n);
    return r && this.s.t[e]?.find((o) => o.Tp === r) || null;
  }
  isHeld(e) {
    return !!this.s.held[e];
  }
  /** §4 step 5, the starter (here: the applicant). With the hosts' current key: one envelope with
   *  g: and the own devices, then the first messages. With none (or a stale one): held: an envelope
   *  for the own devices only, the messages kept on the device until the key exists (retryHeld). */
  startThread(e, n, r, o) {
    return this.once("start:" + e, async () => {
      if (this.threadKey(e)) {
        for (const i of o) await this.send(i);
        return await this.io.answersSent(r), "sent";
      }
      for (let i = 0; ; i++)
        try {
          await this.myLabel(e);
          break;
        } catch (s) {
          if (!gn(s)) throw s;
          if (i >= 2)
            return this.s.held[e] = { hosts: n, link: r, rumors: o, since: this.io.now(), start: !0 }, await this.save(), "held";
          await this.io.wait(2e3 + i * 1e3), await this.io.refresh(e).catch(() => {
          });
        }
      return this.startThreadNow(e, n, r, o);
    });
  }
  async startThreadNow(e, n, r, o) {
    var i;
    {
      const s = await this.io.ownDevices(), c = [.../* @__PURE__ */ new Set([...s ?? [], this.io.device.pub])], a = await this.hostsKeyForStarter(n, e), f = K(St(32)), l = await this.io.publish(Ot(this.io.device.secret, e, f, { group: a ?? void 0, devices: c }, await this.myLabel(e), this.at()));
      if (((i = this.s.t)[e] ?? (i[e] = [])).push({ Ts: f, Tp: Y(Z(f)), at: l.created_at }), !a)
        return this.s.held[e] = { hosts: n, link: r, rumors: o, since: this.io.now() }, await this.save(), "held";
      await this.save();
      for (const u of o) await this.send(u);
      return await this.io.answersSent(r), "sent";
    }
  }
  /** The hosts' key a starter may wrap for: valid, current among what the belfry serves, not stale. */
  async hostsKeyForStarter(e, n) {
    const r = await this.io.groupKey(e);
    if ("no_key" in r) return null;
    const o = this.trust(e, n);
    if (!o) return null;
    const i = dn(r.announcement, e, o, this.io.now());
    return typeof i == "string" || fi(i, this.io.now()) || r.stale ? null : { id: e, Gp: i.Gp, n: i.n };
  }
  /** §6 held → held_wrapped: on open and every 15 minutes while open. */
  retryHeld() {
    return this.once("held", async () => {
      const e = [];
      for (const [n, r] of Object.entries(this.s.held)) {
        if (r.start) {
          try {
            await this.myLabel(n);
          } catch (s) {
            if (gn(s)) continue;
            throw s;
          }
          delete this.s.held[n], await this.save(), await this.startThreadNow(n, r.hosts, r.link, r.rumors) === "sent" && e.push(n);
          continue;
        }
        const o = this.threadKey(n);
        if (!o) continue;
        const i = await this.hostsKeyForStarter(r.hosts, n).catch(() => null);
        if (i) {
          await this.io.publish(Ot(this.io.device.secret, n, o.Ts, { group: i, devices: [] }, await this.myLabel(n), this.at())), delete this.s.held[n], await this.save();
          for (const s of r.rumors) await this.send(s);
          await this.io.answersSent(r.link), e.push(n);
        }
      }
      return e;
    });
  }
  /** §6 "When the group key changes", by any member's device of the hosts group, for every thread
   *  this device holds a key of that names HOSTS: a device added → the same key wrapped for the new
   *  G; a device removed → a new thread key (prev-thread) for the new G and the participant's devices. */
  settleThreads(e, n) {
    return this.once("settle:" + e, async () => {
      const r = this.current(e);
      if (!r?.key) return 0;
      let o = 0;
      for (const i of n) {
        const s = this.openThread(i), c = fe(s), a = c && this.s.t[i]?.find((h) => h.Tp === c);
        if (!a || this.s.held[i] || s.some((h) => h.Tp === a.Tp && h.for?.Gp === r.a.Gp)) continue;
        const f = s.filter((h) => h.Tp === a.Tp && h.for).sort((h, g) => g.at - h.at)[0], l = f?.for && this.announcements(e)?.valid.find((h) => h.Gp === f.for.Gp), u = !!l && l.devices.some((h) => !r.a.devices.includes(h)), y = { group: { id: e, Gp: r.a.Gp, n: r.a.n }, devices: [] };
        if (u) {
          const h = this.io.members(i), g = this.io.members(e), d = h && g ? [...h].filter((S) => !g.has(S)) : null, p = d ? await this.io.devicesOf(d) : null;
          if (!p) continue;
          const w = K(St(32)), v = await this.io.publish(Ot(this.io.device.secret, i, w, { ...y, devices: p }, await this.myLabel(i), this.at(), a.Tp));
          this.s.t[i].push({ Ts: w, Tp: Y(Z(w)), at: v.created_at }), await this.save();
        } else await this.io.publish(Ot(this.io.device.secret, i, a.Ts, y, await this.myLabel(i), this.at()));
        o++;
      }
      return o;
    });
  }
  /** §6 "The participant's devices change", by the participant's own device: an added device gets
   *  the current key; a removed one: a new key for the hosts' current G and the remaining devices. */
  settleOwn(e, n) {
    return this.once("own:" + e, async () => {
      if (this.s.held[e]) return "later";
      const r = this.openThread(e), o = fe(r), i = o && this.s.t[e]?.find((d) => d.Tp === o), s = await this.io.ownDevices();
      if (!i || !s) return "later";
      const c = this.io.me(), a = r.filter((d) => d.Tp === i.Tp && d.account === c), f = new Set(a.flatMap((d) => d.devices));
      for (const d of r) d.Tp === i.Tp && d.devices.forEach((p) => f.add(p));
      const l = s.filter((d) => !f.has(d)), u = [...f].filter((d) => !s.includes(d) && a.some((p) => p.devices.includes(d)));
      if (!l.length && !u.length) return "same";
      if (!u.length)
        return await this.io.publish(Ot(this.io.device.secret, e, i.Ts, { devices: l }, await this.myLabel(e), this.at())), "added";
      const y = await this.hostsKeyForStarter(n, e).catch(() => null);
      if (!y) return "later";
      const h = K(St(32)), g = await this.io.publish(Ot(this.io.device.secret, e, h, { group: y, devices: s }, await this.myLabel(e), this.at(), i.Tp));
      return this.s.t[e].push({ Ts: h, Tp: Y(Z(h)), at: g.created_at }), await this.save(), "changed";
    });
  }
  // ---- messages ----------------------------------------------------------------------------------------
  /** The 8572 for TPL in a keyed group (unsigned: the outbox signs it as the account). Throws HeldError
   *  in a held thread, 'timeout: …' when no key is held yet. */
  async encrypt(e) {
    const n = e.tags.find((s) => s[0] === "h")?.[1];
    if (!Ar(n)) throw new Error("not a keyed group");
    if (Mt(n) && this.s.held[n]) throw new pi();
    let r;
    if (Mt(n)) r = this.threadKey(n)?.Tp;
    else {
      const s = this.current(n);
      r = s?.key ? s.a.Gp : void 0;
    }
    if (!r) throw new Error("timeout: no key for this conversation on this device yet");
    const o = Wn({ ...e, pubkey: this.io.me() }), i = yu.has(e.kind) ? [["silent", "1"]] : [];
    return di(this.io.device.secret, o, r, n, await this.myLabel(n), this.at(), i);
  }
  /** Send TPL into its keyed group now (encrypted, then published). */
  async send(e) {
    return this.io.publish(await this.encrypt(e));
  }
  /** Open a keyed group's 8572: the rumor, why it was refused, or 'wait' (no key or members yet). */
  open(e) {
    if (e.kind !== Le) return "shape";
    const n = e.tags.find((s) => s[0] === "h")?.[1], r = e.tags.find((s) => s[0] === "d")?.[1];
    if (!Ar(n) || !j(r)) return "shape";
    let o;
    if (Mt(n) ? (this.openThread(n), o = this.s.t[n]?.find((s) => s.Tp === r)?.Ts) : (this.current(n), o = this.groupSecret(n, r)?.Gs), !o) return "wait";
    const i = this.trust(n);
    return i ? hi(o, e, n, i) : "wait";
  }
}
const It = 30168, He = 1069, gi = "prompt", bu = /^[a-z0-9]{4,8}$/, mu = 50, vu = 500, Eu = 50, xu = 5e3, yi = (t) => !!t && typeof t == "object" && typeof t.id == "string" && typeof t.pubkey == "string" && typeof t.kind == "number" && typeof t.created_at == "number" && Array.isArray(t.tags), yn = (t, e) => t.tags.find((n) => n[0] === e)?.[1], Sr = (t) => {
  if (typeof t == "string")
    try {
      return JSON.parse(t);
    } catch {
      return;
    }
}, wi = (t, e) => e.created_at - t.created_at || (t.id < e.id ? -1 : t.id > e.id ? 1 : 0), _r = { text: ["shortText", "paragraph"], option: ["radioButton", "checkboxes"] };
function bi(t) {
  if (t[0] !== "field" || t.length < 6) return null;
  const [, e, n, r, o, i] = t;
  if (!(bu.test(e) || e === gi) || !_r[n] || typeof r != "string" || !r.trim() || r.length > vu) return null;
  const s = Sr(i);
  if (!s || typeof s != "object" || Array.isArray(s)) return null;
  const c = s, a = c.renderElement ?? (n === "text" ? "shortText" : "radioButton");
  if (!_r[n].includes(a)) return null;
  let f = [];
  if (n === "option") {
    const u = Sr(o);
    if (!Array.isArray(u) || !u.length || u.length > Eu || (f = u.map((y) => Array.isArray(y) && typeof y[0] == "string" && typeof y[1] == "string" && y[0] && !y[0].includes(";") && y[1].trim() ? { id: y[0], label: y[1] } : null).filter((y) => !!y), f.length !== u.length || new Set(f.map((y) => y.id)).size !== f.length)) return null;
  }
  const l = Array.isArray(c.tickets) ? [...new Set(c.tickets.filter((u) => typeof u == "string" && !!u))] : void 0;
  return { id: e, render: a, label: r.trim(), options: f, required: c.required === !0, ...l && l.length ? { tickets: l } : {} };
}
function Au(t, e, n) {
  const r = new Set(n), i = t.filter((a) => yi(a) && a.kind === It && r.has(a.pubkey) && yn(a, "d") === e).sort(wi)[0];
  if (!i) return null;
  const s = /* @__PURE__ */ new Set(), c = [];
  for (const a of i.tags) {
    if (c.length >= mu) break;
    const f = bi(a);
    f && !s.has(f.id) && (s.add(f.id), c.push(f));
  }
  return { id: i.id, author: i.pubkey, d: e, coord: `${It}:${i.pubkey}:${e}`, at: i.created_at, fields: c };
}
function mi(t) {
  const e = t.render === "shortText" || t.render === "paragraph" ? "text" : "option", n = { renderElement: t.render, required: t.required };
  return t.tickets && t.tickets.length && (n.tickets = t.tickets), ["field", t.id, e, t.label, JSON.stringify(e === "option" ? t.options.map((r) => [r.id, r.label]) : []), JSON.stringify(n)];
}
const ku = (t, e, n, r) => ({ kind: It, created_at: r, tags: [["d", t], ["name", e], ...n.map(mi)], content: "" });
function vi(t, e) {
  if (e === void 0) return null;
  if (t.render === "checkboxes") {
    const o = new Set(Array.isArray(e) ? e : e.split(";")), i = t.options.map((s) => s.id).filter((s) => o.has(s));
    return i.length ? i.join(";") : null;
  }
  const n = (Array.isArray(e) ? e[0] : e) ?? "";
  if (t.render === "radioButton") return t.options.some((o) => o.id === n) ? n : null;
  const r = n.trim();
  return r ? r.slice(0, xu) : null;
}
class wn extends Error {
  constructor(e) {
    super(e === "form_coord" ? "These questions don’t belong to this event. Reload and try again." : "Answer at least one question."), this.code = e, this.name = "FormError";
  }
}
function Ei(t, e, n, r, o, i) {
  const s = n.split(":").slice(2).join(":");
  if (!new RegExp(`^${It}:[0-9a-f]{64}:`).test(e.coord) || !s || e.coord.slice(String(It).length + 66) !== s) throw new wn("form_coord");
  const c = new Set(e.fields.map((f) => f.id));
  if (!Object.keys(o).some((f) => c.has(f))) throw new wn("no_answers");
  const a = [["a", e.coord], ["e", e.id], ["a", n], ["ticket", r]];
  for (const f of e.fields) {
    const l = vi(f, o[f.id]);
    l !== null && a.push(["response", f.id, l, "{}"]);
  }
  return { pubkey: t, kind: He, created_at: i, tags: a, content: "" };
}
const Su = (t, e) => typeof t == "string" && t.startsWith(It + ":") && t.endsWith(":" + e) && t.length === String(It).length + 66 + e.length;
function xi(t, e, n) {
  const r = t.filter((i) => yi(i) && i.kind === He && i.pubkey === e && i.tags.some((s) => s[0] === "a" && Su(s[1], n))).sort(wi)[0];
  if (!r) return null;
  const o = {};
  for (const i of r.tags) i[0] === "response" && typeof i[1] == "string" && typeof i[2] == "string" && !(i[1] in o) && (o[i[1]] = i[2]);
  return { id: r.id, at: r.created_at, formVersion: yn(r, "e"), ticket: yn(r, "ticket"), values: o };
}
function _u(t, e) {
  const n = {};
  if (!e) return n;
  for (const r of t.fields) {
    const o = e.values[r.id];
    o !== void 0 && (n[r.id] = r.render === "checkboxes" ? o.split(";").filter(Boolean) : o);
  }
  return n;
}
function Tu(t, e) {
  return t.fields.filter((n) => n.required && vi(n, e?.values[n.id]) === null).map((n) => n.id);
}
const Cu = /* @__PURE__ */ Object.freeze(/* @__PURE__ */ Object.defineProperty({
  __proto__: null,
  ANSWERS: He,
  FORM: It,
  FormError: wn,
  PROMPT: gi,
  answersRumor: Ei,
  currentAnswers: xi,
  currentForm: Au,
  fieldTag: mi,
  formEvent: ku,
  parseField: bi,
  unanswered: Tu,
  valuesOf: _u
}, Symbol.toStringTag, { value: "Module" })), Hu = 1, Je = (t) => t.tags.find((e) => e[0] === "h")?.[1], Bu = (t) => t.tags.find((e) => e[0] === "d")?.[1], te = /^[0-9a-f]{64}$/, kt = (t, e) => new Error(e ? `${t}: ${e}` : t);
function Mu(t) {
  if (!te.test(t.deviceSecret) || !te.test(t.account) || !te.test(t.belfry) || !te.test(t.relay)) throw kt("options: a key is not 64 hex");
  if (!t.storage || typeof t.storage.get != "function" || typeof t.storage.set != "function") throw kt("options: storage is required");
  const e = Z(t.deviceSecret), n = { secret: e, pub: Y(e) }, r = /* @__PURE__ */ new Map(), o = /* @__PURE__ */ new Map();
  let i = null;
  const s = async (h, g, d) => {
    const p = await t.api(h, g, d);
    if (p.status < 200 || p.status >= 300) throw kt(`${h} ${g.split("?")[0]}`, p.status);
    return p.json;
  }, c = (h) => {
    for (const g of Array.isArray(h) ? h : []) {
      if (!g || typeof g != "object" || typeof g.id != "string") continue;
      const d = g;
      if (d.kind >= 39e3 && d.kind <= 39002) {
        if (d.pubkey !== t.relay || !Ht(d)) continue;
        const p = `${d.kind}:${Bu(d)}`, w = o.get(p);
        (!w || d.created_at > w.created_at) && o.set(p, d);
      } else !r.has(d.id) && Ht(d) && r.set(d.id, d);
    }
  }, a = async (h, g) => {
    const d = await s("GET", `/site/groups/${encodeURIComponent(h)}/events?kinds=${g.join(",")}`);
    c(d.events);
  }, f = {
    device: n,
    me: () => t.account,
    now: () => Math.floor(Date.now() / 1e3),
    belfry: () => t.belfry,
    members: (h) => {
      const g = o.get(`39002:${h}`);
      if (!g) return;
      const d = new Set(g.tags.filter((p) => p[0] === "p" && te.test(p[1] ?? "")).map((p) => p[1]));
      return d.size ? d : void 0;
    },
    // only this account's list is known here (GET /me/devices); other accounts: unknown
    knownListN: (h, g) => h === t.account && i && i.at <= g ? i.n : void 0,
    devicesOf: async () => null,
    // an applicant never rotates a hosts' key
    ownDevices: async () => {
      try {
        const h = await s("GET", "/me/devices"), g = h.list ? su(h.list, t.belfry) : null;
        return !g || g.account !== t.account ? null : (i = { n: g.n, at: h.list.created_at }, au(g));
      } catch {
        return null;
      }
    },
    label: async (h) => {
      const g = await s("GET", `/devices/proof?group=${encodeURIComponent(h)}`);
      if (!g.proof || typeof g.proof != "object") throw kt("proof: no label");
      return g.proof;
    },
    groupKey: async (h) => await s("GET", `/groups/${encodeURIComponent(h)}/key`),
    events: (h, g) => [...r.values()].filter((d) => g.includes(d.kind) && Je(d) === h),
    refresh: async (h) => {
      await a(h, Mt(h) ? [8571, 39002] : [8571]);
    },
    publish: async (h) => {
      const g = Je(h);
      if (!g) throw kt("publish: no group");
      const d = await s("POST", `/site/groups/${encodeURIComponent(g)}/events`, { kind: h.kind, tags: h.tags, content: h.content }), p = d.event;
      if (!p || typeof p != "object" || p.id !== d.id || !Ht(p)) throw kt("publish: the belfry’s answer has no signed event");
      return r.set(p.id, p), p;
    },
    answersSent: async (h) => {
      await s("POST", `/events/${encodeURIComponent(h)}/application/sent`, {});
    },
    load: async (h) => await t.storage.get(h),
    save: async (h, g) => {
      await t.storage.set(h, g);
    },
    wait: (h) => new Promise((g) => setTimeout(g, h))
  }, l = new wu(f), u = l.load(), y = async (h, g) => {
    await a(h, [8571, 39e3, 39001, 39002]), g && await a(g, [39e3, 39001, 39002]).catch(() => {
    });
  };
  return {
    /** The answers as the thread's first message (or a new version of them). 'held': the hosts have no
     *  key yet; the answers wait in storage and retryHeld() sends them once they have one. */
    async sendAnswers(h) {
      if (!Mt(h.thread) || !tr(h.hosts)) throw kt("sendAnswers: not an application thread");
      await u;
      const g = Ei(t.account, h.form, h.eventCoord, h.ticket, h.values, f.now());
      await y(h.thread, h.hosts).catch((p) => {
        if (!gn(p)) throw p;
      });
      const d = { kind: g.kind, created_at: g.created_at, content: "", tags: [["h", h.thread], ...g.tags] };
      try {
        return l.threadKey(h.thread) ? (await l.send(d), await f.answersSent(h.link), "sent") : await l.startThread(h.thread, h.hosts, h.link, [d]);
      } catch (p) {
        if (p instanceof pi) return "held";
        throw p;
      }
    },
    /** Send what is held, for every thread whose hosts now have a key: the threads sent. Call it on
     *  each visit (the chat does on open and every 15 minutes). */
    async retryHeld(h = []) {
      await u;
      for (const g of h) await y(g.thread, g.hosts).catch(() => {
      });
      return l.retryHeld();
    },
    isHeld: (h) => l.isHeld(h),
    /** The thread's messages this device can open, oldest first (the answers parsed on kind 1069). */
    async readThread(h) {
      if (!Mt(h)) throw kt("readThread: not an application thread");
      await u, await y(h), await a(h, [8572]);
      const g = [];
      for (const d of r.values()) {
        if (d.kind !== 8572 || Je(d) !== h) continue;
        const p = l.open(d);
        if (typeof p == "string") continue;
        const w = p.rumor, v = { id: w.id, from: w.pubkey, at: w.created_at, kind: w.kind, content: w.content, tags: w.tags };
        if (w.kind === He) {
          const L = w.tags.find((_) => _[0] === "a" && typeof _[1] == "string" && _[1].startsWith("30168:"))?.[1]?.split(":").slice(2).join(":");
          L && (v.answers = xi([w], w.pubkey, L) ?? void 0);
        }
        g.push(v);
      }
      return g.sort((d, p) => d.at - p.at || (d.id < p.id ? -1 : 1));
    }
  };
}
export {
  wn as FormError,
  pi as HeldError,
  Hu as VERSION,
  Mu as createThreads,
  Cu as forms,
  Uu as groupkeys
};
