## MODIFIED Requirements

### Requirement: Local MCP server
The system SHALL provide a local MCP (Model Context Protocol) server named `leadership-coach`, started by `archive mcp`, that serves the archive's search to MCP clients on the same machine over standard input/output. It SHALL NOT listen on a network port. It SHALL work with any MCP-capable agent, including Claude Code and Claude Desktop. The server's instructions SHALL tell agents to answer advice questions from the archive as short write-ups by a writer explaining the topic to the reader as "you", not in the first person and never claiming experience of its own; in those write-ups, to merge what the posts say into the writer's own words, without naming posts or quoting them in the text, and to end with a further-reading list that links each post used; to answer quick lookups briefly, naming the post and its date when the question asks for a post; and to mention the `ask` prompt.

#### Scenario: Connect from Claude Code
- **WHEN** the user registers the server in Claude Code as `leadership-coach`, as described in the README
- **THEN** Claude Code lists the archive's `search` tool and `ask` prompt and can use both

#### Scenario: Links only in further reading
- **WHEN** an MCP client reads the server's instructions
- **THEN** they tell the agent not to name or quote posts in the text and to put every link in a further-reading list at the end

#### Scenario: A quick lookup for a post
- **WHEN** an MCP client reads the server's instructions
- **THEN** they tell the agent that a quick lookup asking for a post names that post and its date

#### Scenario: The writer's voice in quick answers
- **WHEN** an MCP client reads the server's instructions
- **THEN** they tell the agent to write as a writer explaining to the reader as "you", not in the first person, and never to claim experience of its own

### Requirement: Search tool
The server SHALL expose a tool named `search` with these arguments:
- `query`: string, required.
- `limit`: integer, optional, default 10, at most 30.
- `source`: list of source ids, optional.
- `category`: list of strings, optional.
- `since` and `until`: ISO dates, optional.
- `kind`: `all`, `passages` or `summaries`, optional, default `all`.

It SHALL run hybrid search with re-ranking and return the results defined in `hybrid-search`, both as structured content and as readable text, together with the query, the filters applied and whether results were re-ranked.

The tool description SHALL tell agents:
- what the archive contains: each source with its name, post count and date range;
- the valid category names per source;
- that results are passages and post summaries to be collated into an answer;
- that summaries help find relevant posts while passages are the evidence;
- to keep each post's title and URL: an advice write-up lists them only in a further-reading list at the end, without naming posts in its text, and a quick lookup that asks for a post names it;
- that broad questions can start with `kind: "summaries"`.

#### Scenario: Agent search
- **WHEN** an agent calls `search` with `query: "how to give feedback to a senior engineer"`
- **THEN** it receives up to 10 ranked passages, each with source, post title, URL, date, categories, section heading and text

#### Scenario: Filtered search
- **WHEN** an agent calls `search` with `query: "hiring"` and `since: "2025-01-01"`
- **THEN** every returned passage is from a post published on or after 2025-01-01

#### Scenario: Source search
- **WHEN** an agent calls `search` with `query: "on-call"` and `source: ["pragmatic-engineer"]`
- **THEN** every returned result is from The Pragmatic Engineer

#### Scenario: No quotes asked for
- **WHEN** an agent reads the `search` tool's description
- **THEN** it does not ask the agent to quote passages, and it says to keep each post's title and URL for the further-reading list

