// Page behaviour. Buttons are real forms, so the server stays in charge.
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const root = document.documentElement;
const buzz = (pattern) => navigator.userActivation?.hasBeenActive && navigator.vibrate?.(pattern);

// --- Movement: follows the device until the person chooses for themselves --------

const deviceCalm = matchMedia("(prefers-reduced-motion: reduce)");
const isCalm = () => root.classList.contains("calm");

function setMotion() {
  const choice = localStorage.getItem("motion") || "auto"; // "on", "off" or "auto"
  root.classList.toggle("calm", choice === "auto" ? deviceCalm.matches : choice === "off");
  $$("[data-motion]").forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.motion === choice)));
  const ask = $("[data-ask-motion]"); // many computers have this switched off without the person knowing
  if (ask) ask.hidden = Boolean(localStorage.getItem("motion")) || !deviceCalm.matches;
}

document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-motion]");
  if (!button) return;
  localStorage.setItem("motion", button.dataset.motion);
  setMotion();
});
deviceCalm.addEventListener("change", setMotion);
setMotion();

// --- Flow: the mouse wheel glides to a stop. Touch and touchpads already do this ----------

let glideTo = 0, gliding = 0;

function scrollsItself(element, down) {
  for (let box = element; box && box !== document.body && box !== root; box = box.parentElement) {
    const room = down ? box.scrollHeight - box.clientHeight - box.scrollTop > 1 : box.scrollTop > 0;
    if (room && /auto|scroll/.test(getComputedStyle(box).overflowY)) return true;
  }
  return false;
}

addEventListener("wheel", (event) => {
  const lines = event.deltaMode === 1;
  const isWheel = lines || (Math.abs(event.deltaY) >= 50 && !event.deltaX);
  if (!isWheel || event.ctrlKey || event.shiftKey || event.defaultPrevented || isCalm()) return stopGlide();
  if ($("[popover]:popover-open") || scrollsItself(event.target, event.deltaY > 0)) return stopGlide();
  event.preventDefault();
  const step = event.deltaY * (lines ? 36 : 1);
  const end = root.scrollHeight - innerHeight;
  glideTo = Math.max(0, Math.min(end, (gliding ? glideTo : scrollY) + step));
  if (!gliding) glide(performance.now(), scrollY);
}, { passive: false });

function glide(before, place) {
  gliding = requestAnimationFrame((now) => {
    // The same feel at 60 and 144 frames a second.
    const next = place + (glideTo - place) * (1 - Math.exp(-(now - before) / 110));
    const done = Math.abs(glideTo - next) < 0.5;
    scrollTo({ top: done ? glideTo : next, behavior: "instant" });
    if (done) gliding = 0;
    else glide(now, next);
  });
}

function stopGlide() {
  cancelAnimationFrame(gliding);
  gliding = 0;
}
["keydown", "pointerdown", "touchstart"].forEach((name) => addEventListener(name, stopGlide, { passive: true }));

// Cards below the screen rise in once, the first time the page reaches them.
function riseIn() {
  if (isCalm()) return;
  const seen = new IntersectionObserver((entries) => {
    entries.filter((entry) => entry.isIntersecting).forEach(({ target }, turn) => {
      seen.unobserve(target);
      target.style.setProperty("--turn", Math.min(turn, 6));
      target.classList.replace("waits", "rises");
      target.addEventListener("animationend", (event) => event.target === target && target.classList.remove("rises"));
    });
  }, { rootMargin: "0px 0px -40px" });
  $$("main :is(.card, .tile, .add, .roles a, .things > li)").forEach((card) => {
    if (card.parentElement.closest(".card") || card.getBoundingClientRect().top < innerHeight) return;
    card.classList.add("waits");
    seen.observe(card);
  });
}

// Someone who turned animation off gets plain page changes too.
addEventListener("pageswap", (event) => { if (isCalm()) event.viewTransition?.skipTransition(); });

// --- Sound: short notes made here, so there are no files to load -------------------

let speaker;
const soundOn = () => localStorage.getItem("sound") !== "off";

