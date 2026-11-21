---
name: pxpipe
description: Cut coding-agent input tokens via pxpipe, a local proxy that renders bulky request context (system prompt, tool docs, old history) as dense PNGs. Use when the user wants cheaper/longer agent sessions, asks about token savings, or wants to run a CLI behind pxpipe (warp).
---

# pxpipe — token-saving proxy for coding agents

[pxpipe](https://github.com/teamchong/pxpipe) rewrites the bulky parts of each
API *request* (system prompt, tool docs, older history) into compact PNG pages
before they leave the machine. An image's token cost is fixed by pixel size,
not text volume, so dense pages cost a fraction of the equivalent text tokens.
The model's responses stream normally — output is never compressed. Recent
turns stay text; only bulk context is imaged.

## Setup

Requires Node >= 20.19.

```bash
npm install -g pxpipe-proxy   # provides the `pxpipe` CLI
```

Verify: `pxpipe --version`.

## Running an agent behind pxpipe

`pxpipe warp` starts the proxy and launches the CLI without any base-URL
overrides, so first-party auth (`agy` OAuth, `/remote-control`, claude.ai
connectors) keeps working:

```bash
pxpipe warp -- agy          # Antigravity CLI (Gemini 4 via CloudCode PA)
pxpipe warp -- omp          # omp / OpenCode / Claude Code (alias: claude)
pxpipe warp -- opencode     # OpenCode (also: codex, cursor-agent, any alias)
```

Agents that talk to a non-default base URL need a route rule:

```bash
pxpipe warp --route '127.0.0.1:9090/v1/*=http://127.0.0.1:47821' -- codex
```

Or run the proxy bare (`pxpipe`, no flags) and point the client's `baseURL` at
`http://127.0.0.1:47821`.

## Dashboard & controls

<http://127.0.0.1:47821/> — live tokens-saved counter, every text→image
conversion side by side, per-model enable chips (kill switch), session
cleanup. Compression can be disabled live from there.

Offline stats (no server needed), from `~/.pxpipe/events.jsonl`:

```bash
pxpipe stats          # human report incl. measured saved_pct
pxpipe stats --json   # machine-readable
```

## Model support — check before enabling

Pixel-reading quality is model-dependent. Gemini 4 and Gemini 3.6–3.8 Flash
read dense renders at near-full fidelity; the original `claude-fable-5` does
too, but later Claude 5.5 releases regress sharply on dense pixel reading and
are opt-in only (dashboard chips or `PXPIPE_MODELS=<model,...>`). Consult the
upstream README's model-tier table before recommending pxpipe for a model not
listed as a good reader.

## Notes

- Everything is local: the proxy rewrites requests only and logs events to
  `~/.pxpipe/events.jsonl` (savings measured against a free `count_tokens`
  counterfactual).
- Rendering profile is chosen automatically per model (e.g. `GEMINI_PROFILE`
  312-col Spleen 5×8 for Gemini 4); see upstream docs/MODEL_RENDER_PROFILES.md.
- `pxpipe export [...]` renders files/diffs to PNG pages standalone, without
  running a session behind the proxy.
