const state = {
  text: "",
  page: 0,
  selected: 0,
  last: null,
  status: null,
  timer: 0,
  request: 0,
};

const rowsEl = document.getElementById("rows");
const detailEl = document.getElementById("detail");
const cmdEl = document.getElementById("cmd");
const interpEl = document.getElementById("interp");
const flowEl = document.getElementById("flowbar");
const keysEl = document.getElementById("keys");

const KEYS = [
  ["F1", "Help", "help"],
  ["F3", "Low stock", "running low"],
  ["F4", "Cycle count", "start cycle count"],
  ["F5", "Price check", "start price check"],
  ["F6", "Receiving", "start receiving note"],
  ["F8", "Count log", "show journal"],
];

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function money(value) {
  if (value === null || value === undefined || value === "") return "";
  return Number(value).toFixed(2);
}

function qtyText(value) {
  if (value === null || value === undefined || value === "") return "";
  const number = Number(value);
  if (Math.abs(number - Math.round(number)) < 1e-6) return String(Math.round(number));
  return number.toFixed(2);
}

function qtyClass(value, limit) {
  if (value === null || value === undefined) return "qty num";
  if (Number(value) <= 0) return "qty num out";
  if (Number(value) <= limit) return "qty num low";
  return "qty num ok";
}

function forecastOut(hit) {
  if (hit.forecast_out_days === null || hit.forecast_out_days === undefined) return "";
  const days = Number(hit.forecast_out_days);
  if (days <= 0) return "OUT now";
  return `out in ${Math.round(days)}d`;
}

function forecastSales(hit) {
  if (hit.forecast_sales_7 === null || hit.forecast_sales_7 === undefined) return "";
  return Number(hit.forecast_sales_7).toFixed(1);
}

function buildKeys() {
  keysEl.replaceChildren();
  for (const [key, label, command] of KEYS) {
    const button = el("button", "", `${key} ${label}`);
    button.type = "button";
    button.addEventListener("click", () => send(command, 0, true));
    keysEl.appendChild(button);
  }
}

function colhead() {
  const head = document.getElementById("colhead");
  head.replaceChildren();
  for (const [name, className] of [
    ["SKU", "sku"],
    ["Description", "desc"],
    ["Bin", "bin"],
    ["On hand", "num"],
    ["Out", "num"],
    ["Sales7", "num"],
    ["Price", "num"],
    ["Match", "num match"],
  ]) {
    head.appendChild(el("span", className, name));
  }
}

async function loadStatus() {
  const response = await fetch("/api/status");
  const body = await response.json();
  state.status = body;
  document.getElementById("shop").textContent = body.shop_name || "BACKROOM";
  document.title = `${body.shop_name || "Backroom"} — Backroom`;
  const bits = [`${body.file}`, `${body.records} stock rows`, body.model];
  if (body.database === "sqlite") bits.push("shared database");
  if (body.low_stock) bits.push(`${body.low_stock} at or under ${body.low_stock_at}`);
  if (body.forecast_ready) bits.push("ML forecasts on");
  document.getElementById("filemeta").textContent = bits.join("  ·  ");
  const warn = (body.warnings || []).join(" ");
  const base = body.database === "sqlite"
    ? "Read-only. The shop DBF is not modified. Counts are in the shared database on the server PC."
    : "Read-only. The shop DBF is not modified.";
  document.getElementById("status").textContent = warn ? `${base} ${warn}` : base;
}

async function send(text, page, clear) {
  window.clearTimeout(state.timer);
  const requestId = ++state.request;
  state.text = text;
  state.page = page;
  let response;
  try {
    response = await fetch("/api/command", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, page }),
    });
  } catch (_error) {
    if (requestId !== state.request) return;
    interpEl.textContent = "Backroom is not answering.";
    return;
  }
  const body = await response.json();
  if (requestId !== state.request) return;
  if (!response.ok) {
    interpEl.textContent = body.error || "Request failed.";
    return;
  }
  state.last = body;
  state.page = body.page || 0;
  if (state.selected >= (body.hits || []).length) state.selected = 0;
  render(body);
  if (clear) cmdEl.value = "";
}

function render(body) {
  const hits = body.hits || [];
  const limit = state.status ? state.status.low_stock_at : 5;
  const numbering = body.flow && body.flow.waiting === "pick";
  interpEl.textContent = body.message || "";
  document.getElementById("wintitle").textContent = body.mode === "journal" ? "COUNT LOG" : "INVENTORY BROWSE";
  const page = body.page || 0;
  const shown = hits.length ? `${page * 40 + 1}-${page * 40 + hits.length}` : "0";
  document.getElementById("reccount").textContent = `Showing ${shown} of ${body.total || 0}`;

  if (body.flow && (body.flow.prompt || body.flow.message)) {
    flowEl.hidden = false;
    flowEl.textContent = `${body.flow.title}  step ${body.flow.step}/${body.flow.steps}  ${body.flow.prompt || body.flow.message}`;
  } else {
    flowEl.hidden = true;
    flowEl.textContent = "";
  }

  rowsEl.replaceChildren();
  if (body.mode === "journal") {
    renderJournal(body.journal || []);
  } else if (!hits.length) {
    rowsEl.appendChild(el("div", "empty", "No matching stock."));
  } else {
    hits.forEach((hit, index) => {
      const button = el("button", index === state.selected ? "row selected" : "row");
      button.type = "button";
      button.setAttribute("role", "option");
      button.setAttribute("aria-selected", index === state.selected ? "true" : "false");
      const sku = numbering ? `${index + 1} ${hit.sku}` : hit.sku;
      button.append(
        el("span", "sku", sku),
        el("span", "desc", hit.description),
        el("span", "bin", hit.bin || ""),
        el("span", qtyClass(hit.qty, limit), qtyText(hit.qty)),
        el("span", "num", forecastOut(hit)),
        el("span", "num", forecastSales(hit)),
        el("span", "num", money(hit.price)),
        el("span", "num match", hit.score ? String(Math.round(hit.score)) : ""),
      );
      button.addEventListener("click", () => {
        state.selected = index;
        paintSelection();
        showDetail(hit, body);
      });
      button.addEventListener("dblclick", () => {
        if (body.flow && body.flow.waiting === "pick") send(String(index + 1), 0, true);
      });
      rowsEl.appendChild(button);
    });
  }
  const selected = hits[state.selected] || null;
  showDetail(selected, body);
}

