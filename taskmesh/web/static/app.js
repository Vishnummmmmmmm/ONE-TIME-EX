"use strict";
const main = document.getElementById("main"), statusBox = document.getElementById("status"), page = document.body.dataset.page;
const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
const key = sessionStorage.getItem("taskmesh-key");
let me, statusTimer;

// ---- helpers. Text always goes in as text nodes, never as HTML.
function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k in el && typeof v !== "string") el[k] = v;
    else if (v !== false && v != null) el.setAttribute(k, v);
  }
  el.append(...kids.flat().filter((k) => k != null && k !== false));
  return el;
}
function s(tag, props = {}, ...kids) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(props)) el.setAttribute(k, v);
  el.append(...kids);
  return el;
}
function say(text) {
  statusBox.textContent = text;
  clearTimeout(statusTimer);
  statusTimer = setTimeout(() => { statusBox.textContent = ""; }, 6000);
}
function signOut() { sessionStorage.removeItem("taskmesh-key"); location.href = "/login"; }
async function api(path, { body, method = body ? "POST" : "GET", raw } = {}) {
  let res;
  try {
    res = await fetch(path, { method, headers: { Authorization: `Bearer ${key}`, ...(body && { "Content-Type": "application/json" }) }, body: body && JSON.stringify(body) });
  } catch { throw new Error("The server can't be reached. Check that it is running."); }
  if (res.ok) return raw ? res.blob() : res.json();
  if (res.status === 401) signOut();
  const detail = (await res.json().catch(() => ({}))).detail;
  throw new Error(Array.isArray(detail) ? detail.map((d) => `${d.loc.slice(1).join(" ")}: ${d.msg}`).join(". ") : detail || `The server answered ${res.status}`);
}
const act = (fn) => async (event) => {
  event.preventDefault();
  const button = event.submitter || event.currentTarget;
  button.disabled = true;
  try { await fn(event); } catch (e) { say(e.message); } finally { button.disabled = false; }
};
const field = (text, control, hint) => h("label", {}, text, hint && h("small", {}, hint), control);
const plural = (n, one, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`;
function when(ts) {
  const d = new Date(ts * 1000), time = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return d.toDateString() === new Date().toDateString() ? time : `${d.toLocaleDateString([], { day: "numeric", month: "short" })}, ${time}`;
}
// Redraw only when the data changed, so typing and scrolling are never interrupted.
function live(el) {
  let last;
  return (data, draw) => {
    const now = JSON.stringify(data);
    if (last === now) return;
    last = now;
    el.replaceChildren(...[draw()].flat().filter(Boolean));
    el.hidden = !el.childElementCount;
  };
}
function poll(load, every = 2500) {
  const tick = async () => {
    try { await load(); } catch (e) { say(e.message); }
    setTimeout(tick, document.hidden ? 15000 : every);
  };
  return tick();
}
const sections = (...names) => { const parts = Object.fromEntries(names.map((n) => [n, h("section")])); main.replaceChildren(...Object.values(parts)); return parts; };

const VERB = { tests: "Write tests", build: "Build", check: "Check" };
const FIXED = { "gate:scope": "Approve tests", "gate:review": "Review code", "gate:release": "Release", package: "Package" };
const label = (id) => FIXED[id] || `${VERB[id.split(":")[0]]} ${id.split(":")[1]}`;
const WORD = { pending: "Not started", running: "Working", waiting: "Your turn", blocked: "Stuck", done: "Done", cancelled: "Stopped" };

// ---- the line board
function jobText(j) {
  if (j.status !== "active") return j.status === "released" ? "Released" : "Cancelled";
  const at = j.line.find((x) => x.state !== "done");
  if (j.needs_human) return at.state === "blocked" || j.line.some((x) => x.state === "blocked") ? "Stuck, needs a person" : `${FIXED[j.line.find((x) => x.state === "waiting").stage]}: ${me.role === "admin" ? "your turn" : "with our reviewer"}`;
  return j.running ? `${VERB[at.stage] || FIXED[at.stage]}${at.total > 1 ? `, ${at.done} of ${at.total}` : ""}` : "Queued";
}
function board(el) {
  const rows = new Map(), list = h("div"), table = h("div", { class: "lines" }, h("div", { class: "headrow" }, h("span", {}, "Job"),
    h("ol", {}, ["Write tests", "Approve tests", "Build", "Check", "Review code", "Package", "Release"].map((t) => h("li", {}, t)))), list);
  return (jobs) => {
    if (!jobs.length) return el.replaceChildren(empty());
    if (!table.isConnected) el.replaceChildren(table);
    const keep = new Set(jobs.map((j) => j.id));
    for (const [id, r] of rows) if (!keep.has(id)) { r.el.remove(); rows.delete(id); }
    jobs.forEach((j, i) => {
      let r = rows.get(j.id);
      if (!r) {
        const stops = j.line.map((x) => h("i", { class: x.stage.startsWith("gate") ? "gate" : "" })), run = h("div", { class: "run" }), train = h("div", { class: "train" }), name = h("span", { class: "name" });
        r = { stops, run, train, name, el: h("a", { class: "job", href: `/app/jobs/${j.id}` }, name, h("div", { class: "lane", "aria-hidden": "true" }, run, stops, train)) };
        rows.set(j.id, r);
      }
      if (list.children[i] !== r.el) list.insertBefore(r.el, list.children[i] || null);
      const next = j.line.findIndex((x) => x.state !== "done"), at = j.status === "released" ? 6 : Math.max(0, next), text = jobText(j);
      const small = h("small", { class: j.needs_human ? "turn" : "" }, j.needs_human ? h("span", {}, text) : text);
      r.name.replaceChildren(j.title, small);
      r.run.style.transform = `scaleX(${at / 6})`;
      r.train.style.transform = `translateX(${at * 100}%)`;
      r.train.hidden = !(j.status === "active" && !j.needs_human);
      r.train.style.display = r.train.hidden ? "none" : "";
      j.line.forEach((x, k) => { r.stops[k].className = `${x.stage.startsWith("gate") ? "gate " : ""}${j.status === "cancelled" && x.state !== "done" ? "" : x.state}`; });
    });
  };
}
const empty = () => h("div", { class: "form" }, h("h2", {}, "Nothing on the line yet"), h("p", {}, "Describe a function and TaskMesh will write its tests, then stop for approval."), h("div", {}, h("a", { class: "btn", href: "/app/new" }, "Create a job")));

const pages = {};
pages.overview = () => {
  const p = sections("head", "map", "recent"), head = live(p.head), recent = live(p.recent), draw = board(p.map);
  return poll(async () => {
    const [jobs, log, who] = await Promise.all([api("/api/jobs"), api("/api/activity"), api("/api/me")]);
    const wait = jobs.filter((j) => j.status === "active" && j.needs_human).length, going = jobs.filter((j) => j.running).length;
    const admin = me.role === "admin";
    head([wait, going, who.balance, jobs.length], () => [
      h("div", { class: "between" }, h("h1", {}, admin ? (wait ? `${plural(wait, "job")} ${wait === 1 ? "waits" : "wait"} for you` : going ? "All moving. Nothing needs you." : "The line is clear") : "Your jobs"),
        h("div", { class: "row" }, admin && wait > 0 && h("a", { class: "btn", href: "/app/approvals" }, "Give a signal"), h("a", { class: wait && admin ? "btn line" : "btn", href: "/app/new" }, "New job"))),
      !admin && h("p", {}, `${who.balance.toLocaleString()} credits available`)]);
    const order = (j) => (j.status !== "active" ? 2 : j.needs_human ? 0 : 1);
    draw(jobs.sort((a, b) => order(a) - order(b) || b.created - a.created).slice(0, 12));
    recent(log.slice(0, 6), () => log.length && [h("div", { class: "between" }, h("h2", {}, "Latest"), h("a", { href: "/app/activity" }, "All activity")), logList(log.slice(0, 6), true)]);
  });
};
const logList = (rows, title) => h("ol", { class: "log" }, rows.map((e) => h("li", {}, h("span", { class: "soft num" }, when(e.ts)), h("span", {}, e.actor.replace("human:", "")),
  h("span", {}, title && h("a", { href: `/app/jobs/${e.job_id}` }, e.title), title && ". ", e.node ? `${label(e.node)}: ${e.message}` : e.message))));

pages.jobs = () => {
  const p = sections("head", "list"), search = h("input", { type: "search", "aria-label": "Search jobs", placeholder: "Search by title or client" }), draw = live(p.list);
  let jobs = [], show = "all";
  const buttons = [["all", "All"], ["active", "Running"], ["released", "Released"], ["cancelled", "Cancelled"]].map(([id, text]) => h("button", { type: "button", "aria-pressed": String(id === show), onclick: () => { show = id; buttons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.id === id))); render(); }, "data-id": id }, text));
  p.head.append(h("div", { class: "between" }, h("h1", {}, "Jobs"), h("a", { class: "btn", href: "/app/new" }, "New job")), h("div", { class: "between" }, h("div", { class: "filters" }, buttons), h("div", { class: "narrow" }, search)));
  search.addEventListener("input", () => render());
  function render() {
    const q = search.value.trim().toLowerCase(), rows = jobs.filter((j) => (show === "all" || j.status === show) && `${j.title} ${j.client}`.toLowerCase().includes(q));
    draw([rows, q, show], () => !jobs.length ? empty() : !rows.length ? h("p", {}, "No jobs match. Clear the search or choose All.") : h("div", { class: "scroll", tabindex: "0", role: "region", "aria-label": "Jobs table" }, h("table", {},
      h("thead", {}, h("tr", {}, h("th", {}, "Job"), h("th", {}, "Client"), h("th", {}, "State"), h("th", { class: "right" }, "Credits spent"), h("th", { class: "right" }, "Started"))),
      h("tbody", {}, rows.map((j) => h("tr", {}, h("td", {}, h("a", { href: `/app/jobs/${j.id}` }, j.title)), h("td", {}, j.client), h("td", {}, jobText(j)), h("td", { class: "right num" }, `${j.spent} of ${j.budget}`), h("td", { class: "right num" }, when(j.created))))))));
  }
  return poll(async () => { jobs = await api("/api/jobs"); render(); });
};

pages.job = () => {
  const id = location.pathname.split("/").pop(), p = sections("head", "decisions", "map", "credits", "functions", "log"), put = Object.fromEntries(Object.entries(p).map(([k, el]) => [k, live(el)])), admin = me.role === "admin";
  return poll(load);
  async function load() {
    const job = await api(`/api/jobs/${id}`);
    document.title = `${job.title} | TaskMesh`;
    put.head([job.status, job.artifact_sha256, job.budget], () => jobHead(job, admin, load));
    const open = admin && job.status === "active" ? job.nodes.filter((n) => ["waiting", "blocked"].includes(n.status)) : [];
    put.decisions(open.map((n) => [n.id, n.status, n.reason, n.started, n.attempt]), () => open.map((n) => decision(job, n, load)));
    put.map(job.nodes.map((n) => [n.id, n.status, n.attempt, n.spent]), () => [h("h2", {}, "Route"), graph(job.nodes, job.modules.map((m) => m.name))]);
    put.credits([job.credits, job.budget], () => credits(job));
    put.functions(job.nodes.map((n) => n.result), () => [h("h2", {}, "Functions"), ...job.modules.map((m) => functionView(job, m))]);
    put.log(job.events[0], () => [h("h2", {}, "History"), logList(job.events)]);
  }
};
function jobHead(job, admin, done) {
  const download = act(async () => {
    const url = URL.createObjectURL(await api(`/api/jobs/${job.id}/artifact`, { raw: true }));
    h("a", { href: url, download: `taskmesh-${job.id}.zip` }).click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  const stop = h("button", { type: "button", class: "btn line", onclick: act(async () => {
    if (stop.dataset.sure !== "yes") {
      stop.dataset.sure = "yes"; stop.textContent = "Yes, cancel this job";
      setTimeout(() => { stop.dataset.sure = ""; stop.textContent = "Cancel job"; }, 5000);
      return;
    }
    await api(`/api/jobs/${job.id}/cancel`, { method: "POST", body: {} }); say("Job cancelled. Unused credits were returned."); done();
  }) }, "Cancel job");
  return h("div", { class: "between" }, h("div", {}, h("h1", {}, job.title), h("p", { class: "soft" }, `${job.client}, started ${when(job.created)}${job.status === "active" ? "" : `, ${job.status}`}`)),
    h("div", { class: "row" }, job.artifact_sha256 && (admin || job.status === "released") && h("button", { type: "button", class: job.status === "released" ? "btn" : "btn line", onclick: download }, "Download package"), job.status === "active" && stop));
}

// ---- decisions
const ASK = {
  "gate:scope": ["Are these the right tests?", "The builder will be held to exactly these. Fix anything wrong now, because a wrong answer here becomes a wrong requirement."],
  "gate:review": ["Is this code ready?", "Every test passed. Read the code, and look at any planted bug the tests missed."],
  "gate:release": ["Release this to the client?", "They can download the package as soon as you approve."],
};
function decision(job, node, done) {
  const gate = node.status === "waiting", [title, text] = gate ? ASK[node.id] : [`${label(node.id)} is stuck`, node.reason || "This step needs a decision."];
  const note = h("textarea", { rows: 2, maxlength: "2000" }), extra = h("input", { type: "number", min: "0", value: "0", inputmode: "numeric" });
  const tests = node.id === "gate:scope" ? job.modules.map((m) => caseEditor(m, job.nodes.find((n) => n.id === `tests:${m.name}`).result.cases)) : [];
  const send = (action) => act(async () => {
    if (action === "send_back" && !note.value.trim()) { note.focus(); throw new Error("Write a note first, so the agent knows what to change."); }
    const body = { action, note: note.value };
    if (action === "approve" && tests.length) body.cases = Object.fromEntries(tests.map((t) => [t.name, t.read()]));
    if (action === "retry") body.credits = Number(extra.value) || 0;
    await api(`/api/jobs/${job.id}/steps/${encodeURIComponent(node.id)}/decision`, { body });
    say({ approve: "Signal cleared", send_back: "Sent back", retry: "Trying again" }[action]);
    await done();
  });
  return h("section", { class: "decision", "aria-label": title }, h("h2", {}, title), h("p", {}, text), tests.map((t) => t.el), !gate && node.feedback && h("pre", {}, node.feedback),
    field(gate ? "Note" : "Advice for the agent", note, gate ? "Needed if you send work back." : "Optional. It is added to the agent's instructions."),
    !gate && h("div", { class: "narrow" }, field("Extra credits", extra, `Taken from ${job.client}'s balance.`)),
    h("div", { class: "row" }, gate ? [h("button", { type: "button", class: "btn", onclick: send("approve") }, { "gate:scope": "Approve tests", "gate:review": "Approve code", "gate:release": "Release to client" }[node.id]), h("button", { type: "button", class: "btn line", onclick: send("send_back") }, "Send back")]
      : h("button", { type: "button", class: "btn", onclick: send("retry") }, "Try again")));
}
function caseEditor(module, cases) {
  const body = h("tbody");
  const add = (c = { call: `${module.name}()`, expect: "", raises: "" }) => {
    const input = (k, name) => h("input", { value: c[k], "aria-label": name, "data-k": k, spellcheck: "false" });
    const row = h("tr", {}, h("td", {}, input("call", "Call")), h("td", {}, input("expect", "Returns")), h("td", {}, input("raises", "Or raises")), h("td", {}, h("button", { class: "link", type: "button", "aria-label": `Remove test ${c.call}`, onclick: () => row.remove() }, "Remove")));
    body.append(row);
  };
  cases.forEach(add);
  return { name: module.name, read: () => [...body.rows].map((r) => Object.fromEntries([...r.querySelectorAll("input")].map((i) => [i.dataset.k, i.value]))),
    el: h("div", { class: "block" }, h("h3", {}, h("code", {}, module.signature)), h("p", {}, module.description),
      h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, ["Call", "Returns", "Or raises", ""].map((t) => h("th", {}, t)))), body)), h("div", {}, h("button", { type: "button", class: "btn line", onclick: () => add() }, "Add a test"))) };
}
pages.approvals = () => {
  const p = sections("head", "queue", "now"), head = live(p.head), queue = live(p.queue), now = live(p.now);
  let chosen = null;
  return poll(load);
  async function load() {
    const jobs = (await api("/api/jobs")).filter((j) => j.status === "active" && j.needs_human).sort((a, b) => a.created - b.created);
    badge(jobs.length);
    if (!jobs.some((j) => j.id === chosen)) chosen = jobs[0]?.id || null;
    head(jobs.length, () => [h("h1", {}, jobs.length ? `${plural(jobs.length, "signal")} to give` : "No signals to give"), !jobs.length && h("p", {}, "Every job is either moving or finished. This page updates by itself.")]);
    queue([jobs.map((j) => [j.id, j.title, jobText(j)]), chosen], () => jobs.length > 1 && h("div", { class: "filters" }, jobs.map((j) => h("button", { type: "button", "aria-pressed": String(j.id === chosen), onclick: () => { chosen = j.id; load(); } }, j.title))));
    const job = chosen && await api(`/api/jobs/${chosen}`), open = job ? job.nodes.filter((n) => ["waiting", "blocked"].includes(n.status)) : [];
    now(open.map((n) => [job.id, n.id, n.status, n.started, n.attempt]), () => open.length && [h("p", {}, h("a", { href: `/app/jobs/${job.id}` }, job.title), ` for ${job.client}`), ...open.map((n) => decision(job, n, load)),
      ...(open.some((n) => n.id === "gate:scope") ? [] : job.modules.map((m) => functionView(job, m)))]);
  }
};