function play(notes, gap = 0.08, volume = 0.11) {
  if (!soundOn() || document.hidden || !navigator.userActivation?.hasBeenActive) return;
  try {
    speaker ||= new AudioContext();
    speaker.resume();
    notes.forEach((note, i) => {
      const at = speaker.currentTime + 0.01 + i * gap, tone = speaker.createOscillator(), level = speaker.createGain();
      tone.type = "triangle";
      tone.frequency.value = 523.25 * 2 ** (note / 12); // counted in half steps from C
      level.gain.setValueAtTime(0, at);
      level.gain.linearRampToValueAtTime(volume, at + 0.012);
      level.gain.exponentialRampToValueAtTime(0.0001, at + 0.28);
      tone.connect(level).connect(speaker.destination);
      tone.start(at);
      tone.stop(at + 0.3);
    });
  } catch { /* no sound here: everything else still works */ }
}

function setSound() {
  $$("[data-sound]").forEach((button) => button.setAttribute("aria-pressed", String((button.dataset.sound === "on") === soundOn())));
}

document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-sound]");
  if (!button) return;
  localStorage.setItem("sound", button.dataset.sound);
  setSound();
  play([0, 7]);
});
setSound();

document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-copy]");
  if (!button) return;
  const field = document.getElementById(button.dataset.copy), label = $("span", button);
  field.select(); // still helps where copying is not allowed
  try {
    await navigator.clipboard.writeText(field.value);
    label.textContent = "Copied";
    play([4, 9]);
    setTimeout(() => { label.textContent = "Copy"; }, 2000);
  } catch { /* the address is selected, so it can be copied by hand */ }
});

// --- Live forms: send, then swap in the parts of the page that changed ----------

document.addEventListener("submit", async (event) => {
  const form = event.target;
  if (!form.matches("[data-live]") || event.defaultPrevented) return;
  event.preventDefault();
  if (form.dataset.busy) return;
  form.dataset.busy = "1";
  const button = event.submitter;
  const body = new FormData(form, button);
  button?.classList.add("is-busy");
  play([0], 0, 0.05);
  buzz(12);
  const flight = form.dataset.live === "catch" ? throwBall(button || form, form.dataset.color) : null;
  try {
    const [response] = await Promise.all([fetch(form.action, { method: "POST", body }), flight]);
    if (!response.ok) throw new Error(response.status);
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    if (new URL(response.url).pathname !== location.pathname) return location.assign(response.url);
    swap(page);
  } catch (error) {
    if (!(error instanceof TypeError)) return location.reload(); // show what the server really has
    delete form.dataset.busy; // no connection, so stay here and let them press again
    button?.classList.remove("is-busy");
    tell("No connection", "Nothing was lost. Try again in a moment.");
  }
});

function swap(page) {
  const before = readScore(), after = readScore(page);
  $$("[popover]:popover-open").forEach((sheet) => sheet.hidePopover());
  const focused = document.activeElement?.closest("[data-region]")?.dataset.region;
  const change = () => {
    $$("[data-region]").forEach((region) => {
      const fresh = $(`[data-region="${region.dataset.region}"]`, page);
      if (fresh) region.replaceWith(document.adoptNode(fresh));
    });
    prepare();
  };
  const celebrate = () => { if (before && after && after.stars > before.stars) win(before, after); };
  swappedAt = Date.now();
  if (document.startViewTransition && !isCalm()) document.startViewTransition(change).updateCallbackDone.then(celebrate);
  else { change(); celebrate(); }
  if (focused) setTimeout(() => $(`[data-region="${focused}"] :is(h1, h2)`)?.focus({ preventScroll: true }), 50);
}

// --- A catch: a quick win on top, while the next step is already waiting underneath ------

let swappedAt = 0, winTimer;

function readScore(page = document) {
  const box = $("[data-region=score]", page);
  if (!box) return null;
  const { stars, level, trick, share, goal } = box.dataset;
  const jar = $(".jar", page);
  return {
    stars: Number(stars), level: Number(level), trick, share: Number(share), goal: Number(goal),
    caught: Number(jar?.dataset.caught || 0), total: Number(jar?.dataset.totalToday || 0),
  };
}

function praise({ caught, total }, isWork) {
  if (!isWork) return "Nice one!";
  if (caught === total) return "Last one landed!";
  if (caught === Math.ceil(total / 2) && total > 3) return "Halfway there!";
  return ["", "Caught it!", "Two down!", "Hat trick!"][caught] || ["Clean catch!", "Smooth hands!", "Still going!"][caught % 3];
}

