## Why

Answers from `/ask-coach` still read like a summary of posts. Each point names its post in the text ("as *Post title* puts it") and quotes it, so the reader keeps meeting titles and quotation marks instead of one continuous argument. The user wants each answer to read like a blog post by a writer explaining the topic: the advice merged across the newsletters into one write-up, with the posts listed only at the end.

## What Changes

- The `ask` prompt's instructions (and so `/ask-coach`) ask for a writer's explainer, not a coach's lesson:
  - **Voice:** a writer explaining the topic to the reader as "you". No first person ("I"), no coach persona, and still no claimed experiences.
  - **No post names in the text.** Points from different posts are merged into the writer's own sentences. The body doesn't say which post an idea came from.
  - **No quotes.** Everything is paraphrased in the writer's own words, with no quotation marks around the posts' wording.
  - **Further reading at the end.** A closing `### Further reading` list replaces `### Sources`: each post used, as `[Title](URL)`, with no dates. It stays the only place with links.
  - **Unchanged:** the research steps; a `## ` title and an opening paragraph with the direct answer; a few `### ` sections in prose; "Try this week" (two to four actions, now without naming posts; skipped for narrow questions); saying plainly when the archive doesn't cover something; never filling gaps from general knowledge.
  - **Disagreement between posts:** still described, but as "some advice says X; other advice says Y" with the reason for the difference, not by post title.
- The server instructions (`SERVER_INSTRUCTIONS`, for quick answers without the prompt), the `search` tool's description (which today calls passages "the evidence to quote") and the `ask` prompt's and command's descriptions say the same: writer's voice, no post names or quotes in the text, a further-reading list at the end.
- The answer eval is unchanged. It keeps its frozen version 2 instructions (inline links), so its saved answers, grades and labels stay valid.
- After merging, the user runs `archive mcp --install-command` again to update `~/.claude/commands/ask-coach.md`. The README says so.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `mcp-server`: the server instructions and the `ask` prompt (and so `/ask-coach`) ask for a writer's explainer with no post names or quotes in the text, and a further-reading list at the end, replacing the coach voice and in-text credits from `blog-style-coach-answers`.

`blog-style-coach-answers` is merged but not archived (its task 3.2 is open), so its requirements aren't in `openspec/specs/mcp-server` yet. That change is synced and archived first, as its own small PR, so this change modifies the current requirement rather than one still in flight.

## Impact

- Code: `src/newsletter_archive/mcp_server.py` (`ASK_INSTRUCTIONS`, `SERVER_INSTRUCTIONS`, the `ask` prompt and command descriptions). No change to `search/answers.py`.
- Tests: `tests/search/test_mcp_server.py` (prompt and server-instruction phrases). `tests/search/test_answers.py` still checks that the eval copy differs from the live prompt.
- Docs: README "Ask for a full answer".
- No new dependencies, settings, secrets or live calls. Answers are checked only by reading them.
- Trade-off: a reader can no longer tell from the text which post a point came from. The further-reading list still shows every post used.
