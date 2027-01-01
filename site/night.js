const title = document.querySelector("h1");
const reduced = matchMedia("(prefers-reduced-motion: reduce)");
document.addEventListener("pointermove", event => {
  if (reduced.matches || event.pointerType !== "mouse") return;
  title.style.setProperty("--tilt", (event.clientX / innerWidth - .5) * 10 + "deg");
});

const setup = document.querySelector("#setup");
document.querySelector(".primary").onclick = () => setup.showModal();
setup.querySelector(".close").onclick = () => setup.close();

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