function tell(title, text) {
  const box = $("[data-win]");
  box.replaceChildren(...[["strong", title], ["small", text]].map(([tag, words]) => Object.assign(document.createElement(tag), { textContent: words })));
  box.className = "win is-note is-open";
  clearTimeout(winTimer);
  winTimer = setTimeout(() => box.classList.remove("is-open"), 4000);
}

function win(before, after) {
  const box = $("[data-win]"), learned = after.level > before.level;
  const isWork = after.caught > before.caught, lastOne = isWork && after.caught === after.total;
  const title = learned ? `New trick: ${after.trick}` : praise(after, isWork);
  const left = after.goal ? `${after.goal - after.stars} stars to the next trick` : "Every trick learned";
  box.replaceChildren(...[
    ["span", "gain", `+${after.stars - before.stars}`],
    ["strong", "", title],
    ["small", "", learned ? "Dollop just learned it for you" : left],
  ].map(([tag, name, text]) => Object.assign(document.createElement(tag), { className: name, textContent: text })));
  const bar = Object.assign(document.createElement("div"), { className: "tube", innerHTML: "<i></i>" });
  bar.firstChild.style.setProperty("--level", learned ? 0 : before.share);
  box.append(bar);
  box.classList.remove("is-note");
  box.classList.toggle("is-big", learned);
  box.classList.add("is-open");
  requestAnimationFrame(() => requestAnimationFrame(() => bar.firstChild.style.setProperty("--level", after.share)));
  clearTimeout(winTimer);
  winTimer = setTimeout(() => box.classList.remove("is-open"), learned ? 5200 : 3000);

  // The tune climbs a little with every catch of the day.
  const lift = Math.min(after.caught, 7);
  play(learned || lastOne ? [0, 4, 7, 12, 16, 19] : isWork ? [lift, lift + 4, lift + 7] : [7, 12]);
  buzz([14, 40, 24]);
  countUp($("[data-count]"), before.stars, after.stars);
  cheer();
  if (learned || lastOne) party();
}

function countUp(label, from, to) {
  if (!label || isCalm()) return;
  const start = performance.now();
  const frame = (time) => {
    const done = Math.min(1, Math.max(0, time - start) / 700);
    label.textContent = Math.round(from + (to - from) * done);
    if (done < 1 && label.isConnected) requestAnimationFrame(frame);
  };
  label.textContent = from;
  requestAnimationFrame(frame);
  label.closest(".stars").animate([{ scale: 1 }, { scale: 1.22 }, { scale: 1 }], { duration: 420, delay: 250 });
}

// Enter presses the big button, so a whole day needs only one key.
document.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.repeat || event.defaultPrevented || Date.now() - swappedAt < 900) return;
  if (event.target.closest?.("a, button, input, select, textarea, summary, [popover]") || $("[popover]:popover-open")) return;
  $$(".step .go").find((button) => button.checkVisibility() && !button.closest("[popover]"))?.click();
});

function cheer() {
  if (!isCalm()) $("[data-scene] .dollop, [data-cast] .dollop")?.animate([{ translate: "0" }, { translate: "0 -26px" }, { translate: "0" }], { duration: 420, iterations: 2, easing: "ease-out" });
}

// A finished block becomes a ball that flies to the day's trail.
function throwBall(from, color) {
  const jar = $("[data-jar]") || $(".score .stars");
  if (!jar || isCalm()) return null;
  const a = from.getBoundingClientRect(), b = jar.getBoundingClientRect();
  const dot = document.createElement("i");
  dot.className = "flying-ball";
  dot.style.setProperty("--role", color || "#ffc93c");
  document.body.append(dot);
  const [x1, y1] = [a.left + a.width / 2, a.top], [x2, y2] = [b.left + b.width / 2, b.top + b.height / 2];
  const peak = Math.min(y1, y2) - 90;
  const path = Array.from({ length: 13 }, (_, i) => {
    const t = i / 12;
    const x = x1 + (x2 - x1) * t;
    const y = (1 - t) ** 2 * y1 + 2 * t * (1 - t) * peak + t * t * y2;
    return { transform: `translate(${x}px, ${y}px) scale(${1.2 - t * 0.5})` };
  });
  return dot.animate(path, { duration: 480, easing: "ease-in" }).finished.then(() => {
    dot.remove();
    jar.animate([{ transform: "none" }, { transform: "scale(1.35)" }, { transform: "none" }], 260);
  });
}

