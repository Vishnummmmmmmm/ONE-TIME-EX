"use strict";
const $ = (q, el = document) => el.querySelector(q), $$ = (q, el = document) => [...el.querySelectorAll(q)];
const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
gsap.registerPlugin(ScrollTrigger, SplitText);
gsap.defaults({ ease: "power3.out", duration: 0.7 });

// ---- menu
const menu = $(".menu"), nav = $("#nav");
menu?.addEventListener("click", () => { menu.setAttribute("aria-expanded", String(nav.classList.toggle("open"))); });
addEventListener("keydown", (e) => { if (e.key === "Escape" && nav.classList.contains("open")) { menu.click(); menu.focus(); } });

// ---- smooth scrolling, driven by GSAP's clock
if (!calm) {
  const lenis = new Lenis({ autoRaf: false, anchors: true, stopInertiaOnNavigate: true });
  lenis.on("scroll", ScrollTrigger.update);
  gsap.ticker.add((t) => lenis.raf(t * 1000));
  gsap.ticker.lagSmoothing(0);
}

document.fonts.ready.then(() => {
  const intro = $$("[data-intro]");
  if (calm) gsap.set(intro, { visibility: "visible" });
  else {
    gsap.set(intro, { visibility: "visible" });
    const head = intro.find((el) => el.tagName === "H1");
    if (head) {
      const split = SplitText.create(head, { type: "lines,words", mask: "lines" });
      gsap.from(split.words, { yPercent: 105, duration: 0.8, stagger: 0.055, onComplete: () => split.revert() });
    }
    gsap.from(intro.filter((el) => el !== head), { y: 26, opacity: 0, delay: 0.35, stagger: 0.09 });
    for (const el of $$("[data-split]")) {
      const split = SplitText.create(el, { type: "lines,words", mask: "lines" });
      gsap.from(split.words, { yPercent: 105, stagger: 0.035, scrollTrigger: { trigger: el, start: "top 84%", once: true }, onComplete: () => split.revert() });
    }
    const arriving = $(".arrive i");
    if (arriving) gsap.from(arriving, { x: () => -arriving.offsetLeft - arriving.offsetWidth, duration: 1.8, ease: "power4.out" });
    const bars = $("[data-bars]");
    if (bars) gsap.from($$("i", bars), { scaleX: 0, duration: 1.3, ease: "power4.out", stagger: 0.16, scrollTrigger: { trigger: bars, start: "top 78%", once: true } });
    const rows = $("[data-rows]");
    if (rows) $$("tbody tr", rows).forEach((tr) => gsap.from(tr.children, { x: -24, opacity: 0, stagger: 0.12, scrollTrigger: { trigger: tr, start: "top 90%", once: true } }));
  }
  // A signal clears as you reach it.
  $$("[data-sig]").forEach((li) => {
    const lamp = $(".lamp", li);
    if (!lamp) return;
    if (calm) lamp.classList.add("clear");
    else ScrollTrigger.create({ trigger: li, start: "top 62%", onEnter: () => lamp.classList.add("clear"), onLeaveBack: () => lamp.classList.remove("clear") });
  });
  replay(); route(); hero();
  document.documentElement.classList.add("ready");
  ScrollTrigger.refresh();
});

// ---- replay: the pinned panel shows the state for the paragraph being read
function replay() {
  const stage = $("[data-stage]");
  if (!stage) return;
  const steps = $$("[data-step]");
  if (!calm) stage.dataset.at = "0";
  steps.forEach((el) => ScrollTrigger.create({ trigger: el, start: "top 60%", end: "bottom 60%",
    onEnter: () => { stage.dataset.at = el.dataset.step; }, onEnterBack: () => { stage.dataset.at = el.dataset.step; } }));
}
// ---- how it works: the train follows your reading position
function route() {
  const el = $("[data-route]");
  if (!el || calm) return;
  const rail = $(".rail", el);
  gsap.timeline({ defaults: { ease: "none" }, scrollTrigger: { trigger: el, start: "top 55%", end: "bottom 55%", scrub: 0.4, invalidateOnRefresh: true } })
    .fromTo($("i", rail), { scaleY: 0 }, { scaleY: 1, duration: 1 }, 0).to($("b", rail), { y: () => rail.offsetHeight, duration: 1 }, 0);
  $$(".halt", el).forEach((h) => gsap.from(h.children, { y: 40, opacity: 0, stagger: 0.1, scrollTrigger: { trigger: h, start: "top 78%", once: true } }));
}

