(() => {
  'use strict';

  const canvas = document.getElementById('game');
  const ctx = canvas && canvas.getContext('2d', { alpha: false });
  if (!canvas || !ctx) return;

  const TILE = 16;
  const VIEW_W = 256;
  const VIEW_H = 240;
  const WORLD_COLS = 224;
  const WORLD_W = WORLD_COLS * TILE;
  const GROUND_ROW = 13;
  const GROUND_Y = GROUND_ROW * TILE;
  const PLAYER_SPEED = 126;
  const JUMP_SPEED = 350;
  const GRAVITY = 920;
  const FLAG_X = 198 * TILE;
  const SKY = '#5c94fc';
  const SPRITE_URL = './assets/sprites.svg';

  const ui = {
    score: document.getElementById('score'),
    coins: document.getElementById('coins'),
    time: document.getElementById('time'),
    lives: document.getElementById('lives'),
    overlay: document.getElementById('overlay'),
    overlayKicker: document.getElementById('overlay-kicker'),
    overlayTitle: document.getElementById('overlay-title'),
    overlayCopy: document.getElementById('overlay-copy'),
    startButton: document.getElementById('start-button'),
    startLabel: document.getElementById('start-label'),
  };

  const atlas = new Image();
  atlas.src = SPRITE_URL;
  let atlasReady = false;
  atlas.addEventListener('load', () => { atlasReady = true; });

  // World 1-1 tile positions are based on the research notes in RESEARCH.md.
  // The original level data informs the layout only; all game code and sprites
  // below are new and intentionally do not reproduce Nintendo artwork/audio.
  const blockSpecs = [];
  const addBlock = (col, row, type = 'brick', reward = '') => {
    blockSpecs.push({ col, row, type, reward });
  };
  const addBrickRow = (start, end, row) => {
    for (let col = start; col <= end; col += 1) addBlock(col, row, 'brick');
  };
  const addStaircase = (startCol, heights) => {
    heights.forEach((height, index) => {
      const col = startCol + index;
      for (let level = 0; level < height; level += 1) {
        addBlock(col, GROUND_ROW - 1 - level, 'hard');
      }
    });
  };

  addBlock(16, 9, 'question', 'coin');
  addBlock(20, 9, 'brick');
  addBlock(21, 9, 'question', 'bonus');
  addBlock(22, 9, 'brick');
  addBlock(22, 5, 'question', 'coin');
  addBlock(23, 9, 'question', 'coin');
  addBlock(24, 9, 'brick');
  addBlock(64, 8, 'hidden', 'life');
  addBlock(77, 9, 'brick');
  addBlock(78, 9, 'question', 'bonus');
  addBlock(79, 9, 'brick');
  addBrickRow(80, 87, 5);
  addBrickRow(91, 93, 5);
  addBlock(94, 5, 'question', 'coin');
  addBlock(94, 9, 'brick', 'multi');
  addBlock(100, 9, 'brick');
  addBlock(101, 9, 'brick', 'star');
  addBlock(106, 9, 'question', 'coin');
  addBlock(109, 9, 'question', 'coin');
  addBlock(109, 5, 'question', 'bonus');
  addBlock(112, 9, 'question', 'coin');
  addBlock(118, 9, 'brick');
  addBrickRow(121, 123, 5);
  addBlock(128, 5, 'brick');
  addBlock(129, 5, 'question', 'coin');
  addBlock(130, 5, 'question', 'coin');
  addBlock(131, 5, 'brick');
  addBlock(129, 9, 'brick');
  addBlock(130, 9, 'brick');
  addBrickRow(168, 169, 9);
  addBlock(170, 9, 'question', 'coin');
  addBlock(171, 9, 'brick');
  addStaircase(134, [1, 2, 3, 4]);
  addStaircase(140, [4, 3, 2, 1]);
  addStaircase(148, [1, 2, 3, 4, 4]);
  addStaircase(155, [4, 3, 2, 1]);
  addStaircase(181, [1, 2, 3, 4, 5, 6, 7, 8, 8]);

  const pipeSpecs = [
    { col: 28, height: 2 },
    { col: 38, height: 3 },
    { col: 46, height: 4 },
    { col: 57, height: 4, warp: true },
    { col: 163, height: 2, exit: true },
    { col: 179, height: 2 },
  ];

  const enemySpecs = [
    { col: 22, row: 12, type: 'goomba' },
    { col: 40, row: 12, type: 'goomba' },
    { col: 52, row: 12, type: 'goomba' },
    { col: 54, row: 12, type: 'goomba' },
    { col: 80, row: 4, type: 'goomba' },
    { col: 82, row: 4, type: 'goomba' },
    { col: 97, row: 12, type: 'goomba' },
    { col: 98, row: 12, type: 'goomba' },
    { col: 107, row: 12, type: 'koopa' },
    { col: 114, row: 12, type: 'goomba' },
    { col: 115, row: 12, type: 'goomba' },
    { col: 124, row: 12, type: 'goomba' },
    { col: 126, row: 12, type: 'goomba' },
    { col: 128, row: 12, type: 'goomba' },
    { col: 130, row: 12, type: 'goomba' },
    { col: 174, row: 12, type: 'goomba' },
    { col: 176, row: 12, type: 'goomba' },
  ];

  const coinSpecs = [
    [30, 8], [33, 7], [42, 8], [52, 7], [67, 8], [73, 8],
    [89, 8], [95, 3], [110, 8], [133, 7], [160, 8], [172, 8],
  ];
  const pitRanges = [[69, 70], [86, 88], [153, 154]];

  const keys = new Set();
  const touchActions = new Set();
  const actionCodes = {
    left: ['ArrowLeft', 'KeyA'],
    right: ['ArrowRight', 'KeyD'],
    jump: ['Space', 'ArrowUp', 'KeyW'],
    down: ['ArrowDown', 'KeyS'],
  };
  const controlledCodes = new Set(Object.values(actionCodes).flat().concat(['Enter']));

  let blocks = [];
  let blocksByCell = new Map();
  let coins = [];
  let enemies = [];
  let particles = [];
  let messages = [];
  let player;
  let cameraX = 0;
  let score = 0;
  let coinCount = 0;
  let lives = 3;
  let timeLeft = 400;
  let checkpointX = 40;
  let gameState = 'title';
  let jumpQueued = false;
  let downQueued = false;
  let warpUsed = false;
  let lastHudSecond = -1;
  let lastFrame = 0;
  let accumulator = 0;
  let worldClock = 0;
  const FIXED_STEP = 1 / 60;

  function hasAction(action) {
    return actionCodes[action].some((code) => keys.has(code)) || touchActions.has(action);
  }

  function blockKey(col, row) {
    return `${col},${row}`;
  }

  function resetWorld() {
    blocks = blockSpecs.map((spec) => ({
      ...spec,
      used: false,
      revealed: false,
      remaining: spec.reward === 'multi' ? 10 : 0,
      bumpAt: 0,
    }));
    blocksByCell = new Map(blocks.map((block) => [blockKey(block.col, block.row), block]));
    coins = coinSpecs.map(([col, row], index) => ({
      id: index,
      x: col * TILE + 4,
      y: row * TILE + 3,
      collected: false,
      phase: index * 0.45,
    }));
    enemies = enemySpecs.map((spec, index) => ({
      id: index,
      type: spec.type,
      x: spec.col * TILE,
      y: spec.row * TILE,
      w: spec.type === 'koopa' ? 14 : 14,
      h: 14,
      vx: index % 2 ? -25 : 25,
      vy: 0,
      onGround: false,
      alive: true,
      animation: index * 0.2,
    }));
    particles = [];
    messages = [];
    player = {
      x: 40,
      y: GROUND_Y - 16,
      w: 12,
      h: 16,
      vx: 0,
      vy: 0,
      onGround: true,
      direction: 1,
      invulnerable: 0,
      walkClock: 0,
    };
    cameraX = 0;
    score = 0;
    coinCount = 0;
    lives = 3;
    timeLeft = 400;
    checkpointX = 40;
    gameState = 'playing';
    jumpQueued = false;
    downQueued = false;
    warpUsed = false;
    lastHudSecond = -1;
    lastFrame = 0;
    accumulator = 0;
    keys.clear();
    touchActions.clear();
    updateHud();
  }

  function updateHud() {
    if (ui.score) ui.score.textContent = String(score).padStart(6, '0');
    if (ui.coins) ui.coins.textContent = String(coinCount).padStart(2, '0');
    if (ui.time) ui.time.textContent = String(Math.max(0, Math.ceil(timeLeft))).padStart(3, '0');
    if (ui.lives) ui.lives.textContent = String(lives);
  }

  function setOverlay(kicker, title, copy, buttonLabel) {
    ui.overlayKicker.textContent = kicker;
    ui.overlayTitle.textContent = title;
    ui.overlayCopy.textContent = copy;
    ui.startLabel.textContent = buttonLabel;
    ui.overlay.hidden = false;
  }

  function startGame() {
    resetWorld();
    ui.overlay.hidden = true;
    canvas.focus({ preventScroll: true });
  }

  function finishGame(result) {
    gameState = result;
    keys.clear();
    touchActions.clear();
    if (result === 'won') {
      setOverlay('COURSE CLEAR', 'NICE RUN!', `You reached the flag with ${String(score).padStart(6, '0')} points and ${coinCount} coins. Want another go?`, 'PLAY AGAIN');
    } else if (result === 'timeout') {
      setOverlay('TIME UP', 'TRY AGAIN?', 'The clock ran out. Take a breath, then make another run for the flag.', 'RESTART');
    } else {
      setOverlay('OUT OF LIVES', 'ONE MORE TRY?', 'The meadow got the better of you this time. The next run starts fresh.', 'RESTART');
    }
    ui.startButton.focus({ preventScroll: true });
  }

  function showMessage(text, x, y, color = '#fff4b3') {
    messages.push({ text, x, y, color, age: 0, life: 0.9 });
  }

  function addScore(points, x = player.x, y = player.y - 6, label = `+${points}`) {
    score += points;
    showMessage(label, x, y, '#fff3ae');
    updateHud();
  }

  function collectCoin(coin, x = coin.x, y = coin.y) {
    if (coin && coin.collected) return;
    if (coin) coin.collected = true;
    coinCount += 1;
    score += 200;
    particles.push({ x: x + 5, y: y + 3, age: 0, life: 0.35, kind: 'spark' });
    showMessage('+200', x, y - 7, '#fff2a1');
    updateHud();
  }

  function rewardBlock(block) {
    if (block.reward === 'multi') {
      if (block.remaining > 0) {
        block.remaining -= 1;
        coinCount += 1;
        score += 200;
        showMessage('+200', block.col * TILE, block.row * TILE - 8, '#fff2a1');
        if (block.remaining === 0) block.used = true;
        updateHud();
      }
      return;
    }
    if (block.used) return;
    block.used = true;
    if (block.reward === 'coin') {
      coinCount += 1;
      score += 200;
      showMessage('+200', block.col * TILE, block.row * TILE - 8, '#fff2a1');
    } else if (block.reward === 'bonus') {
      score += 1000;
      showMessage('BONUS +1000', block.col * TILE - 10, block.row * TILE - 8, '#fff2a1');
    } else if (block.reward === 'life') {
      lives = Math.min(9, lives + 1);
      score += 1000;
      showMessage('1UP!', block.col * TILE, block.row * TILE - 8, '#b6ffd3');
    } else if (block.reward === 'star') {
      score += 500;
      showMessage('STAR +500', block.col * TILE - 10, block.row * TILE - 8, '#fff2a1');
    }
    updateHud();
  }

  function hitBlock(block) {
    if (!block) return;
    block.bumpAt = worldClock;
    if (block.type === 'hidden' && !block.revealed) {
      block.revealed = true;
      block.type = 'question';
      rewardBlock(block);
      return;
    }
    if (block.type === 'question' || block.reward === 'multi' || block.reward === 'star') {
      rewardBlock(block);
    }
  }

  function isPit(col) {
    return pitRanges.some(([start, end]) => col >= start && col <= end);
  }

  function isSolidTile(col, row) {
    if (row < 0 || row >= 15 || col < 0 || col >= WORLD_COLS) return false;
    if (row >= GROUND_ROW && !isPit(col)) return true;
    const block = blocksByCell.get(blockKey(col, row));
    if (block && (block.type !== 'hidden' || block.revealed)) return true;
    for (const pipe of pipeSpecs) {
      if (col >= pipe.col && col < pipe.col + 2 && row >= GROUND_ROW - pipe.height && row < 15) return true;
    }
    return false;
  }

  function resolveHorizontal(actor, direction, isPlayer = false) {
    if (direction > 0 && actor.x + actor.w > WORLD_W) actor.x = WORLD_W - actor.w;
    if (direction < 0 && actor.x < 0) actor.x = 0;
    const top = Math.max(0, Math.floor(actor.y / TILE));
    const bottom = Math.min(14, Math.floor((actor.y + actor.h - 0.001) / TILE));
    if (direction > 0) {
      const col = Math.floor((actor.x + actor.w - 0.001) / TILE);
      for (let row = top; row <= bottom; row += 1) {
        if (isSolidTile(col, row)) {
          actor.x = col * TILE - actor.w;
          if (isPlayer) actor.vx = 0;
          return true;
        }
      }
    } else if (direction < 0) {
      const col = Math.floor(actor.x / TILE);
      for (let row = top; row <= bottom; row += 1) {
        if (isSolidTile(col, row)) {
          actor.x = (col + 1) * TILE;
          if (isPlayer) actor.vx = 0;
          return true;
        }
      }
    }
    return false;
  }

  function resolveVertical(actor, isPlayer = false) {
    const left = Math.max(0, Math.floor(actor.x / TILE));
    const right = Math.min(WORLD_COLS - 1, Math.floor((actor.x + actor.w - 0.001) / TILE));
    if (actor.vy >= 0) {
      const row = Math.floor((actor.y + actor.h - 0.001) / TILE);
      for (let col = left; col <= right; col += 1) {
        if (isSolidTile(col, row)) {
          actor.y = row * TILE - actor.h;
          actor.vy = 0;
          actor.onGround = true;
          return true;
        }
      }
    } else {
      const row = Math.floor(actor.y / TILE);
      for (let col = left; col <= right; col += 1) {
        const block = blocksByCell.get(blockKey(col, row));
        if (isPlayer && block && block.type === 'hidden' && !block.revealed) {
          hitBlock(block);
        }
        if (isSolidTile(col, row)) {
          actor.y = (row + 1) * TILE;
          actor.vy = 0;
          if (isPlayer) hitBlock(block);
          return true;
        }
      }
    }
    return false;
  }

  function useWarpPipe() {
    if (!downQueued || warpUsed || !player.onGround) return false;
    const pipe = pipeSpecs.find((item) => item.warp);
    const pipeX = pipe.col * TILE;
    const playerCenter = player.x + player.w / 2;
    if (playerCenter < pipeX - 3 || playerCenter > pipeX + TILE * 2 + 3) return false;
    warpUsed = true;
    player.x = 163 * TILE + 7;
    player.y = GROUND_Y - player.h;
    player.vx = 0;
    player.vy = 0;
    player.onGround = true;
    cameraX = Math.max(0, player.x - VIEW_W * 0.4);
    coinCount += 19;
    score += 1900;
    showMessage('SHORTCUT +19', player.x - 8, player.y - 13, '#fff2a1');
    updateHud();
    return true;
  }

  function loseLife() {
    if (gameState !== 'playing' || player.invulnerable > 0) return;
    lives -= 1;
    updateHud();
    if (lives <= 0) {
      finishGame('gameover');
      return;
    }
    player.x = checkpointX;
    player.y = GROUND_Y - player.h;
    player.vx = 0;
    player.vy = 0;
    player.onGround = true;
    player.invulnerable = 1.8;
    cameraX = Math.max(0, Math.min(WORLD_W - VIEW_W, player.x - VIEW_W * 0.35));
    showMessage('TRY AGAIN', player.x, player.y - 18, '#ffffff');
  }

  function updateEnemies(dt) {
    for (const enemy of enemies) {
      if (!enemy.alive) continue;
      if (enemy.x < cameraX - 48 || enemy.x > cameraX + VIEW_W + 64) continue;
      enemy.animation += dt;
      enemy.x += enemy.vx * dt;
      if (resolveHorizontal(enemy, Math.sign(enemy.vx))) enemy.vx *= -1;
      enemy.y += enemy.vy * dt;
      enemy.vy = Math.min(500, enemy.vy + GRAVITY * dt);
      enemy.onGround = false;
      resolveVertical(enemy);
      if (enemy.y > VIEW_H + 48) enemy.alive = false;
    }
  }

  function overlaps(a, b) {
    return a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y;
  }

  function updatePlayer(dt) {
    const left = hasAction('left');
    const right = hasAction('right');
    const direction = (right ? 1 : 0) - (left ? 1 : 0);
    if (direction !== 0) {
      player.vx = direction * PLAYER_SPEED;
      player.direction = direction;
    } else {
      player.vx *= Math.max(0, 1 - dt * 12);
      if (Math.abs(player.vx) < 5) player.vx = 0;
    }
    if (Math.abs(player.vx) > 8) player.walkClock += dt;

    if (jumpQueued && player.onGround) {
      player.vy = -JUMP_SPEED;
      player.onGround = false;
      particles.push({ x: player.x + 4, y: player.y + 13, age: 0, life: 0.22, kind: 'dust' });
    }
    jumpQueued = false;

    player.x += player.vx * dt;
    resolveHorizontal(player, Math.sign(player.vx), true);
    player.y += player.vy * dt;
    player.vy = Math.min(620, player.vy + GRAVITY * dt);
    player.onGround = false;
    resolveVertical(player, true);
    player.invulnerable = Math.max(0, player.invulnerable - dt);

    for (const coin of coins) {
      if (coin.collected) continue;
      const coinBox = { x: coin.x, y: coin.y, w: 8, h: 11 };
      if (overlaps(player, coinBox)) collectCoin(coin);
    }

    for (const enemy of enemies) {
      if (!enemy.alive || !overlaps(player, enemy)) continue;
      const wasAbove = player.y + player.h - player.vy * dt <= enemy.y + 6;
      if (player.vy > 70 && wasAbove) {
        enemy.alive = false;
        player.vy = -190;
        player.onGround = false;
        addScore(100, enemy.x, enemy.y - 8, '+100');
        particles.push({ x: enemy.x + 6, y: enemy.y + 5, age: 0, life: 0.38, kind: 'stomp' });
      } else if (player.invulnerable <= 0) {
        loseLife();
        break;
      }
    }

    if (player.y > VIEW_H + 24) loseLife();
    if (player.x >= FLAG_X) finishGame('won');
    if (player.x >= 80 * TILE) checkpointX = 80 * TILE;
    useWarpPipe();
  }

  function update(dt) {
    worldClock += dt;
    if (gameState !== 'playing') return;

    timeLeft = Math.max(0, timeLeft - dt);
    const second = Math.ceil(timeLeft);
    if (second !== lastHudSecond) {
      lastHudSecond = second;
      updateHud();
    }
    if (timeLeft <= 0) {
      finishGame('timeout');
      return;
    }

    updatePlayer(dt);
    updateEnemies(dt);
    for (const message of messages) {
      message.age += dt;
      message.y -= 18 * dt;
    }
    messages = messages.filter((message) => message.age < message.life);
    for (const particle of particles) particle.age += dt;
    particles = particles.filter((particle) => particle.age < particle.life);

    cameraX = Math.max(0, Math.min(WORLD_W - VIEW_W, player.x - VIEW_W * 0.38));
  }

  function drawAtlasCell(sx, sy, x, y, width = TILE, height = TILE) {
    if (atlasReady) {
      ctx.drawImage(atlas, sx, sy, TILE, TILE, Math.round(x), Math.round(y), width, height);
      return;
    }
    ctx.fillStyle = '#b95b24';
    ctx.fillRect(Math.round(x), Math.round(y), width, height);
    ctx.strokeStyle = '#71351f';
    ctx.strokeRect(Math.round(x) + 0.5, Math.round(y) + 0.5, width - 1, height - 1);
  }

  function drawCloud(x, y, scale = 1) {
    const s = scale;
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(x + 8 * s, y + 2 * s, 22 * s, 8 * s);
    ctx.fillRect(x + 2 * s, y + 6 * s, 38 * s, 10 * s);
    ctx.fillRect(x + 12 * s, y, 16 * s, 7 * s);
    ctx.fillStyle = '#e8f3ff';
    ctx.fillRect(x + 5 * s, y + 13 * s, 32 * s, 3 * s);
  }

  function drawHill(x, y, width, height) {
    ctx.fillStyle = '#82cf50';
    ctx.beginPath();
    ctx.moveTo(x, GROUND_Y);
    ctx.quadraticCurveTo(x + width * 0.12, y + height * 0.34, x + width * 0.5, y);
    ctx.quadraticCurveTo(x + width * 0.82, y + height * 0.16, x + width, GROUND_Y);
    ctx.closePath();
    ctx.fill();
    ctx.fillStyle = '#a8e86b';
    ctx.beginPath();
    ctx.ellipse(x + width * 0.49, y + height * 0.53, width * 0.13, height * 0.12, 0, 0, Math.PI * 2);
    ctx.ellipse(x + width * 0.62, y + height * 0.64, width * 0.09, height * 0.09, 0, 0, Math.PI * 2);
    ctx.fill();
  }

  function drawBush(x, y) {
    ctx.fillStyle = '#3b9b32';
    ctx.fillRect(x + 5, y + 8, 35, 8);
    ctx.fillRect(x + 9, y + 2, 12, 9);
    ctx.fillRect(x + 19, y - 2, 13, 13);
    ctx.fillRect(x + 29, y + 4, 9, 8);
    ctx.fillStyle = '#6bc54b';
    ctx.fillRect(x + 11, y + 5, 7, 3);
    ctx.fillRect(x + 22, y + 1, 7, 3);
  }

  function drawBackground() {
    ctx.fillStyle = SKY;
    ctx.fillRect(0, 0, VIEW_W, VIEW_H);
    const clouds = [
      [80, 48, 1], [370, 69, 0.9], [720, 42, 1.1], [1070, 61, 0.8],
      [1420, 43, 1], [1780, 72, 0.9], [2140, 46, 1.05], [2500, 64, 0.85],
      [2860, 42, 1.1], [3200, 59, 0.9], [3500, 44, 1],
    ];
    for (const [worldX, y, scale] of clouds) {
      const x = worldX - cameraX * 0.45;
      if (x > -55 && x < VIEW_W + 8) drawCloud(Math.round(x), y, scale);
    }
    const hills = [
      [-40, 145, 145, 78], [310, 155, 125, 68], [650, 140, 165, 83],
      [1030, 152, 136, 72], [1390, 142, 160, 82], [1770, 153, 130, 70],
      [2120, 140, 164, 84], [2500, 152, 132, 72], [2860, 141, 160, 82],
      [3240, 153, 136, 70],
    ];
    for (const [worldX, y, width, height] of hills) {
      const x = worldX - cameraX * 0.72;
      if (x > -width && x < VIEW_W + 4) drawHill(Math.round(x), y, width, height);
    }
    const bushes = [170, 520, 900, 1260, 1640, 2010, 2380, 2730, 3100, 3420];
    for (const worldX of bushes) {
      const x = worldX - cameraX;
      if (x > -48 && x < VIEW_W + 10) drawBush(Math.round(x), GROUND_Y - 16);
    }
  }

  function drawGround() {
    const start = Math.max(0, Math.floor(cameraX / TILE) - 1);
    const end = Math.min(WORLD_COLS, Math.ceil((cameraX + VIEW_W) / TILE) + 1);
    for (let col = start; col < end; col += 1) {
      const x = col * TILE - cameraX;
      if (isPit(col)) {
        ctx.fillStyle = '#182b40';
        ctx.fillRect(x, GROUND_Y, TILE, VIEW_H - GROUND_Y);
        ctx.fillStyle = '#0f1d2f';
        ctx.fillRect(x, GROUND_Y + TILE, TILE, TILE);
        continue;
      }
      drawAtlasCell(0, 0, x, GROUND_Y);
      drawAtlasCell(16, 0, x, GROUND_Y + TILE);
    }
  }

  function drawPipe(pipe) {
    const x = pipe.col * TILE - cameraX;
    const top = (GROUND_ROW - pipe.height) * TILE;
    const bottom = GROUND_Y;
    ctx.fillStyle = '#176e35';
    ctx.fillRect(x + 1, top + 2, TILE * 2 - 2, bottom - top - 2);
    ctx.fillStyle = '#42c84d';
    ctx.fillRect(x + 5, top + 4, 8, bottom - top - 4);
    ctx.fillStyle = '#19843b';
    ctx.fillRect(x + 14, top + 4, 4, bottom - top - 4);
    ctx.fillStyle = '#167332';
    ctx.fillRect(x + 20, top + 4, 8, bottom - top - 4);
    ctx.fillStyle = '#218d3c';
    ctx.fillRect(x - 2, top, TILE * 2 + 4, 6);
    ctx.fillStyle = '#61db4b';
    ctx.fillRect(x + 1, top + 1, 8, 3);
    ctx.fillStyle = '#0e5b2d';
    ctx.fillRect(x - 2, top + 5, TILE * 2 + 4, 2);
    ctx.fillStyle = '#68d64e';
    ctx.fillRect(x + 5, top + 7, 3, 9);
  }

  function drawBlock(block) {
    if (block.type === 'hidden' && !block.revealed) return;
    const screenX = block.col * TILE - cameraX;
    const bump = block.bumpAt && worldClock - block.bumpAt < 0.16
      ? -Math.sin(((worldClock - block.bumpAt) / 0.16) * Math.PI) * 3
      : 0;
    const y = block.row * TILE + bump;
    if (block.type === 'question' && !block.used) {
      drawAtlasCell(48, 0, screenX, y);
    } else if (block.type === 'brick') {
      drawAtlasCell(32, 0, screenX, y);
      if (block.reward === 'star') {
        ctx.fillStyle = '#ffe88a';
        ctx.fillRect(screenX + 6, y + 5, 4, 1);
        ctx.fillRect(screenX + 5, y + 6, 6, 4);
        ctx.fillRect(screenX + 6, y + 10, 4, 1);
      }
    } else if (block.type === 'hard') {
      ctx.fillStyle = '#9c6b39';
      ctx.fillRect(screenX, y, TILE, TILE);
      ctx.fillStyle = '#c08b4c';
      ctx.fillRect(screenX + 1, y + 1, 14, 3);
      ctx.fillStyle = '#6b482e';
      ctx.fillRect(screenX + 2, y + 7, 12, 2);
      ctx.fillRect(screenX + 1, y + 13, 14, 2);
      ctx.fillStyle = '#d3a062';
      ctx.fillRect(screenX + 3, y + 4, 2, 2);
      ctx.fillRect(screenX + 10, y + 10, 3, 2);
    } else {
      drawAtlasCell(64, 0, screenX, y);
    }
  }

  function drawCoin(coin, timestamp) {
    if (coin.collected) return;
    const x = coin.x + 4 - cameraX;
    const y = coin.y + Math.sin(timestamp * 0.006 + coin.phase) * 1.5;
    const widthScale = 0.35 + Math.abs(Math.cos(timestamp * 0.004 + coin.phase)) * 0.65;
    ctx.save();
    ctx.translate(Math.round(x + 8), Math.round(y + 8));
    ctx.scale(widthScale, 1);
    drawAtlasCell(80, 0, -8, -8);
    ctx.restore();
  }

  function drawGoomba(enemy, timestamp) {
    const x = Math.round(enemy.x - cameraX);
    const y = Math.round(enemy.y);
    if (enemy.type === 'koopa') {
      ctx.fillStyle = '#227c39';
      ctx.fillRect(x + 2, y + 2, 10, 7);
      ctx.fillStyle = '#69c94f';
      ctx.fillRect(x + 5, y, 7, 5);
      ctx.fillStyle = '#f0c993';
      ctx.fillRect(x + 10, y + 2, 4, 5);
      ctx.fillStyle = '#2d5b2d';
      ctx.fillRect(x + 3, y + 8, 10, 4);
      ctx.fillStyle = '#f4e2b6';
      ctx.fillRect(x + 2, y + 12, 5, 2);
      ctx.fillRect(x + 9, y + 12, 5, 2);
      return;
    }
    const frame = Math.floor((timestamp / 150) + enemy.animation * 4) % 2;
    drawAtlasCell(frame ? 112 : 96, 0, x - 1, y - 1, TILE, TILE);
  }

  function drawPlayer(timestamp) {
    if (!player) return;
    if (player.invulnerable > 0 && Math.floor(timestamp / 90) % 2 === 0) return;
    const moving = Math.abs(player.vx) > 8;
    const frameX = !player.onGround ? 48 : moving ? (Math.floor(player.walkClock * 12) % 2 ? 16 : 32) : 0;
    const x = Math.round(player.x + player.w / 2 - 8 - cameraX);
    const y = Math.round(player.y);
    ctx.save();
    if (player.direction < 0) {
      ctx.translate(x + 16, 0);
      ctx.scale(-1, 1);
      drawAtlasCell(frameX, 16, 0, y, TILE, TILE);
    } else {
      drawAtlasCell(frameX, 16, x, y, TILE, TILE);
    }
    ctx.restore();
  }

  function drawFlagAndCastle() {
    const flagX = FLAG_X - cameraX;
    ctx.fillStyle = '#eee9d6';
    ctx.fillRect(flagX, 47, 3, GROUND_Y - 47);
    ctx.fillStyle = '#d7d4c2';
    ctx.fillRect(flagX + 3, 52, 2, GROUND_Y - 52);
    ctx.fillStyle = '#f7f0d9';
    ctx.fillRect(flagX - 3, 44, 9, 5);
    ctx.fillStyle = '#47ae4c';
    ctx.fillRect(flagX - 8, 52, 9, 3);
    ctx.fillRect(flagX - 8, 55, 7, 3);
    ctx.fillRect(flagX - 8, 58, 5, 3);
    ctx.fillStyle = '#22763b';
    ctx.fillRect(flagX - 8, 61, 3, 2);

    const castleX = 202 * TILE - cameraX;
    ctx.fillStyle = '#c5743b';
    ctx.fillRect(castleX, 148, 80, 60);
    ctx.fillStyle = '#e5a267';
    ctx.fillRect(castleX + 8, 140, 64, 8);
    ctx.fillRect(castleX + 17, 132, 9, 8);
    ctx.fillRect(castleX + 54, 132, 9, 8);
    ctx.fillStyle = '#9b4e31';
    ctx.fillRect(castleX + 15, 163, 10, 13);
    ctx.fillRect(castleX + 55, 163, 10, 13);
    ctx.fillStyle = '#f4d49a';
    ctx.fillRect(castleX + 33, 172, 16, 36);
    ctx.fillStyle = '#603c32';
    ctx.fillRect(castleX + 38, 183, 6, 25);
    ctx.fillStyle = '#ffdf88';
    ctx.fillRect(castleX + 43, 193, 2, 2);
    ctx.fillStyle = '#8f4c31';
    ctx.fillRect(castleX + 4, 155, 72, 3);
  }

  function drawParticles() {
    for (const particle of particles) {
      const progress = particle.age / particle.life;
      const x = particle.x - cameraX;
      const y = particle.y - progress * 7;
      if (particle.kind === 'spark') {
        ctx.fillStyle = `rgba(255, 240, 145, ${1 - progress})`;
        ctx.fillRect(x, y, 3, 3);
        ctx.fillRect(x + 7, y + 4, 2, 2);
      } else if (particle.kind === 'dust') {
        ctx.fillStyle = `rgba(238, 230, 203, ${1 - progress})`;
        ctx.fillRect(x - 3, y, 4, 2);
        ctx.fillRect(x + 7, y + 2, 4, 2);
      } else {
        ctx.fillStyle = `rgba(255, 255, 255, ${1 - progress})`;
        ctx.fillRect(x - 2, y + 2, 18, 3);
      }
    }
  }

  function drawMessages() {
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.font = 'bold 7px monospace';
    for (const message of messages) {
      const alpha = Math.max(0, 1 - message.age / message.life);
      ctx.fillStyle = message.color;
      ctx.globalAlpha = alpha;
      ctx.fillText(message.text, message.x + 5 - cameraX, message.y);
    }
    ctx.globalAlpha = 1;
  }

  function render(timestamp) {
    ctx.setTransform(2, 0, 0, 2, 0, 0);
    ctx.imageSmoothingEnabled = false;
    drawBackground();
    drawGround();
    for (const pipe of pipeSpecs) {
      const x = pipe.col * TILE - cameraX;
      if (x > -40 && x < VIEW_W + 12) drawPipe(pipe);
    }
    for (const block of blocks) {
      const x = block.col * TILE - cameraX;
      if (x > -TILE && x < VIEW_W + TILE) drawBlock(block);
    }
    for (const coin of coins) {
      if (coin.x - cameraX > -TILE && coin.x - cameraX < VIEW_W + TILE) drawCoin(coin, timestamp);
    }
    for (const enemy of enemies) {
      if (enemy.alive && enemy.x - cameraX > -TILE && enemy.x - cameraX < VIEW_W + TILE) drawGoomba(enemy, timestamp);
    }
    drawFlagAndCastle();
    drawParticles();
    drawPlayer(timestamp);
    drawMessages();
  }

  function frame(timestamp) {
    const elapsed = lastFrame === 0 ? 0 : Math.min((timestamp - lastFrame) / 1000, 0.12);
    lastFrame = timestamp;
    accumulator += elapsed;
    let steps = 0;
    while (accumulator >= FIXED_STEP && steps < 8) {
      update(FIXED_STEP);
      accumulator -= FIXED_STEP;
      steps += 1;
    }
    if (steps === 8) accumulator = 0;
    render(timestamp);
    requestAnimationFrame(frame);
  }

  function handleKeyDown(event) {
    if (!controlledCodes.has(event.code)) return;
    event.preventDefault();
    const wasDown = keys.has(event.code);
    keys.add(event.code);
    if (actionCodes.jump.includes(event.code) && !wasDown && gameState === 'playing') jumpQueued = true;
    if (actionCodes.down.includes(event.code) && !wasDown && gameState === 'playing') downQueued = true;
    if ((event.code === 'Enter' || actionCodes.jump.includes(event.code)) && gameState !== 'playing') startGame();
  }

  function handleKeyUp(event) {
    keys.delete(event.code);
    if (actionCodes.down.includes(event.code)) downQueued = false;
  }

  window.addEventListener('keydown', handleKeyDown, { passive: false });
  window.addEventListener('keyup', handleKeyUp);
  window.addEventListener('blur', () => {
    keys.clear();
    touchActions.clear();
    downQueued = false;
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      keys.clear();
      touchActions.clear();
      lastFrame = 0;
    }
  });

  for (const button of document.querySelectorAll('[data-action]')) {
    const action = button.dataset.action;
    const press = (event) => {
      event.preventDefault();
      if (gameState !== 'playing') startGame();
      if (action === 'jump') jumpQueued = true;
      else touchActions.add(action);
      button.classList.add('is-pressed');
      try { button.setPointerCapture(event.pointerId); } catch { /* capture is optional */ }
    };
    const release = (event) => {
      event.preventDefault();
      touchActions.delete(action);
      button.classList.remove('is-pressed');
    };
    button.addEventListener('pointerdown', press, { passive: false });
    button.addEventListener('pointerup', release, { passive: false });
    button.addEventListener('pointercancel', release, { passive: false });
    button.addEventListener('lostpointercapture', release);
    button.addEventListener('contextmenu', (event) => event.preventDefault());
  }

  ui.startButton.addEventListener('click', startGame);
  canvas.addEventListener('click', () => canvas.focus({ preventScroll: true }));

  function snapshot() {
    return {
      status: gameState,
      x: Math.round(player ? player.x : 40),
      y: Math.round(player ? player.y : GROUND_Y - 16),
      vx: Math.round(player ? player.vx : 0),
      vy: Math.round(player ? player.vy : 0),
      onGround: Boolean(player && player.onGround),
      score,
      coins: coinCount,
      time: Math.ceil(timeLeft),
      lives,
      cameraX: Math.round(cameraX),
      aliveEnemies: enemies.filter((enemy) => enemy.alive).length,
      usedQuestionBlocks: blocks.filter((block) => block.type === 'question' && block.used).length,
      collectedCoins: coins.filter((coin) => coin.collected).length,
    };
  }

  if (new URLSearchParams(window.location.search).has('debug')) {
    window.__WORLD_11_TEST__ = Object.freeze({
      start: startGame,
      snapshot,
      placePlayer(x, y, grounded = false) {
        if (!player) return;
        player.x = Math.max(0, Math.min(WORLD_W - player.w, x));
        player.y = y;
        player.vx = 0;
        player.vy = 0;
        player.onGround = grounded;
        player.invulnerable = 0;
        cameraX = Math.max(0, Math.min(WORLD_W - VIEW_W, player.x - VIEW_W * 0.38));
      },
      jump() { jumpQueued = true; },
    });
  }

  resetWorld();
  gameState = 'title';
  timeLeft = 400;
  updateHud();
  ui.overlay.hidden = false;
  requestAnimationFrame(frame);
})();
