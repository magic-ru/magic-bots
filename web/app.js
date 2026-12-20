// Состояние и лог запрашиваются независимо. Рисуем только открытый раздел.
// Список занятий и их настройки приходят от сервера, поэтому здесь их нет:
// добавится новое занятие - панель нарисует его сама.
//
// Правки составов и повадок уходят на сервер через SAVE_AFTER мс.
//
// Всё нарисовано компонентами из ui.js.

"use strict";

const GLYPH = {fight: "swords", arena: "trophy", wander: "route", dungeon: "door"};
const SAVE_AFTER = 400;    // мс тишины, после которых правка уходит на сервер
const POLL_TIMEOUT = 8000;

let kinds = [];        // какие занятия есть
let accounts = 0;      // сколько аккаунтов годится в дело: по ним и предел ползунка
let rejected = [];     // кого сервер не пустил: логин и пароль не подошли
let config = null;     // настройки, которые правим
let drawn = "";        // что уже нарисовано, чтобы не перерисовывать зря
let cursor = 0;        // докуда прочитали лог
let sliders = [];      // ползунки составов: их пределы двигаем на ходу
let bots = [];         // последнее известное состояние ботов
let picked = "";       // чей лог смотрим: логин или пусто - всех
let filter = "all";    // какие боты показаны: all, fight, dungeon, healing, idle, off
let search = "";       // поиск по имени, логину и составу
let lines = [];        // строки лога: держим, чтобы фильтровать по боту
let logFor = null;     // под какой отбор нарисован лог; null - нарисовать заново
let page = "overview"; // какой раздел открыт
let manners = false;   // нарисованы ли повадки: их правим только мы, перерисовка не нужна
let state = null;      // последний ответ сервера целиком
let navs = {};         // кнопки разделов: чтобы не строить их заново каждый опрос
let timer = null;
let listTimer = null;
let launchDirty = false;
let launchRequest = null;
let configRevision = 0;
let editRevision = 0;
let savedRevision = 0;
let configWrites = Promise.resolve();
let statePending = false;
let logPending = false;
let goButton = null;
let stopButton = null;
let exitButton = null;

const $ = (id) => document.getElementById(id);

async function ask(path, body, signal) {
  const options = body === undefined ? {signal} : {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body),
  };
  const answer = await fetch(path, options);
  // ключ протух или его забыли - панели тут делать нечего, отправляемся ко входу
  if (answer.status === 401) {
    location.href = "/login";
    throw new Error("нужен ключ");
  }
  if (!answer.ok) throw new Error(await answer.text());
  return answer.json();
}

function say(message, bad) {
  const box = $("says");
  box.textContent = message || "";
  box.hidden = !message;
  box.style.color = bad ? "var(--warning)" : "var(--muted-foreground)";
}

// ---- сохранение --------------------------------------------------------------

function edited() {
  if (!config) return;
  editRevision += 1;
  drawn = shape();     // правку не перетирать перерисовкой
  clearTimeout(timer);
  timer = setTimeout(save, SAVE_AFTER);
}

function save() {
  return queueConfig(async () => {
    const revision = editRevision;
    if (revision === savedRevision) return;
    try {
      const answer = await ask("/api/config", squadSettings());
      if (answer.ok) {
        savedRevision = revision;
        configRevision += 1;
      }
      if (revision === editRevision) {
        say(answer.ok ? "Сохранено" : UI.cap(answer.why), !answer.ok);
      }
    } catch (exc) {
      if (revision === editRevision) say(String(exc.message || exc), true);
    }
  });
}

function queueConfig(write) {
  const request = configWrites.then(write);
  configWrites = request.catch(() => {});
  return request;
}

function squadSettings() {
  return config ? {squads: config.squads, humanize: config.humanize} : {};
}

function drawLaunchSettings() {
  if (launchDirty || !config) return;
  $("launchAutostart").checked = Boolean(config.autostart);
  const minutes = $("launchMinutes");
  const pause = $("launchPause");
  const duration = config.minutes || 0;
  const startPause = config.start_pause ?? "";
  const delay = startPause === "" ? 1.5 : startPause;
  if (minutes.valueAsNumber !== Number(duration)) minutes.value = duration;
  if (pause.valueAsNumber !== Number(delay)) pause.value = delay;
  $("launchFields").disabled = false;
}

function launchStatus(message, bad = false) {
  const status = $("launchStatus");
  status.textContent = message;
  status.classList.toggle("alarm", bad);
}