// Only for rare moments: a finished day or a brand new week.
function party() {
  if (isCalm()) return;
  const colors = ["#ffc93c", "#ff6b4f", "#4a83ff", "#2fd39a", "#ff62a5"];
  for (let i = 0; i < 24; i++) {
    const bit = document.createElement("i");
    bit.className = "flying-ball";
    bit.style.setProperty("--role", colors[i % colors.length]);
    document.body.append(bit);
    const x = innerWidth / 2, y = innerHeight * 0.45, angle = Math.random() * Math.PI * 2, far = 120 + Math.random() * 320;
    const size = 0.25 + Math.random() * 0.5;
    bit.animate([
      { transform: `translate(${x}px, ${y}px) scale(${size})` },
      { transform: `translate(${x + Math.cos(angle) * far}px, ${y + Math.sin(angle) * far - 120}px) scale(${size})`, offset: 0.45 },
      { transform: `translate(${x + Math.cos(angle) * far * 1.2}px, ${innerHeight + 60}px) scale(${size})` },
    ], { duration: 1300 + Math.random() * 700, easing: "cubic-bezier(.2,.7,.6,1)" }).finished.then(() => bit.remove());
  }
}

// --- The guide: counts down, then moves on by itself ---------------------------------

const pad = (number) => String(number).padStart(2, "0");
const pageTitle = document.title;
let clock, checkedAt = Date.now();

function startClock() {
  clearInterval(clock);
  const step = $("[data-guide] [data-step]");
  if (!step) return;
  const reminder = $("[data-remind]", step);
  if (reminder) reminder.hidden = !("Notification" in window) || Notification.permission !== "default";
  const ends = Date.now() + Number(step.dataset.seconds) * 1000;
  clock = setInterval(() => tick(step, ends), 1000);
  tick(step, ends);
}

function tick(step, ends) {
  const left = Math.max(0, Math.ceil((ends - Date.now()) / 1000));
  const box = $(".clock", step);
  const hours = Math.floor(left / 3600);
  const text = hours ? `${hours}h ${pad(Math.floor(left / 60) % 60)}m` : `${Math.floor(left / 60)}:${pad(left % 60)}`;
  const label = $("[data-left]", step);
  if (label) label.textContent = text;
  document.title = label && left ? `${text} · ${$("h1", step).textContent}` : pageTitle;
  if (box) {
    $(".meter i", box).style.setProperty("--left", Math.min(1, left / Number(box.dataset.total)));
    $("[data-clock-text]", box).textContent = cheerOn(left, Number(box.dataset.total));
    if (!left && !step.classList.contains("is-over")) {
      step.classList.add("is-over");
      call("Time's up", `Did you finish “${$("h1", step).textContent}”?`);
    }
  }
  // Work in progress waits for an answer. Everything else moves on, and late work is moved.
  const stale = Date.now() - checkedAt > 5 * 60000;
  if ((!left && !box) || (stale && !document.hidden)) moveOn();
}

function cheerOn(left, total) {
  if (!left) return "Time's up. Did you finish?";
  if (left <= 120) return "Nearly there!";
  if (left <= total / 4) return "Last stretch. You've got this.";
  if (left <= total / 2) return "Past halfway. Keep going.";
  return "Only this. I've got the rest.";
}

async function moveOn() {
  if (Date.now() - checkedAt < 20000 || $("[popover]:popover-open")) return;
  checkedAt = Date.now();
  const before = $("[data-step]")?.dataset.step;
  try {
    const response = await fetch(location.pathname);
    if (!response.ok || new URL(response.url).pathname !== location.pathname) return;
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    const next = $("[data-step]", page);
    swap(page);
    if (next && next.dataset.step !== before) call($("h1", next).textContent, $(".lead", next)?.textContent || "");
  } catch { /* offline: try again on the next tick */ }
}

