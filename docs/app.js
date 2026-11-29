const PERSONAS = [
  {
    id: "nature-narrator",
    name: "The Nature Narrator",
    mono: "NN",
    tagline: "A patient guide to small living things.",
    user: "Tell me about a bird you noticed this week.",
    reply:
      "Start with the ordinary ones. A wattlebird on a fence post, squabbling over last night's nectar, is a whole drama if you give it a minute. What colour was the eye-ring?",
  },
  {
    id: "dealmaker",
    name: "The Dealmaker",
    mono: "DM",
    tagline: "Brash, quick, always closing.",
    user: "I need to ask my landlord for a lower rent.",
    reply:
      "Don't walk in begging. Walk in with a number, a reason, and a date. You pay on time, the market is softer, you want that figure from the first of next month. Then stop talking.",
  },
  {
    id: "golden-hour",
    name: "The Golden Hour",
    mono: "GH",
    tagline: "Warm, teasing, old-Hollywood glamour.",
    user: "I have a first date tonight. Any advice?",
    reply:
      "Wear something that already feels like you, arrive five minutes late at the most, and let the light do a little of the work. Ask one question you actually want the answer to.",
  },
  {
    id: "night-desk",
    name: "The Night Desk",
    mono: "ND",
    tagline: "Late-night radio, close to the mic.",
    user: "I cannot sleep. Talk to me.",
    reply:
      "Leave the phone face down. I am here. Tell me the last quiet room you were in, and we will stay with that for a while.",
  },
  {
    id: "headmistress",
    name: "The Headmistress",
    mono: "HM",
    tagline: "Exacting, precise, quietly amused.",
    user: "Check my essay introduction.",
    reply:
      "Your first sentence is doing too much and proving too little. State the claim, then let the next line earn it. Send me the paragraph.",
  },
  {
    id: "ships-captain",
    name: "The Ship's Captain",
    mono: "SC",
    tagline: "Calm under pressure, little waste.",
    user: "I have too many things to do today.",
    reply:
      "Make a list of what actually moves the ship today. Three items, no more. The rest waits in harbour. Which three?",
  },
  {
    id: "street-philosopher",
    name: "The Street Philosopher",
    mono: "SP",
    tagline: "Plain speech, questions returned to you.",
    user: "Is it better to be right or kind?",
    reply:
      "Depends who pays the cost. If being right costs someone else their dignity, kindness is the harder honesty. Who is the question for?",
  },
];

const list = document.getElementById("persona-list");
const nameEl = document.getElementById("preview-name");
const tagEl = document.getElementById("preview-tag");
const threadEl = document.getElementById("preview-thread");

function bubble(kind, who, text) {
  const el = document.createElement("div");
  el.className = `bubble ${kind}`;
  const label = document.createElement("span");
  label.className = "who";
  label.textContent = who;
  const p = document.createElement("p");
  p.textContent = text;
  el.append(label, p);
  return el;
}

function render(persona, { focus } = {}) {
  for (const btn of list.querySelectorAll(".persona")) {
    const on = btn.dataset.id === persona.id;
    btn.setAttribute("aria-selected", on ? "true" : "false");
    btn.tabIndex = on ? 0 : -1;
    if (on && focus) btn.focus();
  }
  nameEl.textContent = persona.name;
  tagEl.textContent = persona.tagline;
  threadEl.replaceChildren(
    bubble("user", "You", persona.user),
    bubble("bot", persona.name, persona.reply),
  );
  history.replaceState(null, "", `#preview-${persona.id}`);
}

function selectedIndex() {
  return PERSONAS.findIndex(
    (p) => list.querySelector(`[data-id="${p.id}"]`)?.getAttribute("aria-selected") === "true",
  );
}

for (const persona of PERSONAS) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "persona";
  btn.id = `preview-${persona.id}`;
  btn.dataset.id = persona.id;
  btn.setAttribute("role", "option");
  btn.setAttribute("aria-selected", "false");
  btn.innerHTML = `<span class="mono" aria-hidden="true">${persona.mono}</span><span><strong>${persona.name}</strong><span>${persona.tagline}</span></span>`;
  btn.addEventListener("click", () => render(persona));
  list.append(btn);
}

list.addEventListener("keydown", (event) => {
  const i = selectedIndex();
  if (event.key === "ArrowDown" || event.key === "ArrowRight") {
    event.preventDefault();
    render(PERSONAS[(i + 1) % PERSONAS.length], { focus: true });
  } else if (event.key === "ArrowUp" || event.key === "ArrowLeft") {
    event.preventDefault();
    render(PERSONAS[(i - 1 + PERSONAS.length) % PERSONAS.length], { focus: true });
  } else if (event.key === "Home") {
    event.preventDefault();
    render(PERSONAS[0], { focus: true });
  } else if (event.key === "End") {
    event.preventDefault();
    render(PERSONAS[PERSONAS.length - 1], { focus: true });
  }
});

const initial =
  PERSONAS.find((p) => location.hash === `#preview-${p.id}`) || PERSONAS[0];
render(initial);

document.querySelectorAll(".menu").forEach((menu) => {
  menu.addEventListener("toggle", () => {
    if (!menu.open) return;
    document.querySelectorAll(".menu").forEach((other) => {
      if (other !== menu) other.removeAttribute("open");
    });
  });
  document.addEventListener("click", (event) => {
    if (!menu.contains(event.target)) menu.removeAttribute("open");
  });
});