async function saveLaunchSettings(event) {
  event.preventDefault();
  if (!launchDirty || launchRequest) return;
  const changes = {
    autostart: $("launchAutostart").checked,
    minutes: $("launchMinutes").valueAsNumber,
    start_pause: $("launchPause").valueAsNumber,
  };
  $("launchFields").disabled = true;
  launchStatus("Сохраняю…");
  launchRequest = queueConfig(() => ask("/api/config", changes));
  try {
    const answer = await launchRequest;
    if (!answer.ok) throw new Error(answer.why);
    Object.assign(config, changes);
    configRevision += 1;
    launchDirty = false;
    $("launchSave").disabled = true;
    launchStatus("Сохранено");
  } catch (exc) {
    launchStatus(UI.cap(String(exc.message || exc)), true);
  } finally {
    launchRequest = null;
    $("launchFields").disabled = false;
  }
}

// ---- аккаунты ----------------------------------------------------------------

async function loadAccounts() {
  try {
    const answer = await ask("/api/accounts");
    $("list").value = answer.text;
  } catch (exc) {
    say(String(exc.message || exc), true);
  }
}

async function saveAccounts() {
  try {
    const answer = await ask("/api/accounts", {text: $("list").value});
    say(UI.cap(answer.why), !answer.ok);
  } catch (exc) {
    say(String(exc.message || exc), true);
  }
}

// ---- составы ----------------------------------------------------------------

function shape() {
  // отпечаток нарисованного: и сами составы, и предел ползунка
  return accounts + "|" + JSON.stringify(config.squads || []);
}

function accountsBadge() {
  const box = $("accounts");
  box.replaceChildren(UI.badge("Аккаунтов: " + accounts, "outline", "users"));
  if (rejected.length) {
    box.append(UI.badge("Не пускают: " + rejected.length, "warning", "plug"));
  }
}

function taken(skip) {
  // сколько аккаунтов разобрано составами; skip - состав, который не считаем
  return (config.squads || []).reduce(
    (sum, squad, index) => sum + (index === skip ? 0 : Number(squad.count) || 0), 0);
}

function relimit() {
  // аккаунт достаётся одному боту: составу можно столько, сколько не разобрали
  // остальные. Пересчитываем на каждый сдвиг, не перерисовывая карточки
  sliders.forEach((slider, index) => slider.limit(accounts - taken(index)));

  const asked = taken(-1);
  const left = accounts - asked;
  const warn = $("warn");
  warn.className = "tiny mt " + (left < 0 ? "alarm" : "muted");
  warn.hidden = false;
  warn.textContent = left < 0
    ? "В составах ботов " + asked + ", а аккаунтов " + accounts
      + " - последним не достанется"
    : "Разобрано " + asked + " из " + accounts + ", свободно " + left;
}

function drawSquads() {
  const box = $("squads");
  box.innerHTML = "";
  const squads = config.squads || [];
  if (!squads.length) {
    box.append(UI.el("div", "empty", "Составов нет - добавьте хотя бы один"));
  }
  sliders = [];
  squads.forEach((squad, index) => box.append(squadCard(squad, index)));
  drawn = shape();
  relimit();
}

function squadCard(squad, index) {
  // шкала общая - все аккаунты; если в настройках просят больше, чем их есть,
  // растягиваем её, иначе перебор не показать
  const scale = Math.max(accounts, ...(config.squads || []).map((one) => Number(one.count) || 0));
  const count = UI.slider(squad.count === undefined ? 0 : squad.count, scale, (value) => {
    squad.count = value;
    edited();
    relimit();
  });
  sliders[index] = count;
  const drop = UI.button({
    glyph: "trash", variant: "danger", size: "sm", title: "убрать состав",
    onClick: () => {
      config.squads.splice(index, 1);
      edited();
      drawSquads();
    },
  });
  const title = UI.text(squad.name || "", (fresh) => {
    // пустое имя не храним: карточка снова станет «Состав N»
    if (fresh.trim()) squad.name = fresh.trim();
    else delete squad.name;
    edited();
  }, "Состав " + (index + 1), "input-name");
  const card = UI.card(title, "users", [UI.field("Ботов", count), drop]);

  const jobs = UI.el("div", "row wrapping");
  jobs.append(UI.el("span", "label", "Занятия"));
  kinds.filter((kind) => kind.optional).forEach((kind) => {
    jobs.append(UI.toggle(UI.cap(kind.name), squad.do && kind.key in squad.do, (on) => {
      squad.do = squad.do || {};
      if (on) squad.do[kind.key] = {};
      else delete squad.do[kind.key];
      edited();
      drawSquads();
    }));
  });
  card.body.append(jobs);

  kinds.forEach((kind) => {
    const on = !kind.optional || (squad.do && kind.key in squad.do);
    if (!on || !Object.keys(kind.defaults).length) return;
    const pane = UI.pane(UI.cap(kind.optional ? kind.name : kind.name + " · всегда"),
                         GLYPH[kind.key]);
    Object.keys(kind.defaults).forEach((name) => pane.append(optionRow(squad, kind, name)));
    card.body.append(pane);
  });
  return card;
}

