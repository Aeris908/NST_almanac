/* Локальные аватары: та же логика, что portal/avatars.py, без внешних запросов. */
window.NSTAvatar = (() => {
  const BACKGROUND = ["#183c5c", "#1e293b", "#234568", "#2d1b4e", "#3f2d1c"];
  const ACCENT = ["#ffcb05", "#38bdf8", "#22c55e", "#f8fafc", "#c084fc"];
  const cache = new Map();

  function hash(name) {
    let value = 0x811c9dc5;
    const bytes = new TextEncoder().encode(String(name));
    for (const byte of bytes) {
      value ^= byte;
      value = Math.imul(value, 0x01000193) >>> 0;
    }
    return value;
  }

  function of(name) {
    const key = String(name == null ? "" : name);
    if (cache.has(key)) return cache.get(key);
    const value = hash(key);
    const background = BACKGROUND[value % BACKGROUND.length];
    const accent = ACCENT[(value >>> 8) % ACCENT.length];
    let cells = "";
    for (let row = 0; row < 5; row++) {
      for (let column = 0; column < 3; column++) {
        if (((value >>> ((row * 3 + column) % 24)) & 3) === 0) continue;
        for (const x of [column, 4 - column]) {
          cells += '<rect x="' + (x * 8) + '" y="' + (row * 8 + 8) + '" width="8" height="8"/>';
        }
      }
    }
    const svg =
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40" shape-rendering="crispEdges">' +
      '<rect width="40" height="40" fill="' + background + '"/>' +
      '<g fill="' + accent + '">' + cells + '</g></svg>';
    const uri = "data:image/svg+xml," + encodeURIComponent(svg);
    cache.set(key, uri);
    return uri;
  }

  return { of };
})();
