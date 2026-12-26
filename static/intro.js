const stage = document.querySelector("#stage");
const canvas = document.querySelector("#scene");
const artwork = document.querySelector(".poster img");
const sections = [...document.querySelectorAll("section")];
const chapters = [...document.querySelectorAll(".chapters a")];
const reduced = matchMedia("(prefers-reduced-motion: reduce)");
const state = { progress: 0 };
let current = -1;
let compact;
let offsets;
let draw;
let resize;
let targetProgress = 0;
let progressFrame = 0;
let lastFrame;

function measure() {
  offsets = sections.map((section) => section.offsetTop);
  updateStory();
  compact = getComputedStyle(stage).getPropertyValue("--compact") === "1";
  if (compact) {
    const copyBottom = sections.map(
      (section) => section.firstElementChild.getBoundingClientRect().bottom,
    );
    const visible = stage.classList.contains("rendered") ? 2 : 3;
    stage.style.top =
      Math.max(...copyBottom.slice(0, visible)) + 22 + "px";
  } else {
    stage.style.top = "";
  }
  resize?.();
}

function updateStory() {
  const part = scrollY < offsets[1] ? 0 : 1;
  const progress = Math.min(
    2,
    Math.max(
      0,
      part +
        (scrollY - offsets[part]) / (offsets[part + 1] - offsets[part]),
    ),
  );
  const index = Math.round(progress);
  if (current !== index) {
    current = index;
    chapters.forEach((link, i) => {
      sections[i].classList.toggle("current", i === current);
      if (i === current) link.setAttribute("aria-current", "step");
      else link.removeAttribute("aria-current");
    });
  }
  targetProgress = progress;
  if (reduced.matches || !draw) {
    cancelAnimationFrame(progressFrame);
    progressFrame = 0;
    state.progress = reduced.matches ? current : progress;
    draw?.();
  } else if (state.progress !== targetProgress && !progressFrame) {
    lastFrame = performance.now();
    progressFrame = requestAnimationFrame(animateProgress);
  }
}

function animateProgress(now) {
  const gap = targetProgress - state.progress;
  if (Math.abs(gap) < 0.001) {
    state.progress = targetProgress;
    progressFrame = 0;
  } else {
    state.progress += gap * (1 - Math.exp(-Math.max(0, now - lastFrame) / 120));
    lastFrame = now;
    progressFrame = requestAnimationFrame(animateProgress);
  }
  draw();
}

measure();
// Start transitions only after the initial chapter is laid out.
document.querySelector("main").classList.add("story-ready");
addEventListener("scroll", updateStory, { passive: true });
new ResizeObserver(measure).observe(canvas);
document.fonts.ready.then(measure);
reduced.addEventListener("change", measure);

// Transparent margins leave room for the glow without a postprocessing pass.
const width = 1440,
  height = 810,
  pad = 92;
const amber = "#f59e0b";

function rounded(ctx, x, y, w, h, radius) {
  ctx.beginPath();
  ctx.roundRect(x, y, w, h, radius);
}

function paintGlass(ctx, edge, glow = false) {
  rounded(ctx, 0, 0, width, height, 58);
  ctx.save();
  ctx.strokeStyle = edge;
  ctx.lineWidth = glow ? 6 : 3;
  if (glow) {
    ctx.shadowColor = amber;
    ctx.shadowBlur = 42;
    ctx.stroke();
    ctx.shadowBlur = 10;
  }
  ctx.stroke();
  ctx.restore();
  const shine = ctx.createLinearGradient(0, height, width, 0);
  shine.addColorStop(0, "#ffffff25");
  shine.addColorStop(0.23, "#ffffff02");
  shine.addColorStop(0.52, "#ffffff04");
  shine.addColorStop(0.8, "#ffffff19");
  shine.addColorStop(1, "#ffffff05");
  ctx.fillStyle = shine;
  ctx.fill();
  rounded(ctx, 7, 7, width - 14, height - 14, 52);
  ctx.strokeStyle = "#ffffff30";
  ctx.lineWidth = 2;
  ctx.stroke();
}