function optionRow(squad, kind, name) {
  const fallback = kind.defaults[name];
  const saved = squad.do && squad.do[kind.key] ? squad.do[kind.key] : {};
  const value = name in saved ? saved[name] : fallback;
  const label = UI.cap(kind.labels[name] || name);

  const write = (fresh) => {
    squad.do = squad.do || {};
    const options = squad.do[kind.key] || (squad.do[kind.key] = {});
    // равное значению по умолчанию не пишем - настройки остаются короткими
    if (JSON.stringify(fresh) === JSON.stringify(fallback)) delete options[name];
    else options[name] = fresh;
    edited();
  };

  if (typeof fallback === "boolean") {
    const row = UI.el("div", "field");
    row.append(UI.toggle(label, value, write));
    return row;
  }
  if (typeof fallback === "number") {
    return UI.field(label, UI.number(value, (fresh) => write(fresh === "" ? fallback : Number(fresh))));
  }
  if (Array.isArray(fallback)) {
    const onInput = (fresh) => write(fresh.split(",")
      .map((part) => Number(part.trim()))
      .filter((part) => !Number.isNaN(part)));
    return UI.field(label, UI.text((value || []).join(", "), onInput, fallback.join(", ")));
  }
  const onInput = (fresh) => write(fresh.trim() === "" ? null : fresh.trim());
  return UI.field(label, UI.text(value, onInput, "не задано"));
}

// ---- повадки ----------------------------------------------------------------

// Задержки живут парами «от и до» в миллисекундах, поэтому рисуем их двумя полями,
// а не строкой через запятую: так видно, что это промежуток, а не список.
function drawManners() {
  const box = $("manners");
  const kit = state && state.human;
  if (!kit) return;
  box.innerHTML = "";
  manners = true;

  // настройки берём и пишем через config в момент правки: опрос подменяет его
  // целиком, и захваченная ссылка увела бы правку в брошенный объект
  const value = (name) => {
    const human = (config && config.humanize) || {};
    return name in human ? human[name] : kit.defaults[name];
  };
  const write = (name, fresh) => {
    const human = config.humanize || (config.humanize = {});
    human[name] = fresh;
    edited();
  };

  const card = UI.el("div", "card");
  const body = UI.el("div", "card-body");
  card.append(body);
  Object.keys(kit.defaults).forEach((name) => {
    const fallback = kit.defaults[name];
    const label = UI.cap(kit.labels[name] || name);
    if (typeof fallback === "boolean") {
      const row = UI.el("div", "field");
      row.append(UI.toggle(label, value(name), (fresh) => write(name, fresh)));
      body.append(row);
      return;
    }
    body.append(spanRow(label, value(name), fallback, (fresh) => write(name, fresh)));
  });
  box.append(card);
}

function spanRow(label, pair, fallback, write) {
  const now = Array.isArray(pair) ? pair.slice() : [pair, pair];
  const row = UI.el("div", "field");
  row.append(UI.el("span", "label", label));
  const both = UI.el("span", "row");
  const put = (at) => (fresh) => {
    now[at] = fresh === "" ? fallback[at] : Number(fresh);
    write(now.slice());
  };
  both.append(UI.number(now[0], put(0)));
  both.append(UI.el("span", "tiny muted", "-"));
  both.append(UI.number(now[1], put(1)));
  row.append(both);
  return row;
}

// ---- разделы ----------------------------------------------------------------

const PAGES = [
  {key: "overview", name: "Обзор", glyph: "settings"},
  {key: "bots", name: "Боты", glyph: "users"},
  {key: "fights", name: "Бой", glyph: "swords"},
  {key: "squads", name: "Составы", glyph: "route"},
  {key: "settings", name: "Настройки", glyph: "play"},
  {key: "manners", name: "Повадки", glyph: "heart"},
  {key: "accounts", name: "Аккаунты", glyph: "ticket"},
  {key: "log", name: "Лог", glyph: "terminal"},
];

function drawSide() {
  // строим один раз: перерисовка каждую секунду мешала бы попасть по кнопке
  const box = $("side");
  if (box.childElementCount) return touchSide();
  PAGES.forEach((one) => {
    const item = UI.el("button", "nav");
    item.setAttribute("aria-controls", "page-" + one.key);
    item.append(UI.icon(one.glyph));
    item.append(UI.el("span", null, one.name));
    const count = UI.el("span", "nav-count");
    item.append(count);
    item.onclick = () => open(one.key);
    box.append(item);
    navs[one.key] = {item: item, count: count};
  });
  touchSide();
}

