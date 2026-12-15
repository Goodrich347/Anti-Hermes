# Anti-Hermes

Use **Google Antigravity** (the `agy` CLI) as a subagent of **[Hermes Agent](https://github.com/NousResearch/hermes-agent)**.
Hermes keeps its own model and stays in charge. Hermes hands Antigravity a task: edits, research, review, quick
lookups or image generation. Antigravity does the work on your own Antigravity subscription, and the result comes back
into your Hermes chat.

Fork of [gogogoogle](https://github.com/josefacero/hermes-gogogoogle) 0.8.0 by Josef Acero (MIT).

## What it adds on top of gogogoogle

- **Model tiers with fallback.** `light` (Hydrogen), `standard` (Neon high, then Hydrogen) and `heavy` (Neon xhigh).
  The next model is tried only when the previous one never ran (quota, unknown model, 503). A run is never switched to
  another model halfway through, and a resumed run is never switched.
- **Per-call `model`.** Pass a tier name or an exact model id from `agy models`.
- **`lookup` role.** A short answer in at most 3 tool calls, meant for "what did we decide about X". About 30 s on Hydrogen.
- **`image` role.** Generates images with agy's built-in image generator and saves them in `workdir`. The result lists
  the new files. When agy hits its image quota it still reports success; Anti-Hermes reports `FAILED` with
  `fail=image_quota` instead.
- **Read-only Hermes memory.** Read-only roles may call the `hermes-memory` MCP server. Every other MCP server stays
  denied for them. See `extras/`.
- **Background completion notice.** When a background job ends, a short notice is posted into the chat that started it.
  The notice holds **metadata only** (status, model, time, image paths). Worker output is untrusted, so it never enters
  the chat as a user message. Hermes reads the result with `anti_job`.
- **Usage report.** Every result includes model, seconds and tokens. `anti_stats` breaks totals down by model.
- **Removed:** remote workers and the MCP-server mode, to reduce the attack surface.

## What it keeps from gogogoogle

- A Hermes approval prompt (Persian, plain language) for `do`, `image` and resumed runs. Read-only roles (`lookup`, `research`, `review`, `visual-review`) skip it; change with setting `auto_approve_roles`.
- agy read-only permission rules for `research`, `review`, `visual-review` and `lookup`.
- A git snapshot before and after each run. A read-only role that changed files gets a `READ-ONLY VIOLATION` warning.
- An optional verifier pass by a second, fresh model.
- Quota cooldown tracking and a sanitized child environment (no API keys are inherited).

## Install

Requirements: Hermes `>= 0.22`, and the [Antigravity CLI](https://github.com/google-antigravity/antigravity-cli)
installed and signed in (`agy --version` must work). On macOS, a signed-in Antigravity desktop app also signs in the CLI.

```bash
hermes plugins install Goodrich347/Anti-Hermes
hermes plugins enable anti-hermes
hermes config set plugins.entries.anti-hermes.allow_gateway_injection true   # for background notices
```

Then start a new Hermes session and say, for example, "use anti to review this folder".

Optional settings live under `plugins.entries.anti-hermes.settings`:

- `tiers`, for example `{"standard": ["gemini-4-neon-high", "gemini-4-hydrogen-high"]}`
- `verifier_models`
- `blocked_roots`
- `browser_mode`: `headless`, `visible` or `off`
- `notify`: `true` or `false`

### Read-only memory bridge (optional)

`extras/mnemosyne-readonly-mcp.py` is a standard-library MCP server over a Mnemosyne SQLite database. It opens the
database with `mode=ro` and `PRAGMA query_only`, so SQLite itself refuses every write. It exposes three tools:
`memory_search`, `memory_get` and `canonical_facts`.

To register it for agy, add this to `~/.gemini/config/mcp_config.json`:

```json
"hermes-memory": {"command": "python3", "args": ["-I", "/path/to/mnemosyne-readonly-mcp.py"]}
```

## Tools

- `anti(task, workdir, role, model, minutes, verify, background, resume)`. Roles: `lookup`, `research`, `review`,
  `visual-review`, `do`, `image`.
- `anti_job(id)`
- `anti_stats()`

## Safety notes

- `do` and `image` run agy with `--dangerously-skip-permissions`. Read the approval prompt before you allow them.
- Read-only rules are not an OS sandbox.
- Task text and results go to Google.

## Tests

```bash
python3 -m unittest test_delegation_core test_plugin   # 76 tests, no quota used
```

## License

MIT. See `LICENSE`.
