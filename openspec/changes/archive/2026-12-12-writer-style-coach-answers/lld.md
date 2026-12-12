# Low-level design: writer-style coach answers

## 1. Measured facts

- Measured on `main` at 8c19563.
- `ANSWER_INSTRUCTIONS` in `search/answers.py` hashes to `5676230a…dad1b` and is pinned by `test_the_answer_eval_keeps_the_version_2_instructions`. Nothing here touches it.
- Four texts in `mcp_server.py` carry the current writing rules: `ASK_INSTRUCTIONS`, `SERVER_INSTRUCTIONS`, the citation sentence in `tool_description()` (line ~135), and the descriptions in `@server.prompt(name=ASK_PROMPT_NAME, …)` and `command_text()`.
- `openspec/specs/mcp-server/spec.md` still has the pre-blog-style text for "Local MCP server", "Ask prompt" and "Claude Code ask command". `blog-style-coach-answers` tasks 3.1 and 3.2 are open.

## 2. PR 1: archive `blog-style-coach-answers`

- `openspec archive blog-style-coach-answers --yes`: syncs its `mcp-server` and `answer-evaluation` deltas into `openspec/specs/` and moves the change to `openspec/changes/archive/2026-12-12-blog-style-coach-answers/`.
- Tick 3.1 and 3.2 in its `tasks.md` before archiving. 3.1 is already done: the installed `~/.claude/commands/ask-coach.md` has the blog-style text.
- Check that every `# spec: mcp-server / …` and `# spec: answer-evaluation / …` tag in `tests/` names a requirement and scenario that exists in the synced specs (`grep` + a short script, no new test).
- No code change. `openspec validate --strict --all` passes.

## 3. PR 2: `mcp_server.py`

### `ASK_INSTRUCTIONS`

The opening line and the "Research:" block stay byte for byte. The writing block becomes:

```
Write the answer as a short write-up, like a blog post by a writer explaining the topic:
- Start with a "## " title that names the topic. Then one paragraph that names the problem the
  reader faces and gives the direct answer.
- Then a few short sections with "### " headings, one idea each, a few sentences each, that lead
  from one to the next. Write prose; a few short examples are fine, but no long bullet lists.
- Write as a writer explaining the topic to the reader as "you", not in the first person and not
  as a coach. Merge what the posts say into one argument rather than summarizing them one by one.
- Never claim experiences, stories, jobs or results of your own.
- Say everything in your own words. Don't name posts, newsletters or authors in the text, and
  don't quote the posts: the reader gets one argument, not a tour of posts.
- Put no links anywhere in the answer except the "Further reading" section at the end.
- Where posts disagree, describe each view and explain the difference, without naming the posts.
- If the archive doesn't cover part of the question, say so plainly. Don't fill the gap from
  general knowledge.
- Then "### Try this week": two to four small, concrete actions, without naming posts. Skip it
  for a narrow, factual question.
- Finish with "### Further reading": each post used, as [Title](URL), with no date.
A narrow, factual question needs only the title, the direct answer and the Further reading list.
```

### `SERVER_INSTRUCTIONS`

> Search a personal newsletter archive with the `search` tool. Answer advice questions as a short write-up by a writer explaining the topic to the reader ("you"), not in the first person, never claiming experience of your own; answer quick lookups briefly. Merge what the posts say into your own words, without naming or quoting posts in the text, and end with a further-reading list that links each post used by title and URL. For a full researched answer, use the `ask` prompt (in Claude Code: `/ask-coach <question>`).

### `tool_description()`

`"Put exact phrases in double quotes. Keep each post's title and URL for the further-reading list at the end of the answer; don't name posts in the answer's text.\n"`

The same description calls passages "the evidence to quote" and says to search passages "for quotes". Both become "evidence", so the tool doesn't ask for quotes the prompt forbids. The delta spec modifies the "Search tool" requirement to match.

### Descriptions

