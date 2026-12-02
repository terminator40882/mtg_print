// Farbanpassung pro Drucker – exakt dieselbe Formel wie mtgprint/color.py (apply_array),
// damit die Live-Vorschau dem Druck entspricht.
//
// RGB -> einfaches CMYK (K = 1 - max(R,G,B), C/M/Y = Anteil am Rest), je Bestandteil
// erst Stärke v(1+s)/(1+sv), dann Kontrast v + c(3v²-2v³ - v), zurück nach RGB.
// Danach Tiefen x(1 - t(1-x)²) je RGB-Kanal und Sättigung (Abstand zur Luma × (1+s)).
(function (root) {
  'use strict';

  function strength(v, pct) {
    if (!pct) return v;
    const s = pct / 100;
    return (v * (1 + s)) / (1 + s * v);
  }

  function contrast(v, pct) {
    if (!pct) return v;
    const c = pct / 100;
    return v + c * (v * v * (3 - 2 * v) - v);
  }

  function shadows(x, pct) {
    if (!pct) return x;
    const t = pct / 100;
    const d = 1 - x;
    return x * (1 - t * d * d);
  }

  // Einen Pixel (0..1) umrechnen -> [r, g, b] (0..1)
  function pixel(r, g, b, a) {
    const mx = Math.max(r, g, b);
    let k = 1 - mx;
    let c = 0; let m = 0; let y = 0;
    if (mx > 0) { c = (mx - r) / mx; m = (mx - g) / mx; y = (mx - b) / mx; }
    c = contrast(strength(c, a.cyan), a.contrast_color);
    m = contrast(strength(m, a.magenta), a.contrast_color);
    y = contrast(strength(y, a.yellow), a.contrast_color);
    k = contrast(strength(k, a.black), a.contrast_black);
    const w = 1 - k;
    let r2 = (1 - c) * w; let g2 = (1 - m) * w; let b2 = (1 - y) * w;
    if (a.shadows) { r2 = shadows(r2, a.shadows); g2 = shadows(g2, a.shadows); b2 = shadows(b2, a.shadows); }
    if (a.saturation) {
      const l = r2 * 0.299 + g2 * 0.587 + b2 * 0.114;
      const f = 1 + a.saturation / 100;
      r2 = l + f * (r2 - l); g2 = l + f * (g2 - l); b2 = l + f * (b2 - l);
    }
    return [r2, g2, b2];
  }

  // Pixelpuffer (RGBA, Uint8) aus src in dst umrechnen. gray: wie ein Schwarzweiß-Drucker
  // (Luma Rec. 601, wie PIL convert('L')).
  function applyImageData(src, dst, adj, gray) {
    const a = {
      cyan: +adj.cyan || 0, magenta: +adj.magenta || 0, yellow: +adj.yellow || 0, black: +adj.black || 0,
      contrast_color: +adj.contrast_color || 0, contrast_black: +adj.contrast_black || 0,
      shadows: +adj.shadows || 0, saturation: +adj.saturation || 0,
    };
    const neutral = !Object.values(a).some(Boolean);
    // Cache je Eingangsfarbe: Kartenbilder haben viele gleiche Pixel
    const cache = new Map();
    for (let i = 0; i < src.length; i += 4) {
      const r0 = src[i]; const g0 = src[i + 1]; const b0 = src[i + 2];
      let r = r0; let g = g0; let b = b0;
      if (!neutral) {
        const key = (r0 << 16) | (g0 << 8) | b0;
        let v = cache.get(key);
        if (v === undefined) {
          const p = pixel(r0 / 255, g0 / 255, b0 / 255, a);
          // Uint8ClampedArray rundet wie numpy.rint (halbe Werte zur geraden Zahl)
          v = (clamp8(p[0]) << 16) | (clamp8(p[1]) << 8) | clamp8(p[2]);
          if (cache.size < 500000) cache.set(key, v);
        }
        r = v >> 16; g = (v >> 8) & 255; b = v & 255;
      }
      if (gray) { r = g = b = (r * 299 + g * 587 + b * 114) / 1000 | 0; }
      dst[i] = r; dst[i + 1] = g; dst[i + 2] = b; dst[i + 3] = 255;
    }
  }

  function clamp8(v) {
    const x = Math.min(1, Math.max(0, v)) * 255;
    // round half to even (wie numpy.rint)
    const f = Math.floor(x);
    const d = x - f;
    if (d > 0.5) return f + 1;
    if (d < 0.5) return f;
    return f % 2 === 0 ? f : f + 1;
  }

  const api = { strength, contrast, shadows, pixel, applyImageData, clamp8 };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.ColorAdjust = api;
}(typeof window !== 'undefined' ? window : this));
