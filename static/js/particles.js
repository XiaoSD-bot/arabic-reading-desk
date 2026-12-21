export function initParticles() {
  const canvas = document.getElementById("particle-canvas");
  if (!canvas) return;
  const context = canvas.getContext("2d");
  if (!context) return;

  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const palette = [
    [109, 227, 194],
    [239, 199, 127],
    [130, 184, 255],
    [255, 157, 134],
  ];
  let width = 0;
  let height = 0;
  let pixelRatio = 1;
  let particles = [];
  let frame = 0;
  const pointer = { x: 0.5, y: 0.5, active: false };

  function makeParticle(randomY = true) {
    const color = palette[Math.floor(Math.random() * palette.length)];
    const depth = 0.35 + Math.random() * 0.9;
    return {
      x: Math.random() * width,
      y: randomY ? Math.random() * height : height + 10,
      vx: (Math.random() - 0.5) * 0.075 * depth,
      vy: -(0.035 + Math.random() * 0.095) * depth,
      radius: 0.65 + Math.random() * 1.65 * depth,
      depth,
      alpha: 0.12 + Math.random() * 0.45,
      color,
      twinkle: Math.random() * Math.PI * 2,
    };
  }

  function resize() {
    pixelRatio = Math.min(window.devicePixelRatio || 1, 2);
    width = window.innerWidth;
    height = window.innerHeight;
    canvas.width = Math.floor(width * pixelRatio);
    canvas.height = Math.floor(height * pixelRatio);
    canvas.style.width = `${width}px`;
    canvas.style.height = `${height}px`;
    context.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);
    const count = Math.max(34, Math.min(86, Math.floor((width * height) / 19500)));
    particles = Array.from({ length: count }, () => makeParticle(true));
  }

  function draw() {
    context.clearRect(0, 0, width, height);
    const pointerX = (pointer.x - 0.5) * 18;
    const pointerY = (pointer.y - 0.5) * 12;

    for (let index = 0; index < particles.length; index += 1) {
      const particle = particles[index];
      if (!reducedMotion) {
        particle.x += particle.vx + Math.sin(frame * 0.003 + particle.twinkle) * 0.018;
        particle.y += particle.vy;
        particle.twinkle += 0.012;
      }
      if (particle.y < -12) {
        particles[index] = makeParticle(false);
        continue;
      }
      if (particle.x < -15) particle.x = width + 15;
      if (particle.x > width + 15) particle.x = -15;

      const parallaxX = pointer.active ? pointerX * particle.depth : 0;
      const parallaxY = pointer.active ? pointerY * particle.depth : 0;
      const x = particle.x + parallaxX;
      const y = particle.y + parallaxY;
      const [red, green, blue] = particle.color;
      const alpha = particle.alpha * (0.78 + Math.sin(particle.twinkle) * 0.22);

      context.beginPath();
      context.fillStyle = `rgba(${red}, ${green}, ${blue}, ${alpha})`;
      context.shadowColor = `rgba(${red}, ${green}, ${blue}, ${alpha * 0.45})`;
      context.shadowBlur = particle.radius * 4;
      context.arc(x, y, particle.radius, 0, Math.PI * 2);
      context.fill();
      context.shadowBlur = 0;

      if (index < particles.length - 1) {
        const next = particles[index + 1];
        const nextX = next.x + (pointer.active ? pointerX * next.depth : 0);
        const nextY = next.y + (pointer.active ? pointerY * next.depth : 0);
        const distance = Math.hypot(x - nextX, y - nextY);
        if (distance < 105) {
          context.beginPath();
          context.strokeStyle = `rgba(153, 213, 203, ${(1 - distance / 105) * 0.055})`;
          context.lineWidth = 0.55;
          context.moveTo(x, y);
          context.lineTo(nextX, nextY);
          context.stroke();
        }
      }
    }
    frame += 1;
    if (!reducedMotion) window.requestAnimationFrame(draw);
  }

  window.addEventListener("resize", resize, { passive: true });
  window.addEventListener(
    "pointermove",
    (event) => {
      pointer.x = event.clientX / Math.max(width, 1);
      pointer.y = event.clientY / Math.max(height, 1);
      pointer.active = true;
    },
    { passive: true },
  );
  document.addEventListener("pointerleave", () => {
    pointer.active = false;
  });

  resize();
  draw();
}

