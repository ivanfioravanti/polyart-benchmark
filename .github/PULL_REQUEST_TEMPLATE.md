## Summary

<!-- Briefly describe what this PR changes and why. -->

- 

## Motivation / Context

<!-- Link related issues or explain the problem/use case being solved. -->

## Visual Proof / Metrics (if applicable)

<!-- For UI (`tools/arena.html`, `index.html`) or renderer (`src*/`) changes, add before/after screenshots or short clips. For performance/telemetry changes, include before/after metrics. -->

## Verification Run

<!-- Paste the exact verification commands you ran and their outcomes. -->

- [ ] `POLYART_OFFLINE_PRICING=1 .venv/bin/python tools/test_benchmark_v2.py` passes
- [ ] `node --check` passes on modified `.js` files and inline `<script>` blocks in `tools/arena.html` / `index.html` (if applicable)
- [ ] Playwright headless Chromium visual/layout check passes with **0 console errors** and **0 uncaught page errors** (if UI/renderer changed)
- [ ] Container build/config validated (if `Dockerfile`, `docker-compose.yml`, `requirements.txt`, or `start.sh` changed)

## Hygiene & Scope Checklist

- [ ] PR is focused on a single logical change with minimal, reviewable diffs
- [ ] No local artifacts committed (`runs/`, `comparisons/`, `.captures/`, `traces/`, `releases/`, `custom-prompts.json`, root generated outputs)
- [ ] No unrelated `examples/index.json` timestamp churn
- [ ] No unintended edits to `<world-id>/prompt.md` or canonical `worlds.json` prompts
- [ ] Documentation (`README.md` / `CONTRIBUTING.md` / `AGENTS.md`) updated if CLI flags, env vars, or workflows changed
- [ ] Contribution complies with the repository license (`MITNC-1.0` in `LICENSE`)

## Coding Agent / Model Disclosure

<!-- Disclose whether a coding agent assisted with this PR (e.g., Pi, Codex, Agy, Gemini CLI) and what was manually verified. -->

- **Agent / Model used:** <!-- e.g., None (human-authored) / Codex CLI (<model>) / Pi CLI (<model>) / Agy (<model>) -->
- **Human review & verification:** <!-- e.g., Reviewed full diff, ran test suite and checked UI in browser -->