function touchSide() {
  PAGES.forEach((one) => {
    const kit = navs[one.key];
    if (!kit) return;
    kit.item.className = "nav" + (page === one.key ? " nav-on" : "");
    if (page === one.key) kit.item.setAttribute("aria-current", "page");
    else kit.item.removeAttribute("aria-current");
    kit.count.textContent = badgeFor(one.key);
  });
}

function badgeFor(key) {
  // цифра рядом с разделом: сколько ботов, сколько схваток
  if (!state) return "";
  if (key === "bots") return String((state.bots || []).length || "");
  if (key === "fights") {
    const going = new Set((state.bots || []).filter((bot) => bot.fight).map((bot) => bot.battle));
    return going.size ? String(going.size) : "";
  }
  return "";
}

function open(key) {
  page = key;
  if (key === "log") logFor = null;   // пока раздел закрыт, строки в него не идут
  PAGES.forEach((one) => { $("page-" + one.key).hidden = one.key !== key; });
  touchSide();
  paint();
  fitPanes();
  refreshLog();
}

function paint() {
  // рисуем только открытый раздел: остальное всё равно не видно
  if (!state) return;
  if (page === "squads" && config && shape() !== drawn) drawSquads();
  if (page === "overview") drawOverview();
  if (page === "bots") { drawFilters(); drawBots(bots); }
  if (page === "fights") drawFights();
  if (page === "settings") drawLaunchSettings();
  if (page === "manners" && config && !manners) drawManners();
  if (page === "accounts") accountsBadge();
  // лог дописывается по строчке в drawLog; целиком он нужен, только когда
  // сменился отбор или раздел открыли заново - иначе каждый опрос утаскивал бы
  // читателя в самый низ
  if (page === "log" && logFor !== picked) redrawLog();
}

// ---- обзор ------------------------------------------------------------------

function drawOverview() {
  drawTally();
  const box = $("digest");
  box.innerHTML = "";
  box.append(sumUp("Боты", (state.bots || []).length,
                   state.running ? "работают" : "стоят"));
  const fighting = (state.bots || []).filter((bot) => bot.fight).length;
  box.append(sumUp("В бою", fighting, fighting ? "дерутся" : "тихо"));
  const deep = (state.bots || []).filter((bot) => bot.dungeon).length;
  box.append(sumUp("В подземелье", deep, deep ? "внутри" : "снаружи"));
  const hurt = (state.bots || []).filter((bot) => bot.resting).length;
  box.append(sumUp("Лечатся", hurt, hurt ? "сидят" : "все целы"));
  box.append(sumUp("Аккаунты", accounts,
                   rejected.length ? "не пускают " + rejected.length : "все годятся"));
  box.append(recent());
}

function sumUp(title, count, note) {
  const card = UI.el("div", "sum");
  card.append(UI.el("div", "sum-count", count));
  card.append(UI.el("div", "sum-name", title));
  card.append(UI.el("div", "sum-note tiny muted", note));
  return card;
}

function recent(many = 8) {
  // последние события: чтобы не ходить в лог за каждой мелочью
  const card = UI.card("Последнее", "terminal");
  card.id = "recent";
  card.classList.add("wide");
  const box = UI.el("div", "log short");
  lines.slice(-many).forEach((line) => box.append(logRow(line)));
  if (!lines.length) box.append(UI.el("div", "muted", "Пока пусто"));
  card.body.append(box);
  return card;
}

// ---- состояние --------------------------------------------------------------

// по каким кучкам раскладываем ботов: имя, подпись и как узнать своего
const KINDS = [
  {key: "all", name: "Все", of: () => true},
  {key: "fight", name: "В бою", of: (bot) => bot.fight},
  {key: "dungeon", name: "В подземелье", of: (bot) => bot.dungeon},
  {key: "healing", name: "Лечатся", of: (bot) => bot.resting},
  {key: "idle", name: "Ждут", of: (bot) => bot.alive && !bot.fight && !bot.resting
                                          && (bot.doing || "").startsWith("жду")},
  {key: "off", name: "Не в игре", of: (bot) => !bot.alive},
];

function drawTally() {
  chips($("tally"), true);
}

function drawFilters() {
  chips($("botFilters"), false);
}

