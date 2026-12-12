## 0. Approvals

- [x] 0.1 Proposal approved 2026-12-12
- [x] 0.2 Specs approved 2026-12-12
- [x] 0.3 Design approved 2026-12-12
- [x] 0.4 Low-level design approved 2026-12-12
- [x] 0.5 PR plan approved 2026-12-12

## 1. Archive `blog-style-coach-answers` (PR 1, branch `writer/01-archive-blog-style`)

- [x] 1.1 Tick tasks 3.1 and 3.2 in `blog-style-coach-answers/tasks.md`
- [x] 1.2 `openspec archive blog-style-coach-answers --yes`; check the synced `mcp-server` and `answer-evaluation` specs
- [x] 1.3 Every `# spec:` tag in `tests/` names a requirement and scenario in the synced specs
- [x] 1.4 `openspec validate --strict --all` passes; add this change's planning files

## 2. Ask prompt: writer-style answers, further reading at the end (PR 2, branch `writer/02-writer-style-prompt`)

- [x] 2.1 `mcp_server.py`: new `ASK_INSTRUCTIONS` writing block
- [x] 2.2 `mcp_server.py`: new `SERVER_INSTRUCTIONS`, `tool_description()` citation line and "evidence to quote" wording, `ask` prompt and command descriptions
- [x] 2.3 Tests: prompt phrases and removed phrases, link only after "### Further reading", server instructions, tool description, command description
- [x] 2.4 README "Ask for a full answer": new format, and re-run `archive mcp --install-command`

## 3. After merge

- [ ] 3.1 User runs `archive mcp --install-command`
- [ ] 3.2 Sync specs and archive the change

## Every PR (definition of done)

- CI green: `test` (3.11, 3.12), `integration`, `coverage` (≥ 95%), `lint`, `safety`
- Tests ship with the code
- `/code-review high` run (Sonnet subagent), fixes in a `Fix review findings on the <area>` commit
- PR template filled; tasks ticked; the user merges