// A buzz, and a notification if the person asked for them and is on another tab.
function call(title, body) {
  buzz([60, 60, 60]);
  if (document.hidden && "Notification" in window && Notification.permission === "granted") {
    const note = new Notification(title, { body, icon: "/static/icon.svg", tag: "juggle" });
    note.onclick = () => { window.focus(); note.close(); };
  }
}

document.addEventListener("visibilitychange", () => { if (!document.hidden && $("[data-guide]")) moveOn(); });

// A routine shows one small step at a time.
function startWalk() {
  const list = $("[data-walk]");
  if (!list || list.dataset.ready) return;
  list.dataset.ready = "1";
  const items = $$("li", list), next = $("[data-walk-next]"), end = $("[data-walk-end]");
  let at = 0;
  const show = () => {
    items.forEach((item, i) => { item.hidden = i !== at; });
    next.hidden = at === items.length - 1;
    end.hidden = !next.hidden;
  };
  next.addEventListener("click", () => { at += 1; show(); play([at * 2, at * 2 + 5], 0.06, 0.08); buzz(12); });
  show();
}

document.addEventListener("click", async (event) => {
  if (event.target.closest("[data-remind]")) {
    await Notification.requestPermission();
    startClock();
  }
  if (event.target.closest("[data-scene], [data-cast]")) { cheer(); play([12, 7], 0.06, 0.06); }

  // Steppers: big minus and plus instead of typing
  const nudge = event.target.closest("[data-nudge]");
  if (nudge) {
    const input = $("input", nudge.parentElement);
    const low = input.min === "" ? -Infinity : Number(input.min), high = input.max === "" ? Infinity : Number(input.max);
    const step = Number(input.dataset.step || 1) * Number(nudge.dataset.nudge);
    input.value = Math.max(low, Math.min(high, (Number(input.value) || 0) + step));
    input.dispatchEvent(new Event("input", { bubbles: true }));
  }

  // Ready-made answers fill in a text box
  const phrase = event.target.closest("[data-phrase]");
  if (phrase) {
    const box = document.getElementById(phrase.dataset.for);
    box.value = box.tagName === "TEXTAREA" && box.value.trim() ? `${box.value.trim()} ${phrase.dataset.phrase}.` : phrase.dataset.phrase;
    $$(`[data-for="${phrase.dataset.for}"]`).forEach((item) => item.setAttribute("aria-pressed", String(item === phrase)));
  }

  // "How much time did you lose?" fills both time fields
  const lost = event.target.closest("[data-lost]");
  if (lost) {
    const now = Number(lost.parentElement.dataset.now);
    const clock = (minute) => `${String(Math.floor(minute / 60)).padStart(2, "0")}:${String(minute % 60).padStart(2, "0")}`;
    const minutes = Number(lost.dataset.lost);
    $("#start_time").value = minutes ? clock(now) : "";
    $("#end_time").value = minutes ? clock(Math.min(now + minutes, 1439)) : "";
    $$("[data-lost]").forEach((item) => item.setAttribute("aria-pressed", String(item === lost)));
  }
});

// --- Dollop's world: colour, hat and balls follow the roles ---------------------------

function showWorld(roles) { // [[color, icon], ...], the last one is the role in use
  const world = $("[data-world]"), scene = $("[data-scene]");
  if (!world) return;
  const [color, hat] = roles.at(-1) || ["#3f8ae0", "none"];
  world.style.setProperty("--role", color);
  const old = $(".hat", scene), href = `${old.getAttribute("href").split("#")[0]}#${hat}`;
  if (old.getAttribute("href") !== href) {
    const fresh = old.cloneNode(); // a new element plays the "hat drops on" animation
    fresh.setAttribute("href", href);
    old.replaceWith(fresh);
  }
  const shown = roles.slice(0, 6);
  $(".orbit", scene).replaceChildren(...shown.map(([tint, icon], i) => {
    const ball = document.createElement("i");
    ball.style.cssText = `--role: ${tint}; --i: ${i}; --n: ${shown.length}`;
    ball.innerHTML = `<svg class="icon"><use href="${scene.dataset.icons}#${icon}"/></svg>`;
    return ball;
  }));
}