function chips(box, jump) {
  // кучки по состояниям. В обзоре щелчок уводит в «Ботов» с этим отбором,
  // в самом разделе - просто отбирает
  const counts = KINDS.map((kind) => bots.filter(kind.of).length);
  // пока числа те же и отобрано то же, перерисовывать нечего: иначе кнопки
  // пересоздавались бы под курсором на каждом опросе
  const mark = counts.join(",") + "|" + (jump ? "" : filter);
  if (box.dataset.mark === mark) return;
  box.dataset.mark = mark;
  box.innerHTML = "";
  KINDS.forEach((kind, at) => {
    const count = counts[at];
    if (!count && kind.key !== "all") return;      // пустые кучки не показываем
    const on = !jump && filter === kind.key;
    const chip = UI.el("button", "chip" + (on ? " chip-on" : ""));
    chip.append(UI.el("span", "chip-count", count));
    chip.append(UI.el("span", null, kind.name));
    chip.onclick = () => {
      filter = (!jump && filter === kind.key) ? "all" : kind.key;
      if (jump) return open("bots");
      drawFilters();
      drawBots(bots, true);
    };
    box.append(chip);
  });
}

function shown(bot) {
  const kind = KINDS.find((one) => one.key === filter) || KINDS[0];
  if (!kind.of(bot)) return false;
  if (!search) return true;
  const heap = [bot.name, bot.login, bot.squad, bot.where, bot.doing].join(" ").toLowerCase();
  return heap.includes(search);
}

// ---- кто где ----------------------------------------------------------------

const COLUMNS = ["", "Бот", "Состав", "Ур.", "Здоровье", "Где", "Чем занят", "Группа", ""];
const HURT = 35;   // ниже этой доли здоровья строку подсвечиваем

// Блок дотягивается до нижнего края окна: тогда страница целиком не
// прокручивается, а листается только он сам. Складывать высоты шапки, заголовка
// и отборов нельзя - шапка бывает и в две строки, когда панель что-то говорит, -
// поэтому берём место, где блок начинается, и вычитаем поля, лежащие под ним
const LEAST = 160;      // ниже этого блок бесполезен: пусть лучше листается страница

function stretch(node) {
  if (!node || !node.offsetParent) return;      // раздел закрыт, мерить нечего
  let tail = 0;         // поля и рамки под блоком: карточка, раздел, вся страница
  for (let up = node.parentElement; up && up !== document.documentElement;
       up = up.parentElement) {
    const style = getComputedStyle(up);
    tail += parseFloat(style.paddingBottom) + parseFloat(style.borderBottomWidth)
          + parseFloat(style.marginBottom);
  }
  const top = node.getBoundingClientRect().top + window.scrollY;
  node.style.maxHeight = Math.max(LEAST, window.innerHeight - top - tail) + "px";
}

// растягиваем оба длинных блока: какой открыт, тот и посчитается
function fitPanes() {
  stretch($("bots").querySelector(".scroller"));
  stretch($("log"));
}

// всё, что видно в строке бота. Состояние приходит раз в секунду, но меняется
// в нём обычно ничего: совпал отпечаток - строку не трогаем вовсе
function botMark(bot) {
  return JSON.stringify([bot.name, bot.squad, bot.level, bot.hp, bot.max_hp, bot.resting,
                         bot.where, bot.doing, bot.fight, bot.round, bot.group, bot.leads,
                         bot.claim, bot.alive, picked === bot.login]);
}

function drawBots(all, toTop) {
  const box = $("bots");
  const rows = all.length ? all.filter(shown) : [];
  if (!rows.length) {
    box.innerHTML = "";
    box.append(UI.el("div", "empty", all.length ? "Под это условие никто не подходит"
                                                : "Ботов не выпускали"));
    return;
  }

  // каркас строим однажды и дальше живём в нём: пересоздавать таблицу на каждом
  // опросе незачем, а вместе с ней пропадали бы и прокрутка, и наведённая строка
  let body = box.querySelector("tbody");
  if (!body) {
    box.innerHTML = "";
    const head = UI.el("tr");
    COLUMNS.forEach((title) => head.append(UI.el("th", null, title)));
    const thead = UI.el("thead");
    thead.append(head);
    body = UI.el("tbody");
    const table = UI.el("table", "table");
    table.append(thead, body);
    const scroller = UI.el("div", "scroller");
    scroller.append(table);
    const shell = UI.el("div", "card");
    shell.append(scroller);
    box.append(shell);
    stretch(scroller);
  }
  // наверх уводим только там, где список стал другим: сменили отбор или поиск
  if (toTop) box.querySelector(".scroller").scrollTop = 0;

  // строки сводим по логину: кого видим - обновляем на месте, кого не встретили -
  // тот отобран или ушёл из состава, и его строка убирается
  const live = new Map();
  Array.from(body.children).forEach((row) => live.set(row.dataset.login, row));

  let place = body.firstChild;      // перед каким узлом встанет следующая строка
  rows.forEach((bot) => {
    const mark = botMark(bot);
    let row = live.get(bot.login);
    live.delete(bot.login);
    if (!row || row.dataset.mark !== mark) {
      const fresh = botRow(bot);
      fresh.dataset.login = bot.login;
      fresh.dataset.mark = mark;
      if (row) {
        if (place === row) place = row.nextSibling;
        row.replaceWith(fresh);
      }
      row = fresh;
    }
    if (row === place) place = place.nextSibling;
    else body.insertBefore(row, place);
  });
  live.forEach((row) => row.remove());
}

