## Context

`blog-style-coach-answers` (merged in #62 and #63, not yet archived) moved every link to a closing Sources list, but kept the coach voice and in-text credits: each point names its post ("as *Post title* puts it") and quotes it. Four texts an agent sees carry those rules, all in `mcp_server.py`:

- `ASK_INSTRUCTIONS`: the `ask` prompt and, through `command_text()`, `~/.claude/commands/ask-coach.md`.
- `SERVER_INSTRUCTIONS`: answers written without the prompt.
- `tool_description()`: the `search` tool tells the agent to "name posts by title in the text and link them only in a sources list at the end".
- The `ask` prompt's description and the command file's `description:` line ("write-up from a coach").

The answer eval no longer reads `ASK_INSTRUCTIONS`. It has its own frozen v2 copy in `search/answers.py`, pinned by SHA-256.

## Goals / Non-Goals

**Goals**
- Every text an agent sees asks for the same thing: a writer's explainer, ideas merged across posts, no post names or quotes in the body, links only in "Further reading".
- The answer eval keeps measuring exactly what it measures today.

**Non-Goals**
- Changing the research steps, the question limits, logging or the search tool's behaviour.
- A new eval prompt version or a citation measure for end-only links.
- Updating `~/.claude/commands/ask-coach.md` automatically. The user re-runs `archive mcp --install-command`.
- Renaming the server, the `ask` prompt or `/ask-coach`. "Coach" stays in those names; only the answer's voice changes.

## Decisions

### Decisions (made with the user)
- Voice: a writer explaining the topic to "you"; no "I", no coach persona (2026-12-12).
- No quotes at all; everything paraphrased (2026-12-12).
- A short "Further reading" list at the end: titles with links, no dates (2026-12-12).
- This becomes the default for `/ask-coach`, the `ask` prompt and plain MCP answers (2026-12-12).

### 1. Archive `blog-style-coach-answers` first
Its delta isn't in `openspec/specs/mcp-server` yet, so the main spec still describes inline links. Syncing and archiving it in its own PR (task 3.2 of that change) makes this change's MODIFIED requirements apply to the real current text.

*Alternative:* fold both deltas into this change. That hides the earlier change's history and breaks its task list, so no.

### 2. Rewrite the writing block of `ASK_INSTRUCTIONS`
The opening line and the "Research:" block stay word for word. The writing block keeps its shape (title, opening with the direct answer, a few connected `###` sections in prose, "Try this week", narrow-question rule) and changes these rules:
- "Write as a writer explaining the topic to the reader as "you"": replaces the coach and first-person lines. "Never claim experiences…" stays.
- "Merge what the posts say into your own words: don't name posts, newsletters or authors in the text, and don't quote them": replaces the credit and quote rules.
- Disagreement: "describe each view and explain the difference, without naming the posts".
- "Try this week": actions without post names.
- `### Further reading` replaces `### Sources`: `[Title](URL)`, no date. "No links anywhere except Further reading" stays.

Negative rules are stated once each, plainly. Models tend to fall back to "as X puts it", so the no-names rule also says why ("the reader gets one argument, not a tour of posts").

### 3. Bring the other three texts in line
- `SERVER_INSTRUCTIONS`: the writer's voice; no post names or quotes in the text; a further-reading list at the end that links each post.
- `tool_description()`: "Keep each post's title and URL for the further-reading list at the end; don't name posts in the answer's text." Passages become "the evidence", not "the evidence to quote", and the agent searches them "for evidence", not "for quotes". Without this the search tool would contradict the prompt. This changes the "Search tool" requirement too.
- The `ask` prompt's description and the command's `description:` line: "a short write-up, with further reading at the end".

### 4. The eval is untouched
`ANSWER_INSTRUCTIONS` and its SHA-256 pin don't change. The existing test that the live prompt differs from the eval copy keeps passing.

## Risks / Trade-offs

- [A reader can't tell from the text which post a point came from] → The further-reading list names every post used. The user chose this.
- [Paraphrase drifts from what a post said, with no quote to anchor it] → The prompt still forbids filling gaps from general knowledge, and the eval (v2) keeps checking grounding with inline links.
- [Models slip back into "as one post puts it" or quotes] → The rules are stated plainly and once. Checked by reading answers; no live call in this change.
- [The eval measures the v2 writing rules, not the live ones] → Unchanged from today; a later change can move the eval to an end-only citation measure.

## Migration Plan

Merge, then run `archive mcp --install-command` once and start a new Claude Code session. Rollback: revert the PR and run it again.

## Open Questions

None.