function functionView(job, m) {
  const get = (kind) => job.nodes.find((n) => n.id === `${kind}:${m.name}`), tests = get("tests").result, build = get("build").result, check = get("check").result, missed = check?.bugs?.missed || [];
  const rows = check?.cases?.length ? check.cases : (tests?.cases || []).map((c) => ({ call: c.call, want: c.raises || c.expect, hidden: c.hidden }));
  return h("article", { class: "function" }, h("h3", {}, h("code", {}, m.signature)), h("p", {}, m.description), m.depends_on.length > 0 && h("p", { class: "soft" }, `Uses ${m.depends_on.join(", ")}`),
    build && h("pre", { tabindex: "0" }, h("code", {}, build.code)),
    check?.problems?.length > 0 && h("pre", { class: "bad" }, check.problems.join("\n")),
    rows.length > 0 && h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, ["Test", "Expected", "Got", "Shown to builder"].map((t) => h("th", {}, t)))),
      h("tbody", {}, rows.map((r) => h("tr", {}, h("td", {}, h("code", {}, r.call)), h("td", {}, h("code", {}, r.want)), h("td", { class: r.ok === false ? "bad" : "" }, r.got == null ? "Not run yet" : h("code", {}, r.ok ? r.got : `${r.got} (failed)`)), h("td", {}, r.hidden ? "No" : "Yes")))))),
    check?.bugs && h("p", {}, check.bugs.caught == null ? `The planted-bug test did not finish: ${check.bugs.note}` : `The tests caught ${check.bugs.caught} of ${check.bugs.planted} planted bugs.`, missed.length > 0 && ` Missed: ${missed.map((b) => `line ${b.line} (${b.change})`).join(", ")}.`));
}
function credits(job) {
  const { spent, steps, reserve, pool } = job.credits, returned = job.budget - spent - steps - reserve - pool, meter = h("div", { class: "meter", role: "img", "aria-label": `${spent} of ${job.budget} credits spent` });
  for (const [name, value] of [["spent", spent], ["steps", steps], ["reserve", reserve]]) { const bar = h("div", { class: name }); bar.style.width = `${(100 * value) / job.budget}%`; meter.append(bar); }
  const item = (cls, text, value) => h("span", { class: "num" }, cls && h("i", { class: cls }), `${text} ${value.toLocaleString()}`);
  return [h("h2", {}, `${spent} of ${job.budget.toLocaleString()} credits spent`), meter, h("div", { class: "key" }, item("spent", "Spent", spent), item("steps", "Set aside for steps", steps), item("reserve", "Reserve", reserve), item("pool", "Pool", pool), returned > 0 && item("", "Returned", returned))];
}