### Requirement: Ask prompt
The server SHALL expose an MCP prompt named `ask` with one required argument, `question` (string). Getting the prompt SHALL return a single user message that contains the question and instructions for answering it from the archive with the `search` tool. The instructions SHALL tell the agent to:
- start a broad question with a summaries search to find the relevant posts, then search passages for evidence, preferring passages from those posts; a narrow factual question may go straight to passages; run more than one search when the question has several parts;
- write the answer as a short blog-style write-up by a writer explaining the topic: a title naming the topic, an opening that names the reader's problem and gives the direct answer, then a few short sections with `###` headings that flow from one to the next, one idea per section, in prose with no long bullet lists, then a "Try this week" section of two to four small actions; a narrow factual question needs only the title, the direct answer and the further-reading list, and when it asks for a post (which post covered something, or when), the direct answer names that post and its date;
- write as a writer explaining to the reader as "you", not in the first person ("I") and not as a coach, consolidating what the posts say into one argument rather than summarizing the posts one by one;
- never claim experiences, stories, jobs or results of its own;
- not name posts, newsletters or authors in the text, and not quote the posts: everything is said in the writer's own words, with no quotation marks around a post's wording;
- not name posts in the "Try this week" actions;
- put no links anywhere in the answer except the final "Further reading" section;
- where posts disagree, describe each view and explain the difference without naming the posts; say plainly when the archive does not cover part of the question, instead of filling the gap from general knowledge;
- finish with a "Further reading" section, after "Try this week", listing each post used as a link with its title and URL, and no date.

Getting the prompt SHALL NOT search, call a language model or read the database; it SHALL only return text. A question that is empty or longer than 4,000 characters SHALL be rejected with an error the user can act on, and the rejection SHALL be logged without the question text.

#### Scenario: List prompts
- **WHEN** an MCP client lists the server's prompts
- **THEN** it sees `ask` with a description and its required `question` argument

#### Scenario: Ask in Claude Desktop
- **WHEN** the user picks the `ask` prompt in Claude Desktop and types "how do I give implicit feedback?"
- **THEN** the agent receives the whole question with the answering instructions, searches the archive, and answers as a short blog-style write-up by a writer, with a title, section headings, a "Try this week" list and a linked further-reading list

#### Scenario: No post names or quotes in the text
- **WHEN** the agent answers from the `ask` prompt's instructions
- **THEN** the instructions it received tell it not to name posts in the text or the "Try this week" actions, not to quote the posts, and to put every link in the final "Further reading" section

#### Scenario: The writer's voice
- **WHEN** the agent answers from the `ask` prompt's instructions
- **THEN** the instructions it received tell it to write as a writer addressing the reader as "you", not in the first person, and never to claim experience of its own

#### Scenario: Posts disagree
- **WHEN** the agent answers from the `ask` prompt's instructions
- **THEN** the instructions it received tell it to describe each side and explain the difference without naming the posts

#### Scenario: A narrow question
- **WHEN** the question is a narrow factual lookup
- **THEN** the instructions it received allow only the title, the direct answer and the further-reading list, with no "Try this week" list

#### Scenario: A question that asks for a post
- **WHEN** the question asks which post covered something
- **THEN** the instructions it received tell it to name that post and its date in the direct answer

#### Scenario: Empty question
- **WHEN** a client gets the `ask` prompt with an empty `question`
- **THEN** it receives an error saying a question is needed, and the server keeps running

### Requirement: Claude Code ask command
Because Claude Code passes only the first word of the text after an MCP prompt command to a one-argument prompt, the system SHALL provide `archive mcp --install-command`, which writes a Claude Code command file `ask-coach.md` into the user's Claude Code commands folder (`~/.claude/commands`, or `$CLAUDE_CONFIG_DIR/commands` when that is set). The file SHALL pass the user's whole question (`$ARGUMENTS`) with the same answering instructions as the `ask` prompt. Running the option again SHALL update a file it wrote before. It SHALL NOT overwrite a different file of the same name unless `--force` is given. It SHALL NOT need the database, the config file or any secret.

#### Scenario: Install and ask
- **WHEN** the user runs `archive mcp --install-command`, then `/ask-coach how do I give implicit feedback?` in Claude Code
- **THEN** Claude receives the whole question with the answering instructions and answers from the archive as a short write-up by a writer, with further reading at the end

#### Scenario: Update after upgrading
- **WHEN** an `ask-coach.md` written by an older version exists and the user runs `archive mcp --install-command` again
- **THEN** the file is replaced with the current answering instructions

#### Scenario: Someone else's file
- **WHEN** `~/.claude/commands/ask-coach.md` exists and was not written by `archive`
- **THEN** the command leaves it unchanged, says so, and suggests `--force`
