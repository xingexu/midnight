// Night street photograph from https://images.unsplash.com/photo-1519608487953-e999c86e7455
// Sample the covered area at one luminance value per character cell.
const street = new Image();
const scene = document.querySelector("#street");
const samples = document.createElement("canvas");
const palette = "  ..,:;~+!i=xvXoO%#@";

function drawStreet() {
  const width = scene.clientWidth;
  const height = scene.clientHeight;
  if (!width || !height || !street.naturalWidth) return;

  const size = Math.min(15, Math.max(8, width / 150));
  const pitch = size * .61;
  const cols = samples.width = Math.ceil(width / pitch);
  const rows = samples.height = Math.ceil(height / size);
  const scale = Math.max(width / street.width, height / street.height);
  const cropWidth = width / scale;
  const cropHeight = height / scale;
  const sample = samples.getContext("2d", {willReadFrequently: true});
  sample.imageSmoothingQuality = "high";
  sample.drawImage(street, (street.width - cropWidth) / 2, (street.height - cropHeight) / 2,
    cropWidth, cropHeight, 0, 0, cols, rows);
  const pixels = sample.getImageData(0, 0, cols, rows).data;

  const ratio = Math.min(devicePixelRatio, 2);
  scene.width = width * ratio;
  scene.height = height * ratio;
  const ctx = scene.getContext("2d");
  ctx.scale(ratio, ratio);
  ctx.font = size + "px monospace";
  ctx.textBaseline = "top";
  const light = ctx.createLinearGradient(0, 0, width, 0);
  light.addColorStop(0, "#ff7489");
  light.addColorStop(.48, "#d4bfff");
  light.addColorStop(1, "#68caff");
  ctx.fillStyle = light;
  for (let y = 0; y < rows; y++) {
    for (let x = 0; x < cols; x++) {
      const i = 4 * (y * cols + x);
      const value = .3 * pixels[i] + .5 * pixels[i + 1] + .2 * pixels[i + 2];
      const intensity = Math.min(1, Math.max(0, (value - 16) / 75));
      const glyph = palette[Math.floor(Math.sqrt(intensity) * (palette.length - 1))];
      if (glyph === " ") continue;
      ctx.globalAlpha = .26 + .74 * intensity;
      ctx.fillText(glyph, x * pitch, y * size);
    }
  }
}

street.onload = () => {
  drawStreet();
  new ResizeObserver(drawStreet).observe(scene);
};
street.src = "street.webp";