// Dollop looks at the pointer.
document.addEventListener("pointermove", (event) => {
  const eyes = $("[data-scene] .eyes, [data-cast] .eyes");
  if (!eyes || isCalm()) return;
  const box = eyes.getBoundingClientRect();
  const x = event.clientX - box.left - box.width / 2, y = event.clientY - box.top;
  const far = Math.max(Math.hypot(x, y), 60);
  eyes.style.setProperty("--look-x", `${(x / far) * 5}px`);
  eyes.style.setProperty("--look-y", `${(y / far) * 4}px`);
}, { passive: true });

// The trail opens at the stop for right now.
function findPlace() {
  const trail = $(".trail"), here = $(".is-here", trail || undefined);
  if (trail && here) trail.scrollLeft = here.offsetLeft - (trail.clientWidth - here.clientWidth) / 2;
}

let tapped = []; // role boxes in the order they were tapped

function countRoles() {
  const picker = $("[data-picker]");
  if (!picker) return;
  const picked = $$("input:checked", picker);
  tapped = [...tapped.filter((box) => box.checked), ...picked.filter((box) => !tapped.includes(box))];
  showWorld([...JSON.parse(picker.dataset.picker || "[]"), ...tapped.map((box) => [box.dataset.color, box.dataset.icon])]);
  const total = $("[data-total]");
  if (!total) return;
  const free = Number(total.dataset.total);
  const hours = picked.reduce((sum, box) => sum + Number(box.dataset.hours), 0);
  total.classList.toggle("is-over", hours > free);
  $("[data-level]", total).style.setProperty("--level", Math.min(hours / free, 1));
  $("[data-verdict]", total).textContent = !picked.length ? "Pick one or more"
    : hours > free ? `${hours - free} hours too many` : `${hours} of ${free} free hours used`;
}

document.addEventListener("change", (event) => {
  if (event.target.closest("[data-picker]")) {
    countRoles();
    if (event.target.checked) { buzz(10); play([tapped.length * 2], 0, 0.08); }
  }
  if (event.target.closest("[data-auto]")) event.target.form.requestSubmit();
});

// --- Setup questions: one at a time -------------------------------------------------------

function startQuiz() {
  const quiz = $("[data-quiz]");
  if (!quiz || quiz.dataset.ready) return;
  quiz.dataset.ready = "1";
  const cards = $$("[data-question]", quiz).filter((card) => {
    card.hidden = Boolean($("[data-known]", card)); // the browser already answered it
    return !card.hidden;
  });
  const [back, next] = [$("[data-back]", quiz), $("[data-next]", quiz)];
  let at = Math.max(0, cards.findIndex((card) => $(".error", card)));
  const show = (move = 0) => {
    at += move;
    cards.forEach((card, i) => { card.hidden = i !== at; });
    back.hidden = at === 0;
    next.hidden = at === cards.length - 1;
    $("[data-build]", quiz).classList.toggle("go", at === cards.length - 1);
    $("[data-build]", quiz).textContent = at === cards.length - 1 ? "I'm ready" : "Guess the rest for me";
    $("[data-road]", quiz).style.setProperty("--done", at / Math.max(1, cards.length - 1));
    $("[data-road]", quiz).setAttribute("aria-valuenow", at + 1);
    const roles = cards.slice(0, at + 1).filter((card) => card.dataset.color);
    const seen = new Map(roles.map((card) => [card.dataset.color, card.dataset.icon]));
    showWorld([...seen]); // one more ball for each role
    if (move) $("legend, label", cards[at])?.scrollIntoView({ block: "nearest" });
  };
  const forward = () => {
    const wrong = $$("input, select", cards[at]).find((field) => !field.checkValidity());
    if (wrong) return wrong.reportValidity();
    if (at < cards.length - 1) { show(1); play([Math.min(at, 12), Math.min(at, 12) + 4], 0.06, 0.07); }
  };
  next.addEventListener("click", forward);
  back.addEventListener("click", () => show(-1));
  quiz.addEventListener("click", (event) => {
    // A tap on an answer moves on. Arrow keys only choose, so keyboards keep control.
    if (event.target.matches("input[type=radio]") && event.detail) setTimeout(forward, 260);
  });
  quiz.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && event.target.matches("input") && at < cards.length - 1) {
      event.preventDefault();
      forward();
    }
  });
  quiz.classList.add("is-quiz");
  show();
}