function renderJournal(events) {
  if (!events.length) {
    rowsEl.appendChild(el("div", "empty", "The count log is empty."));
    return;
  }
  for (const event of events) {
    const line = el("div", "row");
    line.append(
      el("span", "sku", event.sku || event.kind),
      el("span", "desc", `${event.kind}  ${event.ts}`),
      el("span", "bin", ""),
      el("span", "num", event.detail && event.detail.counted ? event.detail.counted : ""),
      el("span", "num", ""),
      el("span", "num match", ""),
    );
    rowsEl.appendChild(line);
  }
}

function showDetail(hit, body) {
  detailEl.replaceChildren();
  const flowWaiting = body.flow && body.flow.waiting;
  document.getElementById("sidetitle").textContent = flowWaiting ? body.flow.title.toUpperCase() : "ITEM";
  if (body.mode === "help") {
    detailEl.appendChild(el("p", "", body.message));
    return;
  }
  if (body.mode === "journal") {
    detailEl.appendChild(el("p", "", "Saved counts and notes. These are not written back to the DBF."));
    return;
  }
  if (!hit) {
    detailEl.appendChild(el("p", "muted", "Select a row."));
    return;
  }
  const pairs = [
    ["SKU", hit.sku],
    ["Description", hit.description],
    ["On hand", qtyText(hit.qty)],
    ["Forecast out", forecastOut(hit)],
    ["Forecast sales (7d)", forecastSales(hit)],
    ["Price", money(hit.price)],
    ["Cost", money(hit.cost)],
    ["Bin", hit.bin],
    ["Vendor", hit.vendor],
    ["Record", hit.recno],
    ["File", hit.source],
    ["Match", hit.score ? `${hit.score}  embed ${hit.embed}  spelling ${hit.fuzzy}` : ""],
    ["Why", (hit.reasons || []).join(", ")],
  ];
  const known = new Set(["SKU", "DESC", "ONHAND", "PRICE", "COST", "BIN", "VENDOR"]);
  for (const [key, value] of Object.entries(hit.raw || {})) {
    if (!known.has(key) && value !== null && value !== "") pairs.push([key, value]);
  }
  for (const [key, value] of pairs) {
    if (value === "" || value === null || value === undefined) continue;
    const line = el("div", "kv");
    line.append(el("b", "", key), el("span", "", value));
    detailEl.appendChild(line);
  }
}

function paintSelection() {
  const buttons = rowsEl.querySelectorAll(".row");
  buttons.forEach((button, index) => {
    const on = index === state.selected;
    button.classList.toggle("selected", on);
    button.setAttribute("aria-selected", on ? "true" : "false");
  });
  const hits = (state.last && state.last.hits) || [];
  if (hits[state.selected]) showDetail(hits[state.selected], state.last);
}

function move(delta) {
  const hits = (state.last && state.last.hits) || [];
  if (!hits.length) return;
  state.selected = Math.min(hits.length - 1, Math.max(0, state.selected + delta));
  paintSelection();
  const selected = rowsEl.querySelector(".row.selected");
  if (selected) selected.scrollIntoView({ block: "nearest" });
}

document.getElementById("cmdform").addEventListener("submit", (event) => {
  event.preventDefault();
  const typed = cmdEl.value.trim();
  const waiting = state.last && state.last.flow && state.last.flow.waiting;
  if (!typed && waiting === "pick" && state.last.hits && state.last.hits[state.selected]) {
    send(String(state.selected + 1), 0, true);
    return;
  }
  send(typed, 0, true);
});

cmdEl.addEventListener("input", () => {
  const waiting = state.last && state.last.flow && state.last.flow.waiting;
  if (waiting) return;
  window.clearTimeout(state.timer);
  state.timer = window.setTimeout(() => send(cmdEl.value.trim(), 0, false), 180);
});

document.addEventListener("keydown", (event) => {
  const map = {
    F1: "help",
    F3: "running low",
    F4: "start cycle count",
    F5: "start price check",
    F6: "start receiving note",
    F8: "show journal",
  };
  if (map[event.key]) {
    event.preventDefault();
    send(map[event.key], 0, true);
    return;
  }
  if (event.key === "Escape") {
    event.preventDefault();
    cmdEl.value = "";
    send("cancel", 0, true);
    return;
  }
  if (event.key === "ArrowDown") {
    event.preventDefault();
    move(1);
    return;
  }
  if (event.key === "ArrowUp") {
    event.preventDefault();
    move(-1);
    return;
  }
  if (event.key === "PageDown" || event.key === "PageUp") {
    event.preventDefault();
    if (state.last && state.last.flow) return;
    const next = state.page + (event.key === "PageDown" ? 1 : -1);
    send(state.text, next, false);
  }
});

buildKeys();
colhead();
loadStatus().then(() => send("", 0, true)).catch(() => {
  interpEl.textContent = "Backroom is not answering.";
});
cmdEl.focus();
