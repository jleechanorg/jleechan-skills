# #1056 continuous thread-view comparison

Two continuous 20 fps H.264 recordings from the real shipped desktop UI builds, using an isolated Chromium browser and the same synthetic loopback fixture. The fixture seeded local turns and intercepted Chat endpoints. No external request or send was attempted; no paired relay, provider, native-device or live behavior is claimed. This is interaction-sequence evidence for the frontend fixture, not a transport-integration test or independent review.

- BEFORE served source: `c7cb814803f85d83a00d023e349a153101e8349b`; initial quote, Enter at 2.103s, main chat still visible/no panel, same draft at close. Capture end 2026-12-18 03:09:19 UTC.
- AFTER served source: `d95299acfd2f86ba8cf7141acc9cd739a0015604`; Enter at 2.102s, isolated original and three replies, separate empty composer, Escape at 5.322s and return to quote with main draft intact. Capture end 2026-12-18 03:09:29 UTC.
- Node 22/Vite builds served as static bundles on loopback with `python3 -m http.server --bind 127.0.0.1`; Chromium launched through Playwright with virtual 1280×1020 Xvfb display and 1280×900 viewport. Original source-based capture driver SHA-256: `d6250de922980dedc6b1e5096a0c21f96c4a63955dd5823b56ab7c5b62ec2a58`. FFmpeg x11grab recorded contiguous frames. Labels and time-aligned captions were added below the unchanged recorded screen, never over or in place of product pixels.
- An action recording is not a timing benchmark or full accessibility audit. Earlier still and assertion receipts remain separate.

| File | SHA-256 |
|---|---|
| `mairon-1056-before-continuous.mp4` | `589c75bb7a58e2a1f9b4e0f2651671e8ad2da5687e3ad5a9f09176800cee0474` |
| `mairon-1056-after-continuous.mp4` | `ac0fabb543ec83b2936773a52702b2c9557f032fa18d21961b1e9d4045067c3e` |
