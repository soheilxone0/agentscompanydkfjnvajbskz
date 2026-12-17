// Street Runner — top-down driving around a city block.
// Drive the car, collect cash, avoid the traffic. One city block, four streets.
const W = 800, H = 600;
const cv = document.getElementById('c'), x = cv.getContext('2d');

const BLOCK = { x: 260, y: 190, w: 280, h: 220 };   // the city block
const ROAD = 88;
const keys = {};
addEventListener('keydown', e => { keys[e.key] = 1; if (['ArrowUp','ArrowDown','ArrowLeft','ArrowRight',' '].includes(e.key)) e.preventDefault?.(); });
addEventListener('keyup',   e => { keys[e.key] = 0; });

const car = { x: 400, y: 520, w: 34, h: 58, speed: 4.2, angle: 0 };
let score = 0, cash = 0, best = 0, crashed = 0, frameNo = 0;

// Traffic: two lanes of oncoming cars that loop around the block.
const traffic = [];
for (let i = 0; i < 6; i++) {
  traffic.push({ x: 300 + (i % 2) * 200, y: i * 120 - 200, w: 32, h: 52, vy: 2.2 + (i % 3) * 0.5 });
}
const pickups = [];
for (let i = 0; i < 5; i++) pickups.push({ x: 150 + (i * 137) % 520, y: 40 + (i * 211) % 400, got: false });

function overlaps(a, b) {
  return a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y;
}

function drawWorld() {
  // grass / outer ground
  x.fillStyle = '#2b3a2b'; x.fillRect(0, 0, W, H);
  // the four streets around the block
  x.fillStyle = '#3a3a46'; x.fillRect(0, BLOCK.y - ROAD, W, ROAD);
  x.fillStyle = '#3a3a46'; x.fillRect(0, BLOCK.y + BLOCK.h, W, ROAD);
  x.fillStyle = '#3a3a46'; x.fillRect(BLOCK.x - ROAD, 0, ROAD, H);
  x.fillStyle = '#3a3a46'; x.fillRect(BLOCK.x + BLOCK.w, 0, ROAD, H);
  // street centre markings
  x.fillStyle = '#c8b45a';
  for (let i = 0; i < W; i += 60) {
    x.fillRect(i, BLOCK.y - ROAD / 2 - 2, 32, 4);
    x.fillRect(i, BLOCK.y + BLOCK.h + ROAD / 2 - 2, 32, 4);
  }
  for (let j = 0; j < H; j += 60) {
    x.fillRect(BLOCK.x - ROAD / 2 - 2, j, 4, 32);
    x.fillRect(BLOCK.x + BLOCK.w + ROAD / 2 - 2, j, 4, 32);
  }
  // the block: pavement, buildings, roof details
  x.fillStyle = '#6b6b78'; x.fillRect(BLOCK.x, BLOCK.y, BLOCK.w, BLOCK.h);
  const blds = [[16,16,110,80,'#8d5a4a'],[146,16,110,80,'#4a5f8d'],[16,116,110,88,'#5a8d6a'],[146,116,110,88,'#8d7f4a']];
  for (const [dx, dy, dw, dh, col] of blds) {
    x.fillStyle = col; x.fillRect(BLOCK.x + dx, BLOCK.y + dy, dw, dh);
    x.fillStyle = 'rgba(255,255,255,0.10)'; x.fillRect(BLOCK.x + dx, BLOCK.y + dy, dw, 10);
    x.fillStyle = 'rgba(20,25,40,0.55)';
    for (let wy = 0; wy < dh - 30; wy += 26)
      for (let wx = 8; wx < dw - 20; wx += 26)
        x.fillRect(BLOCK.x + dx + wx, BLOCK.y + dy + 22 + wy, 14, 12);
  }
  // pickups
  for (const p of pickups) {
    if (p.got) continue;
    x.fillStyle = '#38d66b'; x.fillRect(p.x, p.y, 20, 20);
    x.fillStyle = '#0d3d21'; x.fillText('$', p.x + 7, p.y + 15);
  }
  // traffic
  for (const t of traffic) {
    x.fillStyle = '#b23a48'; x.fillRect(t.x, t.y, t.w, t.h);
    x.fillStyle = '#ffd8a8'; x.fillRect(t.x + 6, t.y + 6, t.w - 12, 12);
  }
}

function drawCar() {
  x.save();
  x.translate(car.x + car.w / 2, car.y + car.h / 2);
  x.fillStyle = '#ff8a00'; x.fillRect(-car.w / 2, -car.h / 2, car.w, car.h);
  x.fillStyle = '#2a2a33'; x.fillRect(-car.w / 2 + 4, -car.h / 2 + 8, car.w - 8, 12);
  x.fillStyle = '#cfe8ff'; x.fillRect(-car.w / 2 + 5, -car.h / 2 + 24, car.w - 10, 10);
  x.fillStyle = '#fff3b0'; x.fillRect(-car.w / 2 + 3, -car.h / 2 + 40, 8, 6);
  x.fillStyle = '#fff3b0'; x.fillRect(car.w / 2 - 11, -car.h / 2 + 40, 8, 6);
  x.restore();
}

function drawHud() {
  x.fillStyle = 'rgba(12,14,24,0.72)'; x.fillRect(12, 12, 210, 78);
  x.fillStyle = '#ffffff'; x.font = 'bold 20px sans-serif';
  x.fillText('SCORE ' + score, 26, 42);
  x.fillStyle = '#38d66b'; x.fillText('$ ' + cash, 26, 74);
  x.fillStyle = 'rgba(255,255,255,0.75)'; x.font = '13px sans-serif';
  x.fillText('arrows to drive', 470, 586);
}

function tick() {
  frameNo++;
  if (keys.ArrowLeft)  car.x -= car.speed;
  if (keys.ArrowRight) car.x += car.speed;
  if (keys.ArrowUp)    car.y -= car.speed;
  if (keys.ArrowDown)  car.y += car.speed;
  car.x = Math.max(6, Math.min(W - car.w - 6, car.x));
  car.y = Math.max(6, Math.min(H - car.h - 6, car.y));

  for (const t of traffic) {
    t.y += t.vy;
    if (t.y > H + 60) { t.y = -60; t.x = 300 + ((t.x + 37) % 200); }
    if (overlaps(car, t)) { crashed++; car.x = 400; car.y = 520; score = Math.max(0, score - 25); }
  }
  for (const p of pickups) {
    if (!p.got && overlaps(car, { x: p.x, y: p.y, w: 20, h: 20 })) {
      p.got = true; cash += 50; score += 100;
    }
  }
  if (pickups.every(p => p.got)) for (const p of pickups) p.got = false;

  score += 1; best = Math.max(best, score);
  drawWorld(); drawCar(); drawHud();
  requestAnimationFrame(tick);
}
tick();