// --- Week on a phone: one day at a time ---------------------------------------------------

document.addEventListener("click", (event) => {
  const tab = event.target.closest("[data-day-tab]");
  if (!tab) return;
  $$("[data-day-tab]").forEach((item) => item.setAttribute("aria-pressed", String(item === tab)));
  $$(".day").forEach((day) => day.classList.toggle("is-open", day.id === tab.dataset.dayTab));
});

// --- Writing desk: a live preview, a length ring and three friendly checks ----------------

const words = $("[data-words]");
if (words) {
  const limit = Number(words.dataset.limit), ring = $("[data-ring]"), saved = words.value;
  const lines = () => words.value.split("\n").map((line) => line.trim()).filter(Boolean);
  const show = () => {
    const used = [...words.value.trim()].length, all = lines(), last = all.at(-1) || "";
    $("[data-preview]").textContent = words.value.trim();
    ring.style.setProperty("--used", Math.min(1, used / limit));
    ring.classList.toggle("is-over", used > limit);
    ring.setAttribute("aria-label", `${used} of ${limit} characters`);
    $("b", ring).textContent = limit - used;
    const good = {
      first: all.length > 0 && all[0].length <= 80,
      fits: used > 0 && used <= limit,
      last: all.length > 1 && /\?|\b(save|share|send|follow|comment|tell|try|link|reply|join|read|watch|vote)\b/i.test(last),
    };
    Object.entries(good).forEach(([name, ok]) => $(`[data-check="${name}"]`).classList.toggle("is-ok", ok));
  };
  words.addEventListener("input", show);
  document.addEventListener("click", (event) => {
    const chip = event.target.closest("[data-first], [data-last]");
    if (!chip) return;
    const line = chip.textContent, all = words.value.trim(), choices = $$(chip.matches("[data-first]") ? "[data-first]" : "[data-last]").map((other) => other.textContent);
    const rows = all ? all.split("\n") : [], at = chip.matches("[data-first]") ? 0 : rows.length - 1;
    if (choices.includes(rows[at]?.trim())) rows[at] = line; // swap one suggestion for another
    else if (chip.matches("[data-first]")) rows.unshift(line, "");
    else rows.push(...(rows.length ? ["", line] : [line]));
    words.value = rows.join("\n");
    words.focus();
    play([4], 0, 0.06);
    show();
  });
  let leaving = false;
  words.form.addEventListener("submit", () => { leaving = true; });
  addEventListener("beforeunload", (event) => { if (!leaving && words.value !== saved) event.preventDefault(); });
  show();
}

// --- Runs on load and after every swap ----------------------------------------------------

function prepare() {
  startClock();
  startWalk();
  findPlace();
  startQuiz();
  countRoles();
}

const local = Intl.DateTimeFormat().resolvedOptions().timeZone;
const timezone = $("select[data-timezone]");
if (timezone && [...timezone.options].some((option) => option.value === local)) {
  if (timezone.value === "UTC") timezone.value = local;
  if (timezone.value === local) timezone.dataset.known = "";
}
$$("[data-device-zone]").forEach((field) => { field.value = local; });
const askZone = $("[data-ask-zone]"); // only there while the clock is still on UTC
if (askZone) {
  $("[data-zone-name]", askZone).textContent = local.split("/").pop().replaceAll("_", " ");
  askZone.hidden = !new Date().getTimezoneOffset() || Boolean(localStorage.getItem("keep-utc"));
  $("[data-keep-zone]", askZone).addEventListener("click", () => {
    localStorage.setItem("keep-utc", "1");
    askZone.hidden = true;
  });
}

// Following the device: the first tap should always change something.
const themeSwitch = $("[data-theme-switch]");
if (themeSwitch && root.dataset.theme === "auto" && matchMedia("(prefers-color-scheme: dark)").matches) {
  themeSwitch.value = "light";
  const picture = $("use", themeSwitch);
  picture.setAttribute("href", picture.getAttribute("href").replace("#moon", "#sun"));
}

root.classList.add("js");
prepare();
riseIn();
if ($("[data-party]")) party();
