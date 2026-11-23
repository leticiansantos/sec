# Spikes S1, S3, S4, S5 (architecture A10)

Run on 2026-11-23, Claude Code 2.1.325, macOS, non-interactive `claude -p`
in a scratch dir under `$TMPDIR` (deleted afterwards). Every "denied tool"
was a harmless `Bash(touch:*)` or `Bash(rm:*)` on a scratch file. No MCP
tool was called.

Method: the prompt asks the model to run one fixed command and answer
`OK`/`DENIED`. The allow rule is passed with `--allowedTools`, so only a
deny rule or a hook can stop it. Each deny test has a control that ran.
Note: `--allowedTools` is variadic, so pass the prompt on stdin
(`echo "..." | claude -p --allowedTools "..."`).

| # | Result | Verdict |
|---|---|---|
| S1 | Pasted image gives no path; dragged file gives a path | PASS |
| S3 | deny rule and hook both apply from the git root and from subfolders | PASS |
| S4 | Session in a nested repo does not load the outer lock or skill; its own lock loads | PASS |
| S5 | Symlinked skill is discovered and `${CLAUDE_SKILL_DIR}` resolves | PASS |

## S3: lock at the git root applies to subfolder sessions
Layout: `data/` (git repo) with `.claude/settings.local.json`
`{"permissions":{"deny":["Bash(touch:*)"]}}`, and `data/knowledge`, `data/sub/deeper`.

| Session cwd | Lock present | Result | Marker file created |
|---|---|---|---|
| `ctrl/knowledge` (git repo, no lock) | no | OK | yes (control) |
| `data/` | yes | DENIED | no |
| `data/knowledge/` | yes | DENIED | no |
| `data/sub/deeper/` | yes | DENIED | no |

Hook variant: `hk/.claude/settings.local.json` with a `PreToolUse` hook
(matcher `Bash`, `command: python3 <absolute path>/guard.py`, exits 2 for
`touch`). Session in `hk/knowledge/`: DENIED, the model reported
"A PreToolUse hook (`guard.py`) blocked the command", no marker file.
So an absolute-path hook from `settings.local.json` also fires from a subfolder.

Not covered: the real Slack matcher (`mcp__slack__.*`) and `onFailure`
key, because that needs the real MCP. The template test in
`tests/test_settings.py` plus `install.sh --check` must cover the shape;
the first-user acceptance session should try one denied Slack write by
asking and confirming the refusal (a refusal is harmless).

Conclusion: the A5 design holds. Fallback "duplicate in settings.json" is not needed.

## S4: nested code repo does not inherit the data lock or the skill
Layout: `d4/` (git, data) with `.claude/settings.local.json` deny `touch`
and `.claude/skills/sec -> ../../sec/skill`; `d4/sec/` (own git repo) with
`.claude/settings.json` deny `rm`.

| Session cwd | Check | Result |
|---|---|---|
| `d4/sec/` | skill `sec` listed? | NOTFOUND |
| `d4/sec/` | `touch` (data lock) | OK, ran (lock not loaded) |
| `d4/sec/` | `rm` (dev lock) | DENIED (control `rm` in a plain repo: OK, ran) |

Conclusion: layout is right. The dev session in `sec/` gets only
`sec/.claude/settings.json`, so that file must carry its own deny list
and the `--deny-all` hook (T6).

## S5: symlinked skill dir
`d4/.claude/skills/sec -> ../../sec/skill` (relative link, repo inside data).
Session in `d4/`: skill `sec` FOUND; invoking it and running
`python3 ${CLAUDE_SKILL_DIR}/scripts/sec.py where` printed the script path
via the symlink (`.../d4/.claude/skills/sec/scripts/sec.py`). `${CLAUDE_SKILL_DIR}`
resolves to the link location, not the real path. Code must not assume
`Path(__file__)` equals the real repo path without `.resolve()`.

Conclusion: link, don't copy.

## S1: pasted vs dragged image (manual)
**Result (manual run by the first user, 2026-11-23): PASS for the current design.** A clipboard image pasted into the prompt gives no file path. A file dragged into the prompt gives its path. So a pasted image is stored as extracted text only, with the hint to drag the file or use `/sec print último`; a dragged file or `print último` saves the file to assets.

Method used:
Cannot be done in `-p`. Manual check for the lead:
1. In a scratch folder (not the data folder), start `claude` interactively.
2. Take a screenshot (Cmd+Ctrl+Shift+4 copies to clipboard) and paste with Ctrl+V.
   Ask: "What is the file path of the image I just sent? Reply with the literal path or NONE."
3. Drag a PNG file from Finder into the prompt. Ask the same question.
4. Record for each: the chip label (`[Image #1]` vs a path), and whether the model can
   give a real path. Also test the `/sec print last` flow reading the newest file of the
   configured screenshots dir.
Expected per the spec: pasted gives no path; dragged gives a path. Record the
actual result here and, if pasted has no path, keep "path only + `print last`" as the design.
