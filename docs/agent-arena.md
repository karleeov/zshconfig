# Agent Arena — parallel candidates, judged bakeoffs

The arena runs N agents at the same task in parallel, has a different
model family judge them against a rubric, picks a base, and grafts the
best parts of the losers into it. Use it when one attempt at a non-trivial
artifact might lock in the wrong shape and you want the alternatives
surfaced instead of guessed.

This doc is the machine-specific operating guide: what is installed here,
how to launch it, and where the knobs live.

## What is installed on this machine

| Piece | Where | Role |
|---|---|---|
| Herdr 0.9.5 | winget (`Herdr.Herdr`, on PATH) | Terminal workspace; hosts each candidate in its own pane |
| `pi-herdr-agents` | `pi` package (`~/.pi/agent/settings.json`) | The `subagent` tool: spawns children into Herdr panes, delivers results back |
| `@casualjim/pi-pstack` | `pi` package | The `arena` / `swarm` / `poteto-mode` skills and the `poteto-agent` role |
| Model pools | `~/.pi/agent/herdr-agents/config.json` | `task:coding` = glm-5.3 + kimi k3.1-pro, `task:review` = kimi k3.1-pro |
| Unattended switch | `~/.pi/agent/pstack/config.json` | `confirmExternalActions: false` so headless children never hang on dialogs |

`zsc doctor` checks herdr on Windows.

## Daily use

```
herdr        # from any terminal; onboarding already done
pi           # inside a Herdr pane — subagents only resolve there
```

Then, in that pi session:

```
/skill:arena <task description>
```

or just say "arena this: …". Keep the task one sentence; the skill derives
the rubric and per-candidate prompts itself.

Cheap mode for small artifacts — say it in the same breath:

```
arena this, 2 seats, same model, skip the judge: <task>
```

Full mode (defaults) makes sense for design-shaped work: 2+ runners,
cross-family judge, graft, verify.

Watch the Subagents widget in the pi status bar; each candidate is a live
Herdr pane you can open and read while it works.

## Model pools

Candidates for `task:coding` and the judge for `task:review` come from
`~/.pi/agent/herdr-agents/config.json`. The judge must be a different
family than the parent, which is why review is kimi-only (parent is glm).
Add tiers by extending the arrays, e.g. a cheap coding seat:

```json
"coding": ["zai/glm-5.3", "zai/glm-5.3-flash", "kimi-coding/k3.1-pro"]
```

Check both providers are authenticated after any change:

```
pi auth check --provider kimi-coding --model kimi-coding/k3.1-pro
```

Run `/reload` in a live pi session after editing the file.

## Gotchas learned the hard way

- **Subagents only work inside Herdr.** A pi outside Herdr gets the tool
  but every spawn refuses with `Subagents require herdr`.
- **Print-mode parents (`pi -p`) kill their children.** The parent exits
  before results deliver. Always run arena from an interactive pi.
- **Windows refuses Herdr managed worktrees.** The arena falls back to
  plain output dirs under the OS temp dir (`%TEMP%\arena-<slug>/…`); the
  synthesis note lands next to the final artifact. Copy anything you want
  to keep out of temp.
- **Cost reference.** A 2-seat run with judge and fixture verification
  measured $0.23 on glm-5.3 + one kimi judge call (2026-11).

## Related

- The skill itself: `~/.pi/agent/npm/node_modules/@casualjim/pi-pstack/skills/arena/SKILL.md`
- Portability fixes (provider-derived families, OS temp dir) are upstream:
  [casualjim/pi-mimir#10](https://github.com/casualjim/pi-mimir/pull/10)