// ---- job route: one lane per function, one column per dependency level
function graph(nodes, lanes) {
  const GX = 148, GY = 96, P = 74, by = Object.fromEntries(nodes.map((n) => [n.id, n])), depth = {}, at = {};
  const level = (n) => (depth[n.id] ??= n.deps.length ? 1 + Math.max(...n.deps.map((d) => level(by[d]))) : 0);
  const reaches = (from, to) => from !== to && by[from].deps.some((d) => d === to || reaches(d, to));
  nodes.forEach(level);
  const cols = Math.max(...Object.values(depth)), width = P * 2 + cols * GX, height = 40 + lanes.length * GY;
  for (const n of nodes) at[n.id] = { x: P + depth[n.id] * GX, y: 34 + GY * (n.module ? lanes.indexOf(n.module) : (lanes.length - 1) / 2) };
  const svg = s("svg", { width, height, role: "img", "aria-label": nodes.map((n) => `${label(n.id)}: ${WORD[n.status]}`).join(". ") }), over = s("g");
  for (const n of nodes) for (const d of n.deps) {
    if (n.deps.some((o) => o !== d && reaches(o, d))) continue; // already implied by a longer route
    const a = at[d], b = at[n.id], dy = Math.abs(b.y - a.y), slope = Math.min(dy, GX - 70), end = depth[n.id] - depth[d] > 1 || n.kind === "gate" ? b.x - 26 : a.x + 40 + slope;
    const path = dy ? `M${a.x} ${a.y}H${end - slope}L${end} ${b.y}H${b.x}` : `M${a.x} ${a.y}H${b.x}`;
    svg.append(s("path", { class: `edge ${by[d].status === "done" ? "done" : ""}`, d: path }));
    if (n.status === "running" && !over.childElementCount) {
      const train = s("rect", { class: "train", x: -21, y: -11, width: 42, height: 22, rx: 6 });
      if (calm) train.setAttribute("transform", `translate(${b.x} ${b.y})`); else train.append(s("animateMotion", { dur: "1.8s", repeatCount: "indefinite", path, rotate: "auto" }));
      over.append(train);
    }
  }
  for (const n of nodes) {
    const { x, y } = at[n.id], big = ["waiting", "blocked"].includes(n.status) ? 17 : 11, name = n.module && lanes.length > 1 ? `${VERB[n.kind]}` : label(n.id).split(" ").slice(0, 2).join(" ");
    const sub = WORD[n.status] + (n.attempt && n.status !== "blocked" ? `, try ${n.attempt + 1}` : "") + (n.spent ? `, ${n.spent} cr` : "");
    svg.append(s("g", { class: `n ${n.status}` }, s("title", {}, `${label(n.id)}: ${sub}`), n.kind === "gate" ? s("rect", { x: x - big, y: y - big, width: big * 2, height: big * 2, rx: 2 }) : s("circle", { cx: x, cy: y, r: big }),
      s("text", { x, y: y + 34 }, n.module && lanes.length > 1 && n.kind === "tests" ? (n.module.length > 18 ? `${n.module.slice(0, 17)}…` : n.module) : name), s("text", { class: "sub", x, y: y + 51 }, sub)));
  }
  svg.append(over);
  const box = h("div", { class: "graph", tabindex: "0", role: "region", "aria-label": "Job route" }, svg), active = nodes.find((n) => ["waiting", "blocked", "running"].includes(n.status));
  if (active) requestAnimationFrame(() => { box.scrollLeft = at[active.id].x - box.clientWidth / 2; });
  return box;
}