function paintVideo(ctx) {
  rounded(ctx, 0, 0, width, height, 58);
  ctx.clip();
  ctx.fillStyle = "#101010";
  ctx.fillRect(0, 0, width, height);
  ctx.drawImage(artwork, 0, 0, width, height);
  const shade = ctx.createLinearGradient(0, 0, 0, height);
  shade.addColorStop(0, "#08080868");
  shade.addColorStop(0.4, "#08080823");
  shade.addColorStop(0.68, "#08080855");
  shade.addColorStop(1, "#060606f2");
  ctx.fillStyle = shade;
  ctx.fillRect(0, 0, width, height);
  ctx.fillStyle = "#ffffff12";
  for (let x = 0; x < width; x += 90) ctx.fillRect(x, 0, 1.6, height);
  for (let y = 0; y < height; y += 90) ctx.fillRect(0, y, width, 1.6);
  ctx.fillStyle = "#ffffff58";
  for (const x of [90, width - 90]) {
    for (const y of [90, height - 90]) {
      ctx.fillRect(x - 12, y - 1, 24, 2);
      ctx.fillRect(x - 1, y - 12, 2, 24);
    }
  }
}

function paintPlayer(ctx) {
  ctx.beginPath();
  ctx.arc(720, 384, 94, 0, Math.PI * 2);
  ctx.fillStyle = "#08080866";
  ctx.fill();
  ctx.strokeStyle = "#fffffff0";
  ctx.lineWidth = 5;
  ctx.stroke();
  ctx.fillStyle = "#fff";
  ctx.fill(
    new Path2D(
      "M695 339 Q695 332 702 336 L774 379 Q782 384 774 389 L702 432 Q695 436 695 429Z",
    ),
  );
  ctx.fillStyle = "#ffffff55";
  ctx.fillRect(68, 694, 1304, 5);
  ctx.fillStyle = amber;
  ctx.fillRect(68, 694, 424, 5);
  ctx.beginPath();
  ctx.arc(492, 696, 12, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = "white";
  ctx.fill(new Path2D("M70 733L70 765L97 749Z"));
  ctx.font = "500 27px monospace";
  ctx.fillText("00:32:16", 126, 759);
  ctx.fillStyle = "#ffffff99";
  ctx.fillText("/ 01:39:20", 276, 759);
  ctx.strokeStyle = "#eee";
  ctx.lineWidth = 4;
  ctx.stroke(
    new Path2D(
      "M1336 743v-11h12m12 0h12v11m0 12v11h-12m-12 0h-12v-11M1254 742h8l12-9v32l-12-9h-8ZM1282 742q7 7 0 14m7-22q15 15 0 30",
    ),
  );
}

function paintWave(ctx) {
  rounded(ctx, 0, 0, width, height, 58);
  ctx.fillStyle = "#110f0bd6";
  ctx.fill();
  paintGlass(ctx, amber, true);
  ctx.fillStyle = "#ffc977";
  ctx.font = "500 30px monospace";
  ctx.fillText("00:32:14", 85, 155);
  ctx.fillText("00:32:16", 647, 155);
  ctx.fillText("00:32:18", 1211, 155);
  for (let i = 0; i <= 80; i++) {
    ctx.fillStyle = i % 10 === 0 ? "#fff9" : "#fff4";
    ctx.fillRect(80 + 16 * i, 193, 2, i % 10 === 0 ? 34 : 15);
  }
  ctx.fillStyle = amber;
  ctx.shadowColor = amber;
  ctx.shadowBlur = 12;
  for (let i = 0; i < 161; i++) {
    const level = Math.sin(i * 0.108) ** 2 * Math.cos(i * 0.051) ** 2;
    const amplitude =
      6 + (24 + 115 * level) * (0.65 + 0.35 * Math.sin(i * 73));
    rounded(ctx, 78 + i * 8, 402 - amplitude, 4.8, amplitude * 2, 2);
    ctx.fill();
  }
  ctx.shadowBlur = 0;
  ctx.fillStyle = "#ffcf7d";
  ctx.fillRect(719, 205, 3, 481);
  ctx.fill(new Path2D("M707 197h27l-13 25Z"));
}

function paintCues(ctx) {
  for (const [start, length] of [
    [82, 247],
    [346, 349],
    [725, 187],
    [928, 294],
    [1238, 120],
  ]) {
    rounded(ctx, start, 575, length, 80, 10);
    ctx.fillStyle = "#f59e0b55";
    ctx.fill();
    ctx.strokeStyle = amber;
    ctx.lineWidth = 3;
    ctx.stroke();
    ctx.fillStyle = "#ffc663";
    ctx.fillRect(start + 15, 608, length * 0.58, 10);
  }
}

function paintSubtitles(ctx) {
  ctx.font = "600 54px Inter, sans-serif";
  ctx.textAlign = "center";
  for (const [index, text] of [
    "The sun is setting",
    "beyond the mountains.",
  ].entries()) {
    const w = ctx.measureText(text).width + 54;
    const y = 499 + index * 85;
    rounded(ctx, 720 - w / 2, y, w, 80, 13);
    ctx.fillStyle = "#080808dc";
    ctx.fill();
    ctx.fillStyle = "white";
    ctx.fillText(text, 720, y + 59);
  }
}

function buildStack(THREE) {
  const context = canvas.getContext("webgl2", {
    alpha: true,
    antialias: true,
  });
  if (!context) return;
  const renderer = new THREE.WebGLRenderer({
    canvas,
    context,
    alpha: true,
  });
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(40, 1, 0.1, 80);
  camera.position.z = 15;
  const stack = new THREE.Group();
  scene.add(stack, new THREE.AmbientLight(0xffffff, 1.25));
  const light = new THREE.PointLight(0xffab44, 58, 15);
  light.position.set(-2, 2, 4);
  scene.add(light);

  const units = 1 / 225;
  const face = new THREE.PlaneGeometry(
    (width + pad * 2) * units,
    (height + pad * 2) * units,
  );

  // Each face is painted just once. Only transforms and opacity change on scroll.
  function sheet(painter, order) {
    const surface = document.createElement("canvas");
    surface.width = width + pad * 2;
    surface.height = height + pad * 2;
    const ctx = surface.getContext("2d");
    ctx.translate(pad, pad);
    painter(ctx);
    const map = new THREE.CanvasTexture(surface);
    map.colorSpace = THREE.SRGBColorSpace;
    map.anisotropy = Math.min(
      4,
      renderer.capabilities.getMaxAnisotropy(),
    );
    const mesh = new THREE.Mesh(
      face,
      new THREE.MeshBasicMaterial({
        map,
        transparent: true,
        depthWrite: false,
      }),
    );
    mesh.renderOrder = order;
    mesh.rotation.x = -Math.PI / 2;
    stack.add(mesh);
    return mesh;
  }

  const shape = new THREE.Shape();
  const x = (width * units) / 2,
    z = (height * units) / 2,
    r = 58 * units;
  shape.moveTo(-x + r, -z);
  shape.lineTo(x - r, -z);
  shape.quadraticCurveTo(x, -z, x, -z + r);
  shape.lineTo(x, z - r);
  shape.quadraticCurveTo(x, z, x - r, z);
  shape.lineTo(-x + r, z);
  shape.quadraticCurveTo(-x, z, -x, z - r);
  shape.lineTo(-x, -z + r);
  shape.quadraticCurveTo(-x, -z, -x + r, -z);
  const rim = new THREE.ExtrudeGeometry(shape, {
    depth: 0.054,
    bevelSize: 0.012,
    bevelThickness: 0.012,
    bevelSegments: 3,
  });
  const clear = new THREE.MeshBasicMaterial({ visible: false });

  function glass(order, color) {
    const side = new THREE.MeshPhongMaterial({
      color,
      specular: 0xffffff,
      shininess: 48,
      transparent: true,
      opacity: 0.84,
      depthWrite: false,
    });
    const body = new THREE.Mesh(rim, [clear, side]);
    body.rotation.x = -Math.PI / 2;
    body.renderOrder = order;
    stack.add(body);
    return body;
  }

  const base = glass(1, 0xf59e0b);
  const film = sheet(paintVideo, 2);
  const glow = sheet((ctx) => paintGlass(ctx, "#ffb638", true), 3);
  const middle = glass(4, 0x595959);
  const timing = sheet((ctx) => paintGlass(ctx, "#b3b3b3"), 5);
  const wave = sheet(paintWave, 6);
  const cues = sheet(paintCues, 7);
  const lid = glass(8, 0x909090);
  const cover = sheet((ctx) => paintGlass(ctx, "#efefef"), 9);
  const controls = sheet(paintPlayer, 10);
  const captions = sheet(paintSubtitles, 11);
  const pointer = new THREE.Vector2();
  const target = new THREE.Vector2();
  const corners = [];
  for (const a of [-x, x])
    for (const b of [-z, z]) corners.push(new THREE.Vector3(a, 0, b));
  const point = new THREE.Vector3();
  let frame = 0;
  let box;
  let captionSpace;
  let viewport;
  const smooth = THREE.MathUtils.smoothstep;
  const lerp = THREE.MathUtils.lerp;

  function render() {
    frame = 0;
    pointer.lerp(target, 0.095);
    if (reduced.matches) pointer.set(0, 0);
    const progress = state.progress;
    const open =
      smooth(progress, 0.05, 0.94) * (1 - smooth(progress, 1.08, 1.98));
    const end = smooth(progress, 1.15, 2);
    const gap = lerp(lerp(0.34, 0.086, end), 1.93, open);
    stack.rotation.set(
      0.76 - open * 0.25 + end * 0.35 + pointer.y * 0.05,
      0.43 - end * 0.27 + pointer.x * 0.07,
      0,
    );
    base.position.y = -gap - 0.07;
    film.position.y = glow.position.y = -gap;
    middle.position.y = -0.07;
    lid.position.y = gap - 0.07;
    cover.position.y = controls.position.y = gap;
    captions.position.y = gap + 0.025;
    cues.position.x = -0.34 * (1 - smooth(progress, 0.6, 0.98));
    cues.position.y = 0.01;
    wave.material.opacity = cues.material.opacity = smooth(
      open,
      0.12,
      0.85,
    );
    film.material.opacity = 1 - 0.34 * open;
    timing.material.opacity = 0.56 * (1 - open) * (1 - end);
    middle.material[1].opacity = 0.68 * (1 - end);
    cover.material.opacity = 0.8 - end * 0.68;
    controls.material.opacity = 1 - smooth(open, 0.05, 0.5);
    captions.material.opacity = smooth(progress, 0.4, 0.85);
    glow.position.y = lerp(-gap, gap, end);
    glow.material.opacity = 1 - 0.76 * open;
    lid.material[1].color.setRGB(
      0.37 + end * 0.63,
      0.37,
      0.37 * (1 - end),
    );
    // Project the eight corners to frame the full exploded height at any aspect ratio.
    let left = Infinity,
      right = -Infinity,
      top = -Infinity,
      bottom = Infinity;
    for (const y of [-gap - 0.08, gap]) {
      for (const corner of corners) {
        point.copy(corner);
        point.y = y;
        point.applyQuaternion(stack.quaternion);
        const scale = camera.position.z - point.z;
        left = Math.min(left, point.x / scale);
        right = Math.max(right, point.x / scale);
        top = Math.max(top, point.y / scale);
        bottom = Math.min(bottom, point.y / scale);
      }
    }
    // Make room for the final button by the time its chapter appears.
    const reserved = compact ? captionSpace * smooth(progress, 1.1, 1.5) : 0;
    const fit =
      Math.min(
        box.width / (right - left),
        Math.max(0, box.height - reserved) / (top - bottom),
      ) * 0.96;
    const centerX = box.left + (box.width - (right + left) * fit) / 2;
    const centerY =
      box.top + (box.height + reserved + (top + bottom) * fit) / 2;
    const { width: w, height: h } = viewport;
    camera.fov = THREE.MathUtils.radToDeg(
      2 * Math.atan(h / (2 * Math.max(1, fit))),
    );
    camera.setViewOffset(w, h, w / 2 - centerX, h / 2 - centerY, w, h);
    renderer.render(scene, camera);
    if (!reduced.matches && pointer.distanceToSquared(target) > 0.00001)
      draw();
  }

  draw = () => {
    if (!frame) frame = requestAnimationFrame(render);
  };
  resize = () => {
    box = stage.getBoundingClientRect();
    const last = sections[2].firstElementChild;
    captionSpace = Math.max(
      0,
      last.getBoundingClientRect().bottom + 16 - box.top,
    );
    viewport = canvas.getBoundingClientRect();
    const ratio = Math.min(devicePixelRatio, 2);
    if (
      canvas.width !== Math.floor(viewport.width * ratio) ||
      canvas.height !== Math.floor(viewport.height * ratio)
    ) {
      renderer.setDrawingBufferSize(viewport.width, viewport.height, ratio);
    }
    draw();
  };
  addEventListener("pointermove", (event) => {
    if (reduced.matches || event.pointerType !== "mouse") return;
    target.set(
      (event.clientX / innerWidth) * 2 - 1,
      (event.clientY / innerHeight) * 2 - 1,
    );
    draw();
  });
  document.documentElement.addEventListener("pointerleave", () => {
    target.set(0, 0);
    draw();
  });
  canvas.addEventListener("webglcontextlost", () =>
    stage.classList.remove("rendered"),
  );
  canvas.addEventListener("webglcontextrestored", () => {
    stage.classList.add("rendered");
    resize();
  });
  stage.classList.add("rendered");
  measure();
}

try {
  const [THREE] = await Promise.all([
    import("./vendor/three-0.164.1.module.min.js"),
    artwork.decode(),
  ]);
  buildStack(THREE);
} catch (error) {
  console.warn("Using Subframe's static illustration.", error);
}