function botRow(bot) {
  const row = UI.el("tr", (picked === bot.login ? "picked " : "")
                         + (bot.alive === false ? "gone" : ""));
  // щелчок по строке оставляет в логе только этого бота
  row.onclick = (event) => {
    if (event.target.closest("button")) return;
    picked = picked === bot.login ? "" : bot.login;
    drawBots(bots);
    open("log");
  };
  const light = UI.el("td");
  light.append(UI.dot(bot.fight ? "fight" : (bot.where ? "on" : null)));
  row.append(light);
  row.append(UI.el("td", "who", bot.name || bot.login));
  row.append(UI.el("td", "muted tiny", bot.squad || "—"));
  row.append(UI.el("td", "muted", bot.level || "—"));
  row.append(health(bot));
  row.append(UI.el("td", null, bot.where || "—"));
  row.append(busy(bot));
  const band = UI.el("td");
  if (bot.group > 1) {
    band.append(UI.badge(bot.leads ? "Веду " + bot.group : "В группе " + bot.group,
                         bot.leads ? "primary" : "outline", "users"));
  }
  row.append(band);
  row.append(actions(bot));
  return row;
}

function actions(bot) {
  // убрать одного из игры или вернуть обратно, не трогая остальных
  const cell = UI.el("td", "deeds");
  if (bot.claim) cell.append(UI.badge(bot.claim, "primary", "ticket"));
  const away = bot.alive === false;
  cell.append(UI.button({
    glyph: away ? "play" : "square", size: "sm",
    variant: away ? "primary" : "outline",
    title: away ? "вернуть в игру" : "убрать из игры",
    onClick: () => press("/api/bot", "", {login: bot.login, action: away ? "start" : "stop"}),
  }));
  return cell;
}

function busy(bot) {
  // чем занят; подробности схватки - в разделе «Бой», тут только пометка о круге
  const cell = UI.el("td", "muted");
  cell.append(UI.el("div", null, bot.doing || "—"));
  if (bot.fight) {
    cell.append(UI.el("div", "tiny round", "круг " + (bot.round || 1)));
  }
  return cell;
}

function drawFights() {
  // одна карточка на схватку: свои с очками, противники со здоровьем, чей ход
  const box = $("fights");
  box.innerHTML = "";
  const going = bots.filter((bot) => bot.fight);
  if (!going.length) {
    box.append(UI.el("div", "empty", "Никто не дерётся"));
    return;
  }
  const heaps = new Map();
  going.forEach((bot) => {
    const key = bot.battle || bot.where || "бой";
    if (!heaps.has(key)) heaps.set(key, []);
    heaps.get(key).push(bot);
  });
  heaps.forEach((crew) => box.append(fightCard(crew)));
}

function fightCard(crew) {
  const first = crew[0];
  const round = Math.max(...crew.map((bot) => bot.round || 1));
  const turn = (crew.find((bot) => bot.turn === "я") || {}).name
             || (crew.find((bot) => bot.turn) || {}).turn || "";
  const card = UI.card(first.where || "Схватка", "swords",
                       [UI.badge("круг " + round, "outline")]);
  if (turn) {
    card.body.append(UI.el("p", "tiny mine", "ход: " + turn));
  }

  const ours = UI.el("div", "fighters");
  crew.forEach((bot) => ours.append(fighter(bot)));
  card.body.append(UI.el("p", "label", "Свои"));
  card.body.append(ours);

  const foes = first.foes || [];
  card.body.append(UI.el("p", "label mt", "Противники"));
  if (!foes.length) {
    card.body.append(UI.el("p", "tiny muted", "Все повержены"));
  } else {
    const list = UI.el("div", "fighters");
    foes.forEach((foe) => list.append(fighter({
      name: foe.name, hp: foe.hp, max_hp: foe.max_hp, foe: true,
    })));
    card.body.append(list);
  }
  return card;
}