// ---- new job, with the route drawn as you type
pages.new = async () => {
  const admin = me.role === "admin", sets = [], list = h("div", { class: "form" }), preview = h("section"), draw = live(preview);
  const title = h("input", { required: true, minlength: "3", maxlength: "120" }), budget = h("input", { type: "number", min: "60", value: "200", required: true }), client = h("input", { required: true, pattern: "[a-z0-9][a-z0-9-]{0,39}", list: "clients" }), known = h("datalist", { id: "clients" });
  const balance = h("small", {}, "At least 60 per function. Unused credits come back.");
  const read = () => sets.map((x) => x.read());
  function route() {
    const mods = read().map((m, i) => ({ name: m.signature.split("(")[0].trim() || `function ${i + 1}`, deps: m.depends_on })), names = mods.map((m) => m.name);
    const loop = (n, seen = []) => seen.includes(n) || mods.find((m) => m.name === n).deps.some((d) => names.includes(d) && loop(d, [...seen, n]));
    const bad = new Set(names).size !== names.length ? "Two functions share a name." : names.some((n) => loop(n)) ? "These functions depend on each other in a circle." : mods.flatMap((m) => m.deps).find((d) => !names.includes(d));
    draw([mods, bad], () => {
      const say_ = bad && (names.includes(bad) || bad.endsWith(".") ? bad : `There is no function called ${bad} in this job.`);
      if (bad) return [h("h2", {}, "Route"), h("p", { class: "bad" }, say_)];
      const n = (id, kind, module, deps) => ({ id, kind, module, deps, status: "pending", attempt: 0, spent: 0 });
      return [h("h2", {}, "Route"), graph([...names.map((x) => n(`tests:${x}`, "tests", x, [])), n("gate:scope", "gate", null, names.map((x) => `tests:${x}`)),
        ...mods.flatMap((m) => [n(`build:${m.name}`, "build", m.name, ["gate:scope", ...m.deps.map((d) => `check:${d}`)]), n(`check:${m.name}`, "check", m.name, [`build:${m.name}`])]),
        n("gate:review", "gate", null, names.map((x) => `check:${x}`)), n("package", "package", null, ["gate:review"]), n("gate:release", "gate", null, ["package"])], names)];
    });
    budget.min = String(60 * sets.length);
    if (Number(budget.value) < 60 * sets.length) budget.value = 60 * sets.length;
  }
  function add() {
    const signature = h("input", { required: true, class: "code", placeholder: "slugify(text: str) -> str", spellcheck: "false" }), description = h("textarea", { required: true, minlength: "10", maxlength: "4000", rows: 4 }), uses = h("input", { class: "code", spellcheck: "false" });
    const entry = { read: () => ({ signature: signature.value, description: description.value, depends_on: uses.value.split(",").map((x) => x.trim()).filter(Boolean) }) };
    const set = h("div", { class: "piece" }, field("Signature", signature, "Name, inputs and output, as in Python."), field("What it must do", description, "Every rule, what happens at the limits, and when it should raise an error."), field("Uses", uses, "Optional. Other functions in this job, separated by commas."),
      sets.length > 0 && h("div", {}, h("button", { type: "button", class: "link", onclick: () => { set.remove(); sets.splice(sets.indexOf(entry), 1); route(); } }, "Remove this function")));
    sets.push(entry); list.append(set); route();
    if (sets.length > 1) signature.focus();
  }
  const form = h("form", { class: "form", onsubmit: act(async () => {
    const body = { title: title.value, budget: Number(budget.value), modules: read() };
    if (admin) body.client = client.value;
    location.href = `/app/jobs/${(await api("/api/jobs", { body })).id}`;
  }) }, field("Title", title), h("div", { class: "two" }, admin && field("Client", client, "Whose credits pay for this."), h("label", {}, "Budget in credits", balance, budget)), known, list,
  h("div", { class: "row" }, h("button", { class: "btn" }, "Start job"), h("button", { type: "button", class: "btn line", onclick: () => (sets.length < 12 ? add() : say("A job can hold 12 functions.")) }, "Add another function")));
  main.replaceChildren(h("h1", {}, "New job"), preview, form);
  form.addEventListener("input", route);
  add(); title.focus();
  if (admin) known.append(...(await api("/api/clients")).map((c) => h("option", { value: c.name }, `${c.balance} credits`)));
  else balance.textContent = `You have ${me.balance.toLocaleString()}. At least 60 per function.`;
};

