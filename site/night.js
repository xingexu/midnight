const clock = document.querySelector("time");
function tick() {
  clock.textContent = new Date().toLocaleTimeString("en-GB") + " LOCAL";
}
tick();
setInterval(tick, 1000);

const title = document.querySelector("h1");
const reduced = matchMedia("(prefers-reduced-motion: reduce)");
document.addEventListener("pointermove", event => {
  if (reduced.matches || event.pointerType !== "mouse") return;
  title.style.setProperty("--tilt", (event.clientX / innerWidth - .5) * 10 + "deg");
});

for (const button of document.querySelectorAll("[data-open]")) {
  button.onclick = () => document.getElementById(button.dataset.open).showModal();
}
for (const button of document.querySelectorAll(".close")) {
  button.onclick = () => button.closest("dialog").close();
}
for (const button of document.querySelectorAll(".command button")) {
  button.onclick = async () => {
    const code = button.previousElementSibling;
    try {
      await navigator.clipboard.writeText(code.textContent);
      button.textContent = "Copied";
    } catch {
      window.getSelection().selectAllChildren(code);
      button.textContent = "Selected";
    }
    setTimeout(() => button.textContent = "Copy", 2000);
  };
}

const form = document.querySelector("#demo form");
const promptField = document.querySelector("#prompt");
const timeline = document.querySelector("#demo ol");
const replay = document.querySelector("#reset");

function appendStep(text) {
  const item = document.createElement("li");
  item.textContent = text;
  timeline.append(item);
}

function startDemo() {
  timeline.replaceChildren();
  appendStep("You · Fix the rounding error at checkout.");
  appendStep("Claude · Reading checkout.py");
  appendStep("Claude · Preparing an edit…");
  form.reset();
  form.hidden = false;
  replay.hidden = true;
}

form.onsubmit = event => {
  event.preventDefault();
  const instruction = promptField.value.trim();
  if (!instruction) return promptField.focus();
  timeline.lastChild.textContent = "Interrupted · Edit stopped before writing.";
  appendStep("You · " + instruction);
  appendStep("Claude · Replacement received in the same conversation.");
  form.hidden = true;
  replay.hidden = false;
  replay.focus();
};
replay.onclick = () => {
  startDemo();
  promptField.focus();
};
startDemo();