function fighter(one) {
  // строчка бойца: имя, полоска здоровья и очки, если это наш
  const box = UI.el("div", "fighter" + (one.foe ? " foe" : ""));
  const head = UI.el("div", "row tiny");
  head.append(UI.el("span", "who", one.name));
  if (one.turn === "я" || (one.turn && !one.foe)) {
    head.append(UI.el("span", one.turn === "я" ? "mine" : "muted",
                      one.turn === "я" ? "ходит" : ""));
  }
  head.append(UI.el("span", "grow"));
  if (one.hp !== null && one.hp !== undefined) {
    head.append(one.hp <= 0
      ? UI.el("span", "alarm", "павший")
      : UI.el("span", "muted", one.hp + (one.max_hp ? " / " + one.max_hp : "")));
  }
  box.append(head);
  box.append(bar(one.hp, one.max_hp, one.foe));
  if (!one.foe && (one.ap !== null && one.ap !== undefined)) {
    const points = UI.el("div", "row tiny mt-thin");
    points.append(UI.el("span", "muted", "ОД " + one.ap + (one.max_ap ? "/" + one.max_ap : "")));
    if (one.mp !== null && one.mp !== undefined) {
      points.append(UI.el("span", "muted", "ОП " + one.mp));
    }
    box.append(points);
  }
  return box;
}

function bar(hp, most, foe) {
  const track = UI.el("div", "bar");
  const share = most ? Math.max(0, Math.min(100, hp / most * 100)) : 100;
  const fill = UI.el("div", "bar-fill" + (foe ? " bar-foe" : share < HURT ? " bar-hurt" : ""));
  fill.style.width = share.toFixed(1) + "%";
  track.append(fill);
  return track;
}

function health(bot) {
  // раненые заметны сразу, а сидящий отмечен сердцем: он лечится, а не завис
  const cell = UI.el("td", "tiny");
  if (bot.hp === null || bot.hp === undefined) {
    cell.append(UI.el("span", "muted", "—"));
    return cell;
  }
  if (bot.hp <= 0) {
    // в бою павшего сервер держит с отрицательным здоровьем - не пугаем цифрой
    cell.append(UI.el("span", "alarm", "павший"));
    return cell;
  }
  const share = bot.max_hp ? bot.hp / bot.max_hp * 100 : 100;
  const text = UI.el("span", share < HURT ? "alarm" : "muted",
                     bot.hp + (bot.max_hp ? " / " + bot.max_hp : ""));
  if (bot.resting) {
    const mark = UI.icon("heart");
    mark.setAttribute("class", "resting");
    cell.append(mark);
  }
  cell.append(text);
  return cell;
}

function drawLog(fresh) {
  const rows = fresh.filter(chosen);
  if (!rows.length) return;
  const box = $("log");
  const bottom = box.scrollTop + box.clientHeight >= box.scrollHeight - 30;
  $("logEmpty")?.remove();
  rows.forEach((line) => box.append(logRow(line)));
  while (box.childElementCount > 600) box.firstChild.remove();
  if (bottom) box.scrollTop = box.scrollHeight;
}

function chosen(line) {
  return !picked || line.login === picked;
}

function logRow(line) {
  const row = UI.el("div");
  row.append(UI.el("span", "at", line.at + "  "));
  row.append(UI.el("span", "who", (line.name || line.login || "флот") + ": "));
  row.append(document.createTextNode(UI.cap(line.text)));
  return row;
}

function redrawLog() {
  // выбрали другого бота - лог перерисовываем целиком из того, что помним
  logFor = picked;
  const box = $("log");
  box.innerHTML = "";
  const rows = lines.filter(chosen);
  if (!rows.length) {
    const empty = UI.el("div", "muted", picked ? "От него ещё ничего не было" : "Пока пусто");
    empty.id = "logEmpty";
    box.append(empty);
  } else {
    rows.forEach((line) => box.append(logRow(line)));
  }
  box.scrollTop = box.scrollHeight;
  stretch(box);

  const who = $("logWho");
  who.innerHTML = "";
  if (!picked) return;
  const bot = bots.find((one) => one.login === picked);
  who.append(UI.el("span", null, "только «" + ((bot && bot.name) || picked) + "»"));
  who.append(UI.button({
    label: "все", glyph: "users", variant: "ghost", size: "sm",
    onClick: () => { picked = ""; drawBots(bots); redrawLog(); },
  }));
}

function drawStatus(state) {
  const box = $("status");
  box.innerHTML = "";
  if (!state) {
    box.append(UI.badge("Нет связи с панелью", "warning", "plug"));
    return;
  }
  const alive = (state.bots || []).filter((bot) => bot.alive !== false).length;
  const badge = UI.badge(state.running ? "Онлайн: " + alive : "Не в игре",
                         state.running ? "success" : "muted");
  badge.prepend(UI.dot(state.running ? "on" : null));
  box.append(badge);
  // пуск и стоп друг друга сменяют: одна кнопка на своём месте
  goButton.hidden = state.running;
  stopButton.hidden = !state.running;
  // выходить некуда, если панель и так открыта всем
  exitButton.hidden = !state.guarded;
}

