# World 1-1 — Mushroom Trail

A compact, playable browser platformer made for the Mario request. The stage follows the broad order and tile landmarks of the original World 1-1, while the JavaScript, interface, and pixel-art sprite sheet are original work. There are no downloaded game sprites, music, fonts, or runtime libraries.

## Run it

Serve this folder as a static site, then open it in a current desktop or mobile browser:

```bash
python3 -m http.server 8000
```

Open `http://localhost:8000/` from this folder. No build step or install is required.

## Controls

- **Move:** Left/Right arrows or A/D
- **Jump:** Space, Up arrow, or W
- **Use the shortcut pipe:** Down arrow or S while standing on the tall pipe near the first group
- **Touch:** use the on-screen left, right, and jump buttons
- **Start / restart:** click the button or press Enter

Jump onto a Goomba to stomp it. Collect floating coins or bump a question block from below. Reach the flagpole at the end of the stage before the 400-second timer expires.

## What is included

- A scrolling 224-column, 15-row stage on a 16-pixel tile grid
- Grass and dirt, brick and question blocks, six green pipes, pits, two staircase groups, the final staircase, a flagpole, and a small castle
- Goombas, one green turtle enemy, collectible coins, score, lives, checkpoint, timer, and a shortcut to the late-level exit
- Responsive pixel scaling, keyboard controls, touch controls, and a DOM HUD that remains readable outside the canvas
- A debug-only state hook for the browser smoke test (`?debug=1`)

## Deliberate simplifications

This is an original fan prototype, not an emulator or byte-perfect recreation. The research notes describe which level landmarks informed the layout. The bonus room itself is skipped: using the first tall pipe moves the player to the known late-level exit and awards the documented 19-coin bonus. Power-up blocks award bonus points rather than changing the player's size or abilities. Movement, enemy behavior, colors, and all sprite artwork are original approximations.

## Test

Install Playwright in this folder, install its Chromium browser, then run the self-contained smoke test:

```bash
npm install --no-save --no-package-lock playwright
npx playwright install chromium
node tests/smoke-test.mjs
```

The test starts a temporary static server and checks page load, a clean browser console, start, movement, coin collection, a question-block hit, and the countdown.

## Sources

See [RESEARCH.md](./RESEARCH.md) for the sources, facts used, and their limitations.