pages.credits = () => {
  const p = sections("head", "add", "audit", "moves"), head = live(p.head), moves = live(p.moves), admin = me.role === "admin";
  if (admin) {
    const name = h("input", { required: true, pattern: "[a-z0-9][a-z0-9-]{0,39}", autocomplete: "off" }), amount = h("input", { type: "number", min: "1", required: true });
    p.add.append(h("h2", {}, "Add credits"), h("form", { class: "form", onsubmit: act(async () => {
      const { balance } = await api(`/api/clients/${encodeURIComponent(name.value)}/credits`, { body: { amount: Number(amount.value) } });
      say(`${name.value} now has ${balance.toLocaleString()} credits`); amount.value = ""; await load();
    }) }, h("div", { class: "two" }, field("Client", name), field("Credits", amount)), h("div", {}, h("button", { class: "btn" }, "Add credits"))));
    const result = h("p", { role: "status" });
    p.audit.append(h("h2", {}, "Check the ledger"), h("p", {}, "Rebuilds every balance from the full history and compares it with what is stored."), h("div", {}, h("button", { type: "button", class: "btn line", onclick: act(async () => {
      const a = await api("/api/ledger/audit");
      result.className = a.ok ? "good" : "bad"; result.textContent = a.ok ? `Balanced across ${plural(a.transfers, "transfer")}.` : `These accounts don't match: ${a.mismatched.join(", ")}`;
    }) }, "Run the check")), result);
  } else { p.add.hidden = p.audit.hidden = true; }
  const account = (n) => n === "system:issued" ? "Issued" : n.startsWith("client:") ? n.slice(7) : ((x) => x[2] === "node" ? label(x.slice(3).join(":")) : { pool: "Job pool", reserve: "Job reserve", spent: "Spent" }[x[2]])(n.split(":"));
  async function load() {
    const [rows, clients, who] = await Promise.all([api("/api/ledger/transfers"), admin ? api("/api/clients") : [], api("/api/me")]);
    head([clients, who.balance], () => [h("h1", {}, "Credits"), h("div", { class: "tally" }, (admin ? clients : [{ name: "Available", balance: who.balance }]).map((c) => h("div", {}, h("b", {}, c.balance.toLocaleString()), h("span", {}, c.name)))), admin && !clients.length && h("p", {}, "No client has credits yet. Add some below.")]);
    moves(rows[0]?.id, () => rows.length && [h("h2", {}, "Transfers"), h("div", { class: "scroll", tabindex: "0", role: "region", "aria-label": "Transfers table" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "When"), h("th", {}, "From"), h("th", {}, "To"), h("th", {}, "Why"), h("th", { class: "right" }, "Credits"))),
      h("tbody", {}, rows.map((r) => h("tr", {}, h("td", { class: "num" }, when(r.ts)), h("td", {}, account(r.src)), h("td", {}, account(r.dst)), h("td", {}, r.job_id && h("a", { href: `/app/jobs/${r.job_id}` }, r.title), r.job_id && ". ", r.reason), h("td", { class: "right num" }, r.amount.toLocaleString())))))), rows.length === 100 && h("p", { class: "soft" }, "Showing the latest 100.")]);
  }
  return poll(load, 5000);
};

