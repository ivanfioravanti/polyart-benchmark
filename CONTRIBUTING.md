# Contributing to PolyArt Benchmark (`localarena/polyart-benchmark`)

Thank you for contributing to **PolyArt Benchmark** by [LocalArena](https://localarena.ai)! This guide is tailored for contributors working with **AI coding agents** (such as **Pi**, **Codex**, **Agy**, **Gemini CLI**, and similar tools) as well as direct human contributions.

> **License Notice:** Contributions to `localarena/polyart-benchmark` are accepted under the repository's **MIT + NO CLAUDE License (`MITNC-1.0`)**. See [`LICENSE`](./LICENSE) for full terms before submitting a pull request.

---

## 1. Pre-Flight Setup & Branching Workflow

1. **Fork & clone** `localarena/polyart-benchmark` (or create a branch directly if you have push access):
   ```bash
   git clone https://github.com/localarena/polyart-benchmark.git
   cd polyart-benchmark
   ```
2. **Set up your local Python & Playwright environment** (see the [How to Run](./README.md#how-to-run) section in `README.md` for full OS prerequisites):
   ```bash
   python3 -m venv .venv
   .venv/bin/python -m pip install --upgrade pip
   .venv/bin/python -m pip install -r requirements.txt
   .venv/bin/python -m playwright install chromium
   ```
3. **Verify the baseline before making changes:**
   ```bash
   POLYART_OFFLINE_PRICING=1 .venv/bin/python tools/test_benchmark_v2.py
   ```
4. **Create a focused feature/fix branch off `main`:**
   ```bash
   git checkout main
   git pull origin main
   git checkout -b feat/short-descriptive-name   # or fix/..., docs/..., chore/...
   ```

---

## 2. Prompting & Scoping Tips for Coding Agents

Coding agents are fast, which makes it easy for a PR to balloon or accidentally sweep in local artifacts. Use these guardrails whenever you delegate work to Pi, Codex, Agy, Gemini CLI, or another coding agent:

### Keep Every PR Focused
- **One logical change per PR:** Don't combine an unrelated `tools/arena.html` refactor with a renderer fix or a new track.
- **State explicit file boundaries in your prompt:** Tell your agent which files it owns and which files it must leave untouched. When running multiple parallel agents/workers, enforce strict per-file ownership so two agents never edit the same file.
- **Preserve canonical benchmark prompts:** Never edit `<world-id>/prompt.md` or existing entries in `worlds.json` unless the PR is explicitly scoped to a catalog/prompt change and explains the comparability impact.
- **Prefer targeted edits over rewrites:** `tools/arena.py`, `tools/arena.html`, and `index.html` are large, tightly tested files. Ask your agent to inspect the existing helpers and add minimal, well-tested changes rather than rewriting working code.

### Never Commit Local Artifacts or Unrelated Churn
Before opening a PR, run `git status` and `git diff --stat` and make sure **none** of the following sneaked into your commit:
- `runs/` — local benchmark runs and session logs
- `comparisons/` — generated side-by-side comparison videos
- `.captures/` — headless browser preview/capture screenshots
- `traces/` or `releases/` — local traces or release staging bundles
- `custom-prompts.json` — your local saved custom prompt library
- Root generated outputs (`benchmark-stats.json`, `contact-sheet.png`, `contact-sheet.gif`, `highlight-reel.mp4`, `teaser.mp4`, `tools/run.json`, `<world-id>/index.html`, `<world-id>/showcase.mp4`)
- **Unrelated `examples/index.json` timestamp churn** — running `tools/judge.py index` or archiving tools can update `"generated_at"` inside `examples/index.json` even when no example changed. Revert `examples/index.json` with `git checkout -- examples/index.json` unless you intentionally added or updated a committed example.

### Example Agent Prompt Template
```text
Work on branch `fix/gallery-filter-reset` in `localarena/polyart-benchmark`.
Scope: Fix the Task filter reset button in `index.html` so clearing the filter restores date-descending ordering.
File ownership: Edit ONLY `index.html` and add a regression test in `tools/test_benchmark_v2.py`.
Do NOT touch `runs/`, `comparisons/`, `.captures/`, `custom-prompts.json`, `examples/index.json`, or any `prompt.md`.
Before reporting done, run:
1. `POLYART_OFFLINE_PRICING=1 .venv/bin/python tools/test_benchmark_v2.py`
2. Inline JS `node --check` on `index.html`
3. A headless Playwright check confirming 0 console errors and 0 uncaught page errors.
```

---

## 3. Required Local Verification Gates

Run all gates that apply to your change before pushing and opening a PR.

### Gate 1 — Python Unit & API Test Suite (Required for all code changes)
```bash
POLYART_OFFLINE_PRICING=1 .venv/bin/python tools/test_benchmark_v2.py
```
`POLYART_OFFLINE_PRICING=1` keeps tests deterministic and avoids live network calls to external pricing feeds. Add or update unit tests in `tools/test_benchmark_v2.py` for any new backend logic, CLI flag, or parser behavior.

### Gate 2 — JavaScript Syntax Check (`node --check`)
Run `node --check` on each modified `.js` file individually (`node --check` only checks its first filename argument, so loop over multiple files):
```bash
for f in tools/walk.js tools/xr.js tools/film_overlay.js; do
  node --check "$f"
done
```
Include any modified engine files (`src/*.js`, `src-bitmap/*.js`, `src-iso/*.js`, `src-anim/*.js`) in the loop.

For inline `<script>` blocks inside `tools/arena.html` and `index.html`, extract and syntax-check every non-module/module script block with Node:
```bash
.venv/bin/python - <<'PY'
import pathlib, re, subprocess, tempfile

for html_path in ("tools/arena.html", "index.html"):
    text = pathlib.Path(html_path).read_text(encoding="utf-8")
    blocks = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", text, flags=re.S | re.I)
    for idx, js in enumerate(blocks, 1):
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8") as tmp:
            tmp.write(js)
            tmp.flush()
            subprocess.run(["node", "--check", tmp.name], check=True)
    print(f"OK: {html_path} ({len(blocks)} inline script block(s))")
PY
```

### Gate 3 — Playwright Visual, Layout & Zero-Browser-Error Checks (Required for UI / Renderer Changes)
- **Mission Control (`tools/arena.html`) or Gallery (`index.html`) changes:**
  Launch Mission Control (`./start.sh --no-reload --no-xr-server --port 8769`) or serve the repo locally and inspect the page in headless Playwright Chromium across desktop widths (e.g., `1440×900` and `1280×800`). Verify:
  - **0 console errors** and **0 uncaught `pageerror` exceptions**
  - No clipped controls, broken modal layouts, or unintended horizontal overflow
  - Interactive flows you touched actually work end-to-end (screenshots encouraged for the PR description)
- **Renderer (`src/`, `src-bitmap/`, `src-iso/`, `src-anim/`) or verification script changes:**
  Verify individual scenes (checks 0 console/page errors, framing, animation, camera controls, offline/capture modes) and, when checking a full run directory or gallery harness (`index.html`), run the gallery check:
  ```bash
  # Per-scene check (run from repo root or inside runs/<run-id>/ using ../../.venv/bin/python):
  .venv/bin/python tools/verify.py <world-id>

  # Full run-directory / gallery check (verifies index.html + gallery wiring in the active dir):
  .venv/bin/python tools/verify.py --gallery
  ```

### Gate 4 — Container & Packaging Checks (Required for Docker / Apple Container / Dependency Changes)
If you edit `Dockerfile`, `docker-compose.yml`, `.dockerignore`, `requirements.txt`, or `start.sh`:
- Validate `docker compose config` (when Docker Compose is available)
- Verify the container builds cleanly (`docker build` and/or `container build`) and serves Mission Control cleanly on port `8765`
- Verify every documented CLI flag, mount path, and environment variable in `README.md` matches the implementation

---

## 4. Writing a Crisp Pull Request Description

Use [`.github/PULL_REQUEST_TEMPLATE.md`](./.github/PULL_REQUEST_TEMPLATE.md) (auto-populated when opening a PR on GitHub). Good PR descriptions save reviewers minutes of detective work:

- **Summary & Motivation:** 2–5 bullet points explaining *what* changed and *why*. Link related issues if applicable.
- **Visual Proof / Metrics (when applicable):** Attach before/after screenshots or short clips for `tools/arena.html`, `index.html`, or renderer changes, or paste before/after benchmark/test metrics for performance changes.
- **Verification Run:** Paste the exact commands you executed and confirm results (e.g., test count passed, `node --check` clean, 0 browser console/page errors).
- **Agent / Model Disclosure:** Explicitly state if a coding agent helped author the PR (for example: *“Drafted with Pi CLI + `<model>` / Codex CLI + `<model>`; diff, tests, and browser UI verified by a human”*). Honest disclosure helps maintainers tune review depth and improve our agent workflows.

---

## 5. Release & Versioning Notes

`localarena/polyart-benchmark` follows **Semantic Versioning** (`vMAJOR.MINOR.PATCH`, e.g., `v0.1.0`, `v0.1.1`, `v0.2.0`):
- **`0.x.y` pre-1.0 releases:** Minor bumps (`v0.2.0`) may introduce new benchmark tracks, catalog updates, or UI overhauls; patch bumps (`v0.1.1`) are reserved for bug fixes, docs, and non-breaking runtime improvements.
- **Pre-tag checklist for maintainers:**
  1. Ensure `main` has a completely clean working tree (`git status` shows no dirty or untracked artifacts) and no stray timestamp diffs in `examples/index.json`.
  2. Run the full verification suite:
     ```bash
     POLYART_OFFLINE_PRICING=1 .venv/bin/python tools/test_benchmark_v2.py
     ```
     plus `node --check` on JS / HTML scripts and a smoke test of `./start.sh --demo 4`.
  3. Confirm `README.md`, `AGENTS.md`, `CONTRIBUTING.md`, `requirements.txt`, `Dockerfile`, and `docker-compose.yml` are all in sync.
  4. Create an annotated tag and push it cleanly:
     ```bash
     git tag -a v0.1.0 -m "PolyArt Benchmark v0.1.0"
     git push origin v0.1.0
     ```
  5. Draft the GitHub Release notes highlighting new tracks/modes, runtime & container support, breaking changes (if any), and contributor credits.