- `ask` prompt: `"Answer a question from the archive as a short write-up, with further reading at the end."` The title "Ask the leadership coach" stays.
- `command_text()`: `f"description: Answer from the {SERVER_NAME} archive as a short write-up, with further reading\n"`.

`ask_message`, `install_command`, logging and the 4,000-character limit are unchanged.

## 4. Errors and secrets

No new errors, inputs, logs or secrets. The `ask` prompt still logs only the question's length.

## 5. Tests (PR 2)

`tests/search/test_mcp_server.py`
- `test_ask_prompt_is_listed`: `"short write-up"` and `"further reading"` in the description; `"coach"` not in it.
- `test_ask_prompt_returns_the_question_and_how_to_answer`: replace the voice and credit phrases with `"by a writer explaining the topic"`, `'the reader as "you", not in the first person'`, `"Never claim experiences"`, `"Don't name posts, newsletters or authors in the text"`, `"don't quote the posts"`, `"without naming the posts"`, `"without naming posts"`, `'"### Further reading"'`, `"with no date"`, `"except the \"Further reading\" section"`. Assert gone: `'in the first person ("I")'`, `"in quotation marks"`, `"naming the post's title in the text"`, `"as one post puts it"`, `'"### Sources"'`, `"with its date"`. Keep the order check (`Try this week` before `Further reading`) and the single-link check (`](URL)` once, after `"### Further reading"`). Tags: `# spec: mcp-server / Ask prompt (No post names or quotes in the text)`, `(The writer's voice)`, `(Posts disagree)`, `(A narrow question)`.
- `test_server_name_and_instructions`: `"by a writer explaining the topic"`, `"not in the first person"`, `"never claiming experience"`, `"without naming or quoting posts in the text"`, `"further-reading list that links each post used"`, `"`ask` prompt"`, `"/ask-coach"`; not `"coach"` except inside `leadership-coach`/`ask-coach`, not `"Name the posts"`. Tags: `(Links only in further reading)`, `(The writer's voice in quick answers)`.
- New `test_tool_description_keeps_links_for_further_reading`: `tool_description(None, 5)` contains `"further-reading list"` and `"don't name posts in the answer's text"`, not `"name posts by title in the text"` or `"for quotes"`. Tag: `# spec: mcp-server / Search tool (No quotes asked for)`.
- `test_tool_is_listed_with_a_description_from_the_index`: `"Passages are the evidence."` replaces `"evidence to quote"`, which must be gone.
- `test_command_text_passes_the_whole_question`: new `description:` prefix; the file still ends with `ASK_INSTRUCTIONS`.

`tests/search/test_answers.py`: no change. `ANSWER_INSTRUCTIONS != mcp_server.ASK_INSTRUCTIONS` still holds.

## 6. Docs (PR 2)

README "Ask for a full answer" first paragraph becomes:

> This has Claude research the question (post summaries first, then passages from the best posts) and answer as a short write-up, like a blog post by a writer explaining the topic to you: a title and a few connected sections that merge what the posts say into one argument, a few things to try this week, and a further-reading list at the end with the links. The text doesn't name or quote the posts, so it reads straight through. It never claims experience of its own, and it says where posts disagree or where the archive is silent.

The `--install-command` paragraph's example becomes "(for example, after the switch to writer-style answers)".

## 7. Review fix: quick lookups for a post

`/code-review` on PR 2 found that the no-names rule also hit quick lookups ("which post covered skip-level 1:1s?"), where the post is the answer. The rule now applies to advice write-ups only:
- `SERVER_INSTRUCTIONS`: "In those write-ups, merge what the posts say… Answer quick lookups briefly; when the question asks for a post, name it and its date."
- `tool_description()`: "an advice write-up lists them only in a further-reading list at the end and doesn't name posts in its text; a quick lookup that asks for a post names it."
- `ASK_INSTRUCTIONS` ends: "If the question asks for a post (which post covered something, or when), the direct answer names that post and its date."
- Delta spec: new scenarios "A quick lookup for a post" (Local MCP server) and "A question that asks for a post" (Ask prompt).