// ---- hero: a small working model of one job
function hero() {
  const root = $("[data-hero]");
  if (!root) return;
  const svg = $("[data-map]"), layer = $("[data-trains]"), button = $("[data-signal]"), say = $("[data-say]"), board = $(".board");
  const lamps = $$("[data-lamp]", svg), paths = Object.fromEntries($$("[data-p]", svg).map((p) => [p.dataset.p, p]));
  if (calm) { button.remove(); return; }
  const NS = "http://www.w3.org/2000/svg";
  let live = [], lead = null, camera = 0, gate = null, visible = true;
  function train(name) {
    const g = document.createElementNS(NS, "g"), r = document.createElementNS(NS, "rect"), t = document.createElementNS(NS, "text"), w = name.length * 9.1 + 30;
    g.setAttribute("class", "car");
    for (const [k, v] of Object.entries({ x: -w / 2, y: -18, width: w, height: 36, rx: 8 })) r.setAttribute(k, v);
    t.textContent = name; g.append(r, t); layer.append(g);
    const car = { g, x: 0, y: 0 };
    live.push(car);
    return car;
  }
  const drop = (car) => { car.g.remove(); live = live.filter((c) => c !== car); };
  function ride(car, path, seconds, from = 0, to = 1, ease = "power1.inOut") {
    const el = paths[path], length = el.getTotalLength(), at = { p: from };
    const place = () => {
      const d = at.p * length, a = el.getPointAtLength(Math.max(0, d - 1)), b = el.getPointAtLength(Math.min(length, d + 1));
      let turn = Math.atan2(b.y - a.y, b.x - a.x) * 57.2958;
      if (Math.abs(turn) > 90) turn -= 180; // keep the name the right way up on the way back
      car.x = (a.x + b.x) / 2; car.y = (a.y + b.y) / 2;
      car.g.setAttribute("transform", `translate(${car.x} ${car.y}) rotate(${turn})`);
    };
    place();
    return gsap.to(at, { p: to, duration: seconds, ease, onUpdate: place }).then();
  }
  const pause = (s) => new Promise((done) => gsap.delayedCall(s, done));
  function signal(i, text) {
    say.textContent = text;
    button.disabled = false;
    return new Promise((done) => {
      const clear = () => { if (gate !== clear) return; gate = null; wait.kill(); button.disabled = true; lamps[i].classList.add("clear"); done(); };
      gate = clear;
      const wait = gsap.delayedCall(5, clear); // moves on by itself if nobody presses
    }).then(() => pause(0.25));
  }
  button.addEventListener("click", () => gate?.());

  async function job(names) {
    lamps.forEach((l) => l.classList.remove("clear"));
    const whole = train("new job"); lead = whole;
    say.textContent = "The tester is writing tests from the spec.";
    await ride(whole, "in", 1.5, 0, 0.543);
    await pause(0.7);
    await ride(whole, "in", 1, 0.543, 0.85);
    await signal(0, "The tests are written. A person has to approve them.");
    drop(whole);
    say.textContent = "Three functions are being built side by side.";
    const [a, b, c] = names.map(train); lead = c;
    const L = (k) => paths[k].getTotalLength(), build = { top: 319 / L("top"), mid: 270 / 750, bot: 319 / L("bot") }, check = { top: 559 / L("top"), mid: 510 / 750, bot: 559 / L("bot") };
    const through = async (car, line, s) => { await ride(car, line, s, 0, build[line]); await pause(0.5); await ride(car, line, 1.2, build[line], check[line]); await pause(0.4); };
    const failing = (async () => {
      await through(c, "bot", 2.1);
      say.textContent = `${names[2]} failed a test. It goes back with the error.`;
      await ride(c, "loop", 2.2);
      await pause(0.5);
      say.textContent = `${names[2]} is on its second try.`;
      await ride(c, "bot", 1.2, build.bot, check.bot);
      await pause(0.4);
    })();
    await Promise.all([through(a, "top", 1.7), through(b, "mid", 1.5), failing]);
    say.textContent = "All three passed.";
    await Promise.all([[a, "top"], [b, "mid"], [c, "bot"]].map(([car, line]) => ride(car, line, 1.5, check[line], 0.93)));
    [a, b, c].forEach(drop);
    const done = train("3 functions"); lead = done;
    ride(done, "out", 0.01, 0, 0.0001);
    done.g.setAttribute("transform", "translate(1075 200)"); done.x = 1075;
    await signal(1, "Every test passed. A person reads the code.");
    await ride(done, "mid", 0.5, 0.9, 1, "power1.in");
    await ride(done, "out", 1, 0, 0.36, "power1.out");
    await signal(2, "Packaged. Only a person can release it.");
    say.textContent = "Released.";
    await ride(done, "out", 1.1, 0.36, 1, "power1.in");
    drop(done);
  }
  // On narrow screens the map is wider than the page, so the view follows the train.
  gsap.ticker.add(() => {
    if (!lead || !visible) return;
    const extra = svg.clientWidth - board.clientWidth;
    if (extra <= 0) { if (camera) { camera = 0; svg.style.transform = ""; } return; }
    const goal = Math.min(extra, Math.max(0, (lead.x / 1600) * svg.clientWidth - board.clientWidth / 2));
    camera += (goal - camera) * 0.05;
    svg.style.transform = `translateX(${-camera}px)`;
  });
  new IntersectionObserver(([e]) => { visible = e.isIntersecting; }).observe(board);
  layer.replaceChildren();
  (async () => {
    const jobs = [["line_total", "slugify", "invoice_total"], ["shipping", "parse_date", "tax_band"]];
    for (let i = 0; ; i++) {
      while (!visible || document.hidden) await new Promise((r) => setTimeout(r, 400));
      await job(jobs[i % jobs.length]);
      await pause(0.8);
    }
  })();
}

