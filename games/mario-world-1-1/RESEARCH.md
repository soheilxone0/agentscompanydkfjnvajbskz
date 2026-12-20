# Research notes — World 1-1 browser prototype

The company-run Research unit in GitHub Actions did **not** retrieve sources for this project. Its saved v1 document explicitly says, “This round I retrieved nothing.” The GitHub runner did separately pass a public-search and public-page-read preflight, but that proves connectivity only. The notes below are the actual web research used for this fallback implementation; they are kept separate from that failed company run.

## Sources checked

1. **Super Mario Wiki — World 1-1 (Super Mario Bros.)**  
   <https://www.mariowiki.com/World_1-1_(Super_Mario_Bros.)>  
   The page describes the level’s broad sequence: open starting ground, an early Goomba and question block cluster, pipes, pits, later block formations, staircases, and a flagpole. It lists the original 400-second time limit. This is a community-maintained encyclopedia, not an official Nintendo specification.

2. **Raditron — “World 1-1 layout as a tile map” research note**  
   <https://github.com/Raditron/super-mario-evolutionary-algorhytm/blob/research/world-1-1-layout/research/world-1-1-layout.md>  
   <https://github.com/Raditron/super-mario-evolutionary-algorhytm/issues/3>  
   The note reports a static decode of the `L_GroundArea6` / `E_GroundArea6` data in a public Super Mario Bros. disassembly, cross-checked against the Super Mario Wiki map image. It gives a 224-by-15 grid of 16-pixel tiles; ground on rows 13–14; pits at columns 69–70, 86–88, and 153–154; six pipe pairs at columns 28, 38, 46, 57, 163, and 179; the later staircase groups; flagpole at column 198; and castle at columns 202–206. It also documents the first block groups and Goomba/Koopa positions.

   **Limitations recorded by that source:** the decoder is static rather than a full game emulation; grouped Goomba x positions vary by a few pixels with scroll speed; the map image ends at column 207; the bonus-room map and enemy/item behavior are outside its scope. I use it as a level-layout reference, not as proof that this browser game exactly matches the NES game. I have not independently decoded or executed the ROM data.

3. **MDN — Canvas tutorial**  
   <https://developer.mozilla.org/en-US/docs/Web/API/Canvas_API/Tutorial>  
   MDN describes `<canvas>` as a JavaScript-drawn graphics surface and documents its 2D context. This prototype uses that context for the scrolling playfield, with normal HTML for the HUD and interface.

4. **MDN — `requestAnimationFrame()`**  
   <https://developer.mozilla.org/en-US/docs/Web/API/Window/requestAnimationFrame>  
   MDN documents that the callback runs before a repaint, is one-shot, and receives a timestamp; movement should use elapsed time rather than assuming a fixed display refresh rate. The game uses a single animation loop with fixed 1/60-second simulation steps and draws on each browser frame.

5. **MDN — Desktop mouse and keyboard controls**  
   <https://developer.mozilla.org/en-US/docs/Games/Techniques/Control_mechanisms/Desktop_with_mouse_and_keyboard>  
   The page documents `keydown`/`keyup` and `KeyboardEvent.code` for tracking held keys. This game stores held key state and reads it during simulation, instead of moving the character directly from a key-repeat event.

## How the research shaped the build

- The world is 224 columns wide and 15 tiles high, with 16-pixel tiles, the player starting near column 2.5, and the ground at rows 13–14.
- The three pits, pipe positions/heights, first question/brick pattern, later block clusters, staircases, flagpole, and castle use the published map coordinates.
- The route includes Goombas at representative reported positions and a green turtle enemy. As in the broad source description, the level opens on flat ground, introduces blocks and pipes, then adds pits and staircase obstacles before the goal.
- The game uses a 400-second timer and a 2D canvas game loop driven by elapsed time. Its simulation step is fixed to avoid tunneling through a one-tile obstacle when frame delivery is uneven.
- All pixel-art sprites are newly drawn in `assets/sprites.svg`; the researched game screenshot/map is not bundled or sampled as an art asset.

## Assumptions and non-goals

- The sky color `#5c94fc`, pixel-art palette, character proportions, speeds, jump arc, and enemy animation are visual/gameplay choices for this prototype, not verified original palette or physics values.
- The shortcut pipe skips rendering the underground room and applies the source’s 19-coin count at the known exit. This is a convenience mechanic, not a faithful room transition.
- Power-up blocks award points; they do not implement mushroom growth, fireballs, or invulnerability.
- This is a small, self-contained fan prototype, not a commercial release, not an emulator, and not an official Nintendo product.