pages.activity = () => {
  const list = h("ol", { class: "log" }), more = h("button", { type: "button", class: "btn line", hidden: true }, "Show earlier"), none = h("p", { hidden: true }, "Nothing has happened yet.");
  let newest = 0, oldest = null;
  main.replaceChildren(h("h1", {}, "Activity"), h("section", {}, none, list, h("div", {}, more)));
  const rows = (items) => [...logList(items, true).children];
  more.addEventListener("click", act(async () => { const items = await api(`/api/activity?before=${oldest}`); list.append(...rows(items)); oldest = items.at(-1)?.id; more.hidden = items.length < 100; }));
  return poll(async () => {
    const items = await api("/api/activity"), fresh = items.filter((e) => e.id > newest);
    none.hidden = items.length > 0;
    if (!fresh.length) return;
    list.prepend(...rows(fresh)); newest = fresh[0].id;
    if (oldest === null) { oldest = items.at(-1).id; more.hidden = items.length < 100; }
  }, 4000);
};

pages.enquiries = () => {
  const p = sections("all"), draw = live(p.all);
  async function load() {
    const rows = await api("/api/enquiries");
    draw(rows, () => [h("h1", {}, "Messages"), !rows.length && h("p", {}, "Messages from the contact page appear here."), ...rows.map((m) => {
      const del = h("button", { type: "button", class: "link", onclick: act(async () => {
        if (del.dataset.sure !== "yes") { del.dataset.sure = "yes"; del.textContent = "Delete for good?"; setTimeout(() => { del.dataset.sure = ""; del.textContent = "Delete"; }, 5000); return; }
        await api(`/api/enquiries/${m.id}`, { method: "DELETE" }); say("Message deleted"); await load();
      }) }, "Delete");
      return h("article", { class: "function" }, h("div", { class: "between" }, h("h2", {}, m.name), h("span", { class: "soft num" }, when(m.ts))), h("p", {}, m.message), h("div", { class: "row" }, h("a", { href: `mailto:${encodeURIComponent(m.email).replace("%40", "@")}` }, m.email), del));
    })]);
  }
  return poll(load, 8000);
};

// ---- start
function badge(n) { const b = document.querySelector("[data-waiting]"); b.textContent = n; b.hidden = !n; }
async function start() {
  if (!key) return location.replace("/login");
  document.querySelector("[data-signout]").addEventListener("click", signOut);
  try { me = await api("/api/me"); } catch (e) { say(e.message); return setTimeout(start, 4000); }
  document.querySelector("[data-me]").textContent = me.name;
  if (me.role === "admin") {
    document.querySelectorAll("[data-admin]").forEach((el) => { el.hidden = false; });
    if (page !== "approvals") poll(async () => badge((await api("/api/jobs")).filter((j) => j.status === "active" && j.needs_human).length), 6000);
  } else if (["approvals", "enquiries"].includes(page)) return location.replace("/app");
  pages[page]();
}
start();