// ---- plant a bug: a faithful copy of line_total, run against its six real tests
const bench = $("[data-bench]");
if (bench) {
  const rows = $$("[data-tests] li", bench), keys = $$("[data-bug]", bench), verdict = $("[data-verdict]", bench);
  const cases = [[2, 10.5, "21.0"], [0, 10.5, "0.0"], [-1, 10.5, "ValueError"], [2, -5.5, "ValueError"], [3, 3.333, "10.0"], [4, 0.99, "3.96"]];
  const original = Object.fromEntries(keys.map((k) => [k.dataset.bug, k.textContent]));
  const show = (n) => { const s = String(Number(n.toFixed(4))); return s.includes(".") ? s : `${s}.0`; };
  function run(bug, q, p) {
    if ((bug === "q" ? q <= 0 : q < 0) || (bug === "p" ? p <= 0 : p < 0)) return "ValueError";
    const scale = bug === "r" ? 1000 : 100;
    return show(Math.round((bug === "m" ? q + p : q * p) * scale) / scale);
  }
  keys.forEach((key) => key.addEventListener("click", () => {
    const on = key.getAttribute("aria-pressed") !== "true", bug = on ? key.dataset.bug : null;
    keys.forEach((k) => { const me = on && k === key; k.setAttribute("aria-pressed", String(me)); k.textContent = me ? k.dataset.on : original[k.dataset.bug]; });
    let caught = 0;
    rows.forEach((row, i) => {
      const [q, p, want] = cases[i], got = run(bug, q, p), ok = got === want, b = $("b", row);
      caught += !ok; b.className = ok ? "ok" : "no"; b.textContent = ok ? got : `${got}, not ${want}`;
      if (!ok && !calm) gsap.fromTo(row, { x: -10 }, { x: 0, duration: 0.3 });
    });
    verdict.textContent = !on ? "All six tests pass. Press a yellow key to plant a bug."
      : caught ? `Caught. ${caught} of 6 tests failed.` : "This one got away. No test uses a price of exactly 0, so nobody noticed. A reviewer sees this gap and can add the test.";
  }));
}

// ---- credit estimate
const calc = $("[data-calc]");
if (calc) {
  const value = (k) => Number($(`[data-in="${k}"]`, calc).value), now = { v: 45 };
  const update = () => {
    const n = value("n"), t = value("t"), used = n * (5 + 5 * t), held = n * 60;
    $('[data-out="n"]', calc).textContent = n; $('[data-out="t"]', calc).textContent = t;
    $("[data-rest]", calc).textContent = `of ${held} set aside. ${held - used} come back.`;
    gsap.to(now, { v: used, duration: calm ? 0 : 0.4, overwrite: true, onUpdate: () => { $("[data-sum]", calc).textContent = Math.round(now.v); } });
  };
  calc.addEventListener("input", update); update();
}

// ---- docs contents
const toc = $("[data-toc]");
if (toc) $$("a", toc).forEach((a) => {
  const mark = () => $$("a", toc).forEach((x) => x.classList.toggle("on", x === a));
  ScrollTrigger.create({ trigger: a.hash, start: "top 30%", onEnter: mark, onLeaveBack: () => { const p = a.previousElementSibling; if (p) $$("a", toc).forEach((x) => x.classList.toggle("on", x === p)); } });
});

// ---- forms
function form(el, send) {
  el?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const button = $("button", el), note = $('[role="status"]', el);
    button.disabled = true; note.textContent = "";
    try { note.textContent = (await send(Object.fromEntries(new FormData(el)))) || ""; }
    catch (err) { note.textContent = err instanceof TypeError ? "The server can't be reached. Your text is still here, so try again shortly." : err.message; }
    button.disabled = false;
  });
}
async function answer(res) {
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Please check the form and try again.");
  return data;
}
const ask = $("[data-enquiry]");
form(ask, async (data) => {
  await answer(await fetch("/api/enquiries", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) }));
  ask.reset();
  return "Sent. We'll reply by email.";
});
form($("[data-login]"), async ({ key }) => {
  await answer(await fetch("/api/me", { headers: { Authorization: `Bearer ${key.trim()}` } }));
  sessionStorage.setItem("taskmesh-key", key.trim());
  location.href = "/app";
});
