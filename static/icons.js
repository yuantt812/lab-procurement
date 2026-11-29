// Small interface glyphs share a view box and stroke weight.
const paths = {
  search: '<circle cx="10" cy="10" r="6"/><path d="m15 15 5 5"/>',
  filter: '<path d="M3 5h18m-15 7h12m-9 7h6"/>',
  campus: '<path d="m2 9 10-6 10 6-10 5zM6 12v5l6 3 6-3v-5m4-3v7"/>',
  overview:
    '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  ledger:
    '<path d="M5 4h14v16H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Z"/><path d="M7 4v16m3-11h6m-6 4h6"/>',
  verify:
    '<path d="m12 3 7 3v5c0 4.3-3.3 7.8-7 10-3.7-2.2-7-5.7-7-10V6z"/><path d="m8.5 11.5 2.3 2.3 4.8-5"/>',
  wallet:
    '<path d="M3 7a2 2 0 0 1 2-2h13v3M4 8h16v12H5a2 2 0 0 1-2-2V7"/><path d="M20 12h-5v4h5"/>',
  monitor:
    '<rect x="3" y="4" width="18" height="13" rx="2"/><path d="M12 17v3m-4 0h8"/>',
  truck:
    '<path d="M3 6h11v11H3zm11 4h4l3 4v3h-7"/><circle cx="7" cy="18" r="2"/><circle cx="17" cy="18" r="2"/>',
  calendar:
    '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v5m10-5v5M3 10h18m-13 4h3m2 0h3"/>',
  folder: '<path d="M3 7V5h6l2 2h10v12H3z"/>',
  down: '<path d="m7 10 5 5 5-5"/>',
  right: '<path d="m9 6 6 6-6 6"/>',
  layers: '<path d="m3 8 9-5 9 5-9 5zM3 12l9 5 9-5M3 16l9 5 9-5"/>',
  edit: '<path d="m4 16-1 5 5-1L19 9l-4-4zM13.5 6.5l4 4M16 4l2-2 4 4-2 2"/>',
  check: '<path d="m4 12 5 5L20 6"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  play: '<path d="m8 5 10 7-10 7z"/>',
  file: '<path d="M5 3h9l5 5v13H5zm9 0v5h5M8 12h8m-8 4h6"/>',
  compare: '<path d="M4 6h15l-3-3m4 15H5l3 3m11-15-3 3M5 18l3-3"/>',
  route:
    '<circle cx="5" cy="5" r="2"/><circle cx="19" cy="19" r="2"/><path d="M7 5h7a4 4 0 0 1 0 8h-4a3 3 0 0 0 0 6h7"/>',
  db: '<ellipse cx="12" cy="5.5" rx="8" ry="3"/><path d="M4 5.5v12c0 1.7 3.6 3 8 3s8-1.3 8-3v-12M4 11.5c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
  lock: '<rect x="5" y="10" width="14" height="10" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3m-4 4v2"/>',
  package:
    '<path d="m3 7 9-4 9 4v10l-9 4-9-4zm0 0 9 4 9-4m-9 4v10m-4-16 9 4"/>',
  download: '<path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"/>',
};
export function renderIcon(name) {
  const span = document.createElement("span");
  span.className = "ico";
  span.setAttribute("aria-hidden", "true");
  span.innerHTML =
    '<svg viewBox="0 0 24 24" focusable="false">' +
    (paths[name] || "") +
    "</svg>";
  return span;
}
export function hydrateIcons() {
  document.querySelectorAll("[data-icon]").forEach((el) => {
    el.setAttribute("aria-hidden", "true");
    el.replaceChildren(renderIcon(el.dataset.icon).firstElementChild);
  });
}
