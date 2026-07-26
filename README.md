# EDi Connect

*[На български](README.bg.md) · [In English](README.md)*

A small local agent that lets a **browser-based slicer** drive a 3D printer that
refuses to talk to browsers.

This repository exists so you can read exactly what runs on your machine before
you run it. It is the complete source of the binary published at
`edufacturing.com` — nothing is held back, and the build is reproducible from
this tree.

---

## Why this exists at all

Most printers do not need this agent:

| Your printer | What you need |
|---|---|
| USB (Marlin, Ender, Creality, Prusa…) | **Nothing.** The slicer streams G-code straight from the browser over the Web Serial API. |
| Klipper / Moonraker over the network | **Nothing.** The slicer uploads and starts the print directly. (Browsers block a `https` page from reaching a plain-`http` printer, so run the slicer locally if that applies to you.) |
| Bambu Lab | **This agent.** |

Bambu printers speak MQTT over TLS on port 8883 and FTPS on port 990. A web page
is not permitted to open either. There is no local HTTP API. That leaves exactly
two options: route everything through the vendor's cloud, or run a small process
on your own machine. We chose the second — your models and your printer stay on
your network.

If a browser ever gets a sanctioned way to open raw sockets to a local device,
this agent becomes unnecessary and we will say so here.

## What it does

- Talks to printers on your LAN using their native protocols
  (Bambu LAN, Klipper/Moonraker, PrusaLink, OctoPrint).
- Subscribes to a per-account MQTT topic and executes the commands your own
  slicer session issues: start, pause, resume, cancel, home, set temperature,
  light, AMS filament change, list SD card.
- Publishes telemetry back: temperatures, progress, state, command acks.
- Serves two loopback-only endpoints for the slicer UI: an SD-card listing and
  an MJPEG relay of the printer's camera. The video is decoded and re-served on
  your machine; it never leaves it.

## What it does not do

- It does not upload your models anywhere. Slicing happens in the browser; the
  agent only handles the resulting G-code, on your machine.
- It does not require a vendor cloud account.
- It does not install itself, register a service, or start with the OS **unless
  you run the service script from the package yourself**. By default: you start
  it, you close it.
- It does not scan or touch devices you have not explicitly added.
- It writes only to `~/.printerp-bridge/`. Delete that folder and the binary and
  nothing remains.

## Security model — read this part

**Loopback only.** Both HTTP servers bind `127.0.0.1`. Every request is rejected
unless its `Host` header is a loopback name (DNS-rebinding defence).

**Origin allow-list.** State-changing requests from a browser are rejected unless
they come from a known slicer origin. Responses carry
`Access-Control-Allow-Origin` **only** for those origins, so a hostile page
cannot read your SD listing or pull your camera into a canvas even though the
endpoints are reachable. See `_origin_guard` / `_echo_origin` in
`src/printerp_bridge/web.py`.

**A bundled TLS certificate — and why.** The published binary ships a real
Let's Encrypt certificate *and private key* for `bridge.edufacturing.com`. You
will find them if you unpack it, so here is the explanation up front:

- `bridge.edufacturing.com` is a public DNS `A` record pointing at `127.0.0.1`.
- The hosted slicer is served over `https`, so it cannot fetch `http://127.0.0.1`
  (mixed content). Giving the local agent a genuinely trusted certificate is the
  only way to show you your own camera without a browser warning.
- This is the same approach Plex uses for local servers.
- The key protects a name that only ever resolves to your own machine. Anyone
  holding it can impersonate `bridge.edufacturing.com` — to themselves.

If you build from source without a certificate present, the agent simply skips
the HTTPS listener and the camera/SD panels stay dark. Everything else works.

**The printer's access code** is stored in `~/.printerp-bridge/config.toml` on
your machine and is sent only to the printer, exactly as the vendor's own
software does.

## Build it yourself

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest                                            # unit tests, no network, no printer
pyinstaller packaging/printerp-bridge.spec        # -> dist/printerp-bridge[.exe]
```

Linux cross-build (needs Docker): `./packaging/build-linux.sh`

The published download page lists the SHA-256 of the current release so you can
compare. Note that a PyInstaller binary is not byte-for-byte reproducible across
machines — the comparison tells you which release you have, not that your local
build is identical.

## Layout

```
src/printerp_bridge/
  main.py            entry point, wiring, HTTP + HTTPS listeners
  web.py             loopback HTTP API, origin guard, camera/SD routes
  mqtt_client.py     MQTT transport (TLS, re-subscribe on every reconnect)
  command_consumer.py command dispatch + acknowledgement
  camera.py          Bambu P-series port-6000 live stream decoder
  adapters/          one module per printer protocol
  pairing.py         account pairing via a short-lived code
tests/               unit tests; fixtures fake each printer protocol
packaging/           PyInstaller spec, per-OS install helpers
```

## Status

Working and used daily against a real Bambu P1P. Not yet code-signed — Windows
will warn that the publisher is unknown until that changes.

Issues and pull requests are welcome. Reports of anything this README gets wrong
are especially welcome.

## Licence

Apache License 2.0 — see [LICENSE](LICENSE). Copyright 2026 ART PRINTING 3D LTD
(EduFacturing).
