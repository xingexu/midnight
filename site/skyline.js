// Toronto skyline photograph from https://images.unsplash.com/photo-1507992781348-310259076fe0
// Sample the covered area at one luminance value per character cell.
const skyline = new Image();
const scene = document.querySelector("#skyline");
const samples = document.createElement("canvas");
const palette = "  ..,:;~+!i=xvXoO%#@";

function drawSkyline() {
  const width = scene.clientWidth;
  const height = scene.clientHeight;
  if (!width || !height || !skyline.naturalWidth) return;

  const size = Math.min(12, Math.max(7, width / 185));
  const pitch = size * .61;
  const cols = samples.width = Math.ceil(width / pitch);
  const rows = samples.height = Math.ceil(height / size);
  // Keep the CN Tower (44.5% across the photo) clear of the wordmark.
  const horizon = height * .78;
  const photoWidth = Math.max(width, Math.min(height * 3.6, Math.max(width * 1.45, height * 2.05)));
  const photoHeight = photoWidth * skyline.height / skyline.width;
  const towerX = width * (width < 600 ? .105 : .2);
  const left = Math.max(width - photoWidth, towerX - photoWidth * .445);
  const top = horizon - photoHeight * .508;
  const sample = samples.getContext("2d", {willReadFrequently: true});
  sample.imageSmoothingQuality = "high";
  sample.drawImage(skyline, left / pitch, top / size, photoWidth / pitch, photoHeight / size);
  const pixels = sample.getImageData(0, 0, cols, rows).data;

  const ratio = Math.min(devicePixelRatio, 2);
  scene.width = width * ratio;
  scene.height = height * ratio;
  const ctx = scene.getContext("2d");
  ctx.scale(ratio, ratio);
  ctx.globalAlpha = .56;
  ctx.drawImage(skyline, left, top, photoWidth, photoHeight);
  ctx.globalCompositeOperation = "screen";
  ctx.font = size + "px monospace";
  ctx.textBaseline = "top";
  ctx.fillStyle = "white";
  const letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ";
  const lights = [];
  for (let y = 0; y < rows; y++) {
    for (let x = 0; x < cols; x++) {
      const i = 4 * (y * cols + x);
      const value = pixels[i];
      const photoX = (x * pitch - left) / photoWidth;
      const photoY = (y * size - top) / photoHeight;
      // The tower extends above the dark roofline into equally dark clouds.
      const tower = Math.abs(photoX - .445) < .007 && photoY > .29;
      if (value < 19 && photoY < .508 && (photoY > .36 || tower)) {
        // Stable letter patterns give each facade rows of lit windows.
        const seed = Math.floor(Math.abs(Math.sin(x * 113 + y * 79)) * 10000);
        ctx.globalAlpha = tower ? .46 : .13 + (seed % 7) * .043;
        ctx.fillText(letters[seed % letters.length], x * pitch, y * size);
        continue;
      }
      const intensity = Math.min(1, Math.max(0, (value - 6) / 150));
      const glyph = palette[Math.floor(Math.sqrt(intensity) * (palette.length - 1))];
      if (glyph === " ") continue;
      ctx.globalAlpha = .22 + .65 * intensity;
      ctx.fillText(glyph, x * pitch, y * size);
      if (Math.abs(y * size - horizon) < size && intensity > .12) {
        lights.push(x * pitch);
      }
    }
  }
  const stride = Math.max(1, Math.ceil(lights.length / 90));
  setupRain(width, height, horizon, lights.filter((_, index) => index % stride === 0));
}

const weather = document.querySelector("#weather");
const motion = document.querySelector("#motion");
const still = matchMedia("(prefers-reduced-motion: reduce)");
let frame;
let resume;
let paused = false;
let pointer;

document.addEventListener("pointermove", event => {
  if (event.pointerType === "mouse") pointer = {x: event.pageX, y: event.pageY};
});
document.documentElement.addEventListener("pointerleave", () => pointer = null);

function setupRain(width, height, horizon, lights) {
  cancelAnimationFrame(frame);
  motion.hidden = still.matches;
  weather.width = width;
  weather.height = height;
  const ctx = weather.getContext("2d");
  const drops = Array.from({length: Math.min(260, width * height / 5000)}, () => ({
    x: Math.random() * width,
    y: Math.random() * height,
    depth: Math.random()
  }));
  let previous;
  let time = 0;
  function paint(now) {
    if (!still.matches && !paused) frame = requestAnimationFrame(paint);
    if (previous !== undefined) {
      const elapsed = now - previous;
      if (elapsed < 33) return;
      time += Math.min(70, elapsed);
    }
    previous = now;
    ctx.clearRect(0, 0, width, height);
    ctx.font = "10px monospace";
    ctx.fillStyle = "white";
    for (const x of lights) {
      for (let row = 0; row < 14; row++) {
        const y = horizon + height * row * .014;
        const ripple = Math.sin(time * .002 + row * 13 + x);
        ctx.globalAlpha = (.33 + ripple * .18) * (1 - row / 14);
        ctx.fillText(row % 2 ? "~" : "-", x + ripple * (row + 3), y);
      }
    }
    for (const drop of drops) {
      const y = (drop.y + time * (.12 + .26 * drop.depth)) % height;
      const x = (drop.x + width - y * .09) % width;
      ctx.globalAlpha = .18 + .48 * drop.depth;
      ctx.fillText(drop.depth > .75 ? "/" : "·", x, y);
    }
    if (pointer && !still.matches && !paused) {
      const {x, y} = pointer;
      const halo = ctx.createRadialGradient(x, y, 0, x, y, 145);
      halo.addColorStop(0, "#ffffff44");
      halo.addColorStop(1, "#ffffff00");
      ctx.globalAlpha = 1;
      ctx.fillStyle = halo;
      ctx.fillRect(x - 145, y - 145, 290, 290);
    }
  }
  resume = () => {
    previous = undefined;
    paint(performance.now());
  };
  resume();
}

motion.onclick = () => {
  paused = !paused;
  motion.textContent = paused ? "Resume rain" : "Pause rain";
  if (paused) cancelAnimationFrame(frame);
  else resume();
};
still.onchange = drawSkyline;

skyline.onload = () => {
  new ResizeObserver(drawSkyline).observe(scene);
};
skyline.src = "toronto.webp";
