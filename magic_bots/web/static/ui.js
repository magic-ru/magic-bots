// uikit: иконки Lucide и сборка компонентов. Всё живёт в глобальном UI, модулей
// нет намеренно - страница отдаётся простым http.server, и никакой сборки.
//
// Иконки взяты из набора Lucide (лицензия MIT): те же 24x24, обводка 2, скруглённые
// концы. Вшиты путями, чтобы не тянуть ничего из сети.

"use strict";

const UI = (() => {
  const ICONS = {
    swords: '<polyline points="14.5 17.5 3 6 3 3 6 3 17.5 14.5"/><line x1="13" x2="19" y1="19" y2="13"/>' +
            '<line x1="16" x2="20" y1="16" y2="20"/><polyline points="14.5 6.5 18 3 21 3 21 6 17.5 9.5"/>' +
            '<line x1="5" x2="9" y1="14" y2="18"/><line x1="7" x2="4" y1="17" y2="20"/><line x1="3" x2="5" y1="19" y2="21"/>',
    play: '<polygon points="6 3 20 12 6 21 6 3"/>',
    square: '<rect width="18" height="18" x="3" y="3" rx="2"/>',
    save: '<path d="M15.2 3a2 2 0 0 1 1.4.6l3.8 3.8a2 2 0 0 1 .6 1.4V19a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z"/>' +
          '<path d="M17 21v-7a1 1 0 0 0-1-1H8a1 1 0 0 0-1 1v7"/><path d="M7 3v4a1 1 0 0 0 1 1h7"/>',
    plus: '<path d="M5 12h14"/><path d="M12 5v14"/>',
    trash: '<path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/>' +
           '<path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/><line x1="10" x2="10" y1="11" y2="17"/>' +
           '<line x1="14" x2="14" y1="11" y2="17"/>',
    users: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/>' +
           '<path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
    trophy: '<path d="M6 9H4.5a2.5 2.5 0 0 1 0-5H6"/><path d="M18 9h1.5a2.5 2.5 0 0 0 0-5H18"/>' +
            '<path d="M4 22h16"/><path d="M10 14.66V17c0 .55-.47.98-.97 1.21C7.85 18.75 7 20.24 7 22"/>' +
            '<path d="M14 14.66V17c0 .55.47.98.97 1.21C16.15 18.75 17 20.24 17 22"/><path d="M18 2H6v7a6 6 0 0 0 12 0V2Z"/>',
    route: '<circle cx="6" cy="19" r="3"/><path d="M9 19h8.5a3.5 3.5 0 0 0 0-7h-11a3.5 3.5 0 0 1 0-7H15"/>' +
           '<circle cx="18" cy="5" r="3"/>',
    door: '<path d="M13 4h3a2 2 0 0 1 2 2v14"/><path d="M2 20h3"/><path d="M13 20h9"/>' +
          '<path d="M10 12v.01"/><path d="M13 4.6v16.1a1 1 0 0 1-1.2 1L5 20V5.6a2 2 0 0 1 1.5-2l4-1A2 2 0 0 1 13 4.6Z"/>',
    pin: '<path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="3"/>',
    heart: '<path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.29 1.51 4.04 3 5.5l7 7Z"/>',
    ticket: '<path d="M2 9a3 3 0 0 1 0 6v2a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-2a3 3 0 0 1 0-6V7a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2Z"/>' +
            '<path d="M13 5v14"/>',
    terminal: '<polyline points="4 17 10 11 4 5"/><line x1="12" x2="20" y1="19" y2="19"/>',
    settings: '<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/>' +
              '<circle cx="12" cy="12" r="3"/>',
    plug: '<path d="M12 22v-5"/><path d="M9 8V2"/><path d="M15 8V2"/>' +
          '<path d="M18 8v3a6 6 0 0 1-6 6 6 6 0 0 1-6-6V8Z"/>',
    chevron: '<path d="m6 9 6 6 6-6"/>',
    exit: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/>' +
          '<line x1="21" x2="9" y1="12" y2="12"/>',
  };

  const SVG = "http://www.w3.org/2000/svg";

  function icon(name) {
    const svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "2");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");
    svg.innerHTML = ICONS[name] || "";
    return svg;
  }

  function cap(text) {
    // подписи в панели с заглавной: имена занятий и настроек приходят строчными,
    // потому что в логе они стоят посреди предложения
    text = String(text === null || text === undefined ? "" : text);
    return text.charAt(0).toUpperCase() + text.slice(1);
  }

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function button({label, glyph, variant = "outline", size = "", onClick, title}) {
    const node = el("button", ["btn", "btn-" + variant, size && "btn-" + size]
      .filter(Boolean).join(" "));
    if (glyph) node.append(icon(glyph));
    if (label) node.append(el("span", null, label));
    if (title) node.title = title;
    if (onClick) node.onclick = onClick;
    return node;
  }

  function badge(text, variant = "muted", glyph) {
    const node = el("span", "badge badge-" + variant);
    if (glyph) node.append(icon(glyph));
    node.append(el("span", null, text));
    return node;
  }

  function dot(kind) {
    return el("span", "dot" + (kind ? " dot-" + kind : ""));
  }

  function card(title, glyph, actions) {
    const node = el("div", "card");
    const head = el("div", "card-head");
    if (glyph) {
      const mark = el("span", "muted row");
      mark.append(icon(glyph));
      head.append(mark);
    }
    // заголовком может быть и готовый узел - например поле с именем
    head.append(typeof title === "string" ? el("span", "card-title", title) : title);
    head.append(el("span", "grow"));
    (actions || []).forEach((action) => head.append(action));
    const body = el("div", "card-body");
    node.append(head, body);
    node.body = body;
    return node;
  }

  function pane(title, glyph) {
    // раскрывашка: настройки нужны редко, а места занимают много
    const node = document.createElement("details");
    node.className = "pane";
    const head = el("summary", "pane-title");
    if (glyph) head.append(icon(glyph));
    head.append(el("span", null, title));
    const chevron = icon("chevron");
    chevron.setAttribute("class", "chev");
    head.append(chevron);
    node.append(head);
    return node;
  }

  function toggle(text, checked, onChange) {
    const label = el("label", "switch");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.checked = !!checked;
    input.onchange = () => onChange(input.checked);
    const track = el("span", "track");
    track.append(el("span", "knob"));
    label.append(input, track, el("span", "text", text));
    return label;
  }

  function field(label, input) {
    const row = el("div", "field");
    row.append(el("span", "label", label), input);
    return row;
  }

  function number(value, onInput, width = "input-num") {
    const input = el("input", "input " + width);
    input.type = "number";
    input.value = value;
    input.oninput = () => onInput(input.value);
    return input;
  }

  function text(value, onInput, placeholder, cls = "input-text") {
    const input = el("input", "input " + cls);
    input.type = "text";
    input.value = value === null || value === undefined ? "" : value;
    if (placeholder) input.placeholder = placeholder;
    input.oninput = () => onInput(input.value);
    return input;
  }

  function slider(value, max, onInput) {
    // шкала у всех ползунков одна, а предел свой: за него не пускаем, и хвост
    // за пределом на дорожке гасим - видно, сколько ещё можно взять
    const input = el("input", "slider");
    input.type = "range";
    input.min = "0";
    input.max = String(Math.max(1, max));
    input.step = "1";
    input.value = String(value);
    let cap = Number(input.max);
    const readout = el("span", "readout", value);
    const paint = () => {
      const scale = Number(input.max);
      input.style.setProperty("--fill", (Number(input.value) / scale * 100).toFixed(1) + "%");
      input.style.setProperty("--cap", (cap / scale * 100).toFixed(1) + "%");
      readout.textContent = input.value;
    };
    input.oninput = () => {
      if (Number(input.value) > cap) input.value = String(cap);
      paint();
      onInput(Number(input.value));
    };
    paint();
    const row = el("span", "row");
    row.append(input, readout);
    // предел меняется на ходу: соседний состав разобрал аккаунты или вернул их
    row.limit = (fresh) => {
      cap = Math.max(0, Math.min(Number(fresh) || 0, Number(input.max)));
      paint();
    };
    return row;
  }

  return {icon, el, cap, button, badge, dot, card, pane, toggle, field, number, text, slider};
})();