// ---- опрос ------------------------------------------------------------------

function refresh() {
  if (document.hidden) return;
  refreshState();
  refreshLog();
}

async function refreshState() {
  if (statePending) return;
  statePending = true;
  const revision = configRevision;
  try {
    state = await ask("/api/state", undefined, AbortSignal.timeout(POLL_TIMEOUT));
    kinds = state.kinds;
    rejected = state.rejected || [];
    accounts = Math.max(0, state.accounts - rejected.length);
    if (revision === configRevision) {
      const fresh = state.config;
      if (editRevision !== savedRevision) {
        config = {...fresh, ...squadSettings()};
      } else {
        // Карточки составов редактируют свои объекты. Сохраняем ссылки, пока составы те же.
        const squads = config && JSON.stringify(config.squads) === JSON.stringify(fresh.squads)
          ? config.squads : fresh.squads;
        config = {...fresh, squads};
      }
    }
    drawStatus(state);
    bots = state.bots || [];
    drawSide();
    paint();
  } catch (exc) {
    drawStatus(null);
  } finally {
    statePending = false;
  }
}

async function refreshLog() {
  if (document.hidden || logPending || (page !== "overview" && page !== "log")) return;
  logPending = true;
  try {
    const log = await ask("/api/log?since=" + cursor, undefined, AbortSignal.timeout(POLL_TIMEOUT));
    cursor = log.next;
    const fresh = log.lines || [];
    lines.push(...fresh);
    if (lines.length > 800) lines.splice(0, lines.length - 800);
    $("logStatus").hidden = true;
    if (page === "log") drawLog(fresh);
    if (page === "overview" && fresh.length) $("recent")?.replaceWith(recent());
  } catch (exc) {
    $("logStatus").hidden = false;
  } finally {
    logPending = false;
  }
}

function startFleet() {
  const launch = launchRequest;
  return queueConfig(async () => {
    if (launch) {
      const saved = await launch;
      if (!saved.ok) throw new Error(saved.why);
    }
    const revision = editRevision;
    const changes = revision === savedRevision ? {} : squadSettings();
    const answer = await ask("/api/start", changes);
    if (answer.ok) {
      savedRevision = revision;
      configRevision += 1;
    }
    return answer;
  });
}

async function press(path, done, body) {
  try {
    const answer = await (path === "/api/start" ? startFleet() : ask(path, body || {}));
    say(UI.cap(answer.why || done), !answer.ok);
  } catch (exc) {
    say(String(exc.message || exc), true);
  }
  refresh();
}

async function leave() {
  try {
    await ask("/api/logout", {});
  } catch (exc) {
    // не ответил - всё равно уходим: без куки внутрь не пустят
  }
  location.href = "/login";
}

function mount() {
  $("brand").append(UI.icon("swords"));
  drawSide();
  goButton = UI.button({label: "Пуск", glyph: "play", variant: "primary",
                        onClick: () => press("/api/start", "выпускаю ботов")});
  stopButton = UI.button({label: "Стоп", glyph: "square",
                          onClick: () => press("/api/stop", "останавливаю")});
  stopButton.hidden = true;
  exitButton = UI.button({label: "Выйти", glyph: "exit", variant: "ghost", size: "sm",
                          onClick: leave});
  exitButton.hidden = true;
  $("actions").append(goButton, stopButton, exitButton);
  window.addEventListener("resize", fitPanes);
  document.addEventListener("visibilitychange", refresh);
  $("launchSettings").oninput = () => {
    launchDirty = true;
    $("launchSave").disabled = false;
    launchStatus("Не сохранено");
  };
  $("launchSettings").onsubmit = saveLaunchSettings;
  $("search").oninput = (event) => {
    search = event.target.value.trim().toLowerCase();
    drawBots(bots, true);
  };
  $("list").oninput = () => {
    clearTimeout(listTimer);
    listTimer = setTimeout(saveAccounts, 800);
  };
  $("squadActions").append(UI.button({
    label: "Состав", glyph: "plus", variant: "ghost", size: "sm",
    onClick: () => {
      config.squads = config.squads || [];
      config.squads.push({count: Math.min(1, accounts - taken(-1)), do: {wander: {}}});
      edited();
      drawSquads();
    },
  }));
}

mount();
loadAccounts();
refresh();
setInterval(refresh, 1000);
