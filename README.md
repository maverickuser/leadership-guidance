# Newsletter Archive

A personal command-line tool that saves the posts **you subscribe to**, from one or more newsletters on Ghost or Substack, as clean, structured JSON on your own computer. Your agent can then search them, together or one at a time, through a local MCP server.

- **Personal use only.** It uses your own login cookie and reads only what your subscription can read. It never bypasses the paywall.
- **Polite.** One request at a time, at least 2 seconds apart, with backoff on errors.
- **Private.** Posts are stored outside this repo (`../leadership-coach-datasets/` by default) and are never committed. Your cookie stays in `.env` and is never printed or logged.

This repository holds code and specs only, with no newsletter content. Test fixtures keep the site's HTML structure but replace article text with filler.

## Setup

Requires Python 3.11 or newer (macOS: `brew install python@3.12`).

```bash
git clone https://github.com/maverickuser/leadership-guidance.git
cd leadership-guidance
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
cp .env.example .env
cp config.example.yaml config.yaml   # then add your newsletter under sources:
```

`config.yaml` lists your newsletters under `sources:`. Each one gets its own folder in the data folder, named by its `id`:

```yaml
sources:
  - id: main
    platform: ghost
    base_url: https://www.example.com
    cookie_env: NEWSLETTER_COOKIE   # the .env variable that holds this newsletter's cookie
```

`config.yaml` and `.env` are git-ignored, so the site addresses and your cookies stay on your machine.

### Add your cookie to `.env`

Each newsletter's cookie goes in the `.env` variable its `cookie_env` names.

1. Sign in to the newsletter site (its `base_url`) in your browser.
2. Open DevTools (⌥⌘I in Chrome), go to the **Network** tab, and reload the page.
3. Click the first request (the page itself). Under **Request Headers**, find `cookie`.
4. Copy its whole value into `.env`:

   ```
   NEWSLETTER_COOKIE=ghost-members-ssr=<value>; ghost-members-ssr.sig=<value>
   ```

Paste the whole header: it is sent only to that newsletter's own site. On a Ghost site, the sign-in cookies are the two `ghost-members-ssr` ones. On a Substack custom domain (such as `newsletter.pragmaticengineer.com`), `connect.sid` alone was enough when we checked; on a `*.substack.com` address it is usually `substack.sid`. Copy from the request header as above: a browser's "export cookies" file often leaves these sign-in cookies out, because they are HttpOnly.

If a run says *"your cookie looks expired"*, it names the newsletter and the `.env` variable to refresh. Copy a fresh value the same way. With several newsletters, the others still run.

### Adding a newsletter

1. **Check what the publisher allows.** Read the site's `robots.txt`. If it has a `Content-Signal` line with `ai-train=no`, keep the posts out of model training: use a **paid** Gemini plan, whose terms don't use your data for training (see *What is sent to Gemini*).
2. **Add its cookie** to `.env` under a new variable, for example `PRAGMATIC_ENGINEER_COOKIE=connect.sid=<value>`.
3. **Add an entry under `sources:`** in `config.yaml`:

   ```yaml
     - id: pragmatic-engineer             # lowercase letters, digits and hyphens; names its folder
       name: The Pragmatic Engineer       # shown in search results
       platform: substack                 # ghost or substack
       base_url: https://newsletter.pragmaticengineer.com
       cookie_env: PRAGMATIC_ENGINEER_COOKIE
   ```

4. **Try 5 posts first, without indexing:**

   ```bash
   archive discover --source pragmatic-engineer          # finds every post (sitemap only)
   archive fetch --source pragmatic-engineer --limit 5
   archive extract --source pragmatic-engineer --limit 5
   ```

   Open a few files in `<data folder>/pragmatic-engineer/posts/` and check that the text is complete. (Don't use `archive run` for this: it also indexes, before you've seen the cost.)
5. **Load the rest:** `archive fetch --source pragmatic-engineer`, then `archive extract --source pragmatic-engineer`. At one request every 2 seconds, about 600 posts take roughly 25 minutes.
6. **See the indexing cost, then index:** `archive index --dry-run` shows the estimated Gemini cost. Then run `archive index`, adding `--yes` if the estimate is over your per-run limit (`search.max_embed_tokens_per_run`, 1.5M tokens by default; about 600 long posts are well over it). The run stops and says so if you leave it out.
7. **Nothing else to set up.** The weekly job already covers every newsletter in `config.yaml`, and searches cover all of them unless you pass `source`.

## Commands

```bash
archive discover            # stage 1: sitemap + categories -> manifest.json
archive fetch               # stage 2: download post pages -> raw/
archive extract             # stages 3-4: raw/ -> posts/{slug}.json (no network)
archive index               # build or update the search store (needs the database; GEMINI_API_KEY for summaries)
archive run                 # all of the above, in order
archive mcp                 # the search server for Claude Code / Claude Desktop (see Search)
archive migrate --source ID # one-time: move an old single-newsletter archive (see below)
```

Options:

| Option | Meaning |
|---|---|
| `--source ID` | Only this newsletter (an `id` from `sources:`); repeat for several. Default: every newsletter, in config order (`discover`, `fetch`, `extract`, `run`). |
| `--limit N` | Process at most N posts per newsletter: the first N in its manifest (newest first). Repeating the same limit downloads nothing new. |
| `--refresh` | Download or rewrite again even if cached (`fetch`, `extract`, `run`). |
| `--dry-run` | Show what would be fetched or written. Makes no post requests and writes no post files. |
| `--verbose`, `-v` | Show debug output. |
| `--config PATH` | Use another `config.yaml`. `.env` is read from the same folder. |

Start small: `archive run --limit 5`, check the output, then run `archive run` for everything. At 2 seconds per request, a full first run of about 250 posts takes around 10 minutes. Later runs fetch only new posts.

`archive index` options: `--dry-run` (what would change and the estimated cost; nothing is written), `--retry-failed` (retry posts that failed 3 times), `--allow-mass-delete` (allow removing many posts at once), `--yes` (go ahead over the spending ceiling), `--limit N`. It re-indexes only posts whose content, metadata or settings changed, and never pays twice for the same text.

Exit codes: `0` done (individual post failures are listed in the summary), `1` config, cookie or API key missing (for `archive index`), or another run is already using the archive folder, `2` a newsletter's cookie expired (the other newsletters still ran; each stopped one is listed as `Stopped: <name> (<ENV>): <reason>`), `3` (`archive run` only) posts were archived but updating the search index failed (database down, API key missing, Gemini outage, or a post stuck for 2 runs), `130` interrupted (progress is saved). To archive without search, set `search: {enabled: false}` in `config.yaml`.

Only one command runs at a time per archive folder; a second one exits with a message instead of overwriting progress.

## Weekly updates (macOS)

`scripts/scheduled-run.sh` runs `archive run` unattended. It sends a macOS notification when new posts are archived (counted across all newsletters), when a newsletter's cookie has expired (naming it and its `.env` variable), or when a run fails. A second run can't overlap a running one (the archive folder is locked).

To run it every Monday at 09:00, save this as `~/Library/LaunchAgents/com.<you>.newsletter-archive.plist`, replacing `/path/to` with your paths:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.you.newsletter-archive</string>
  <key>ProgramArguments</key>
  <array><string>/bin/bash</string><string>/path/to/leadership-guidance/scripts/scheduled-run.sh</string></array>
  <key>StartCalendarInterval</key>
  <dict><key>Weekday</key><integer>1</integer><key>Hour</key><integer>9</integer><key>Minute</key><integer>0</integer></dict>
  <key>StandardOutPath</key><string>/path/to/leadership-coach-datasets/logs/scheduled.log</string>
  <key>StandardErrorPath</key><string>/path/to/leadership-coach-datasets/logs/scheduled.log</string>
</dict>
</plist>
```

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.you.newsletter-archive.plist   # turn on
launchctl kickstart gui/$(id -u)/com.you.newsletter-archive                                # run once now
launchctl bootout gui/$(id -u)/com.you.newsletter-archive                                  # turn off
```

launchd runs a missed job when the Mac wakes from sleep, but not if the Mac was shut down at that time. On Linux, use cron instead: `0 9 * * 1 /path/to/leadership-guidance/scripts/scheduled-run.sh`.

## Settings (`config.yaml`, copied from `config.example.yaml`)

| Setting | Default | |
|---|---|---|
| `sources` | none (required) | your newsletters: each has `id`, `platform` (`ghost` or `substack`), `base_url`, `cookie_env`, and optional `name` and `boilerplate_prefixes` |
| `delay_seconds` | `2` | minimum gap between requests, across all newsletters; lower values are refused |
| `max_retries` | `3` | retries on timeouts, connection errors and 5xx (2s, 4s, 8s); never on 4xx |
| `timeout_seconds` | `30` | |
| `min_word_count` | `300` | posts with fewer words, or with a paywall box in the body, are `partial` |
| `output_dir` | `../leadership-coach-datasets` | relative to `config.yaml` (or the current folder if there is none), or an absolute path |
| `user_agent` | `newsletter-archive/0.1 (...)` | |
| `sources[].boilerplate_prefixes` | `[]` | extra intro openings to strip from the top of each post; your site's wording stays in your local `config.yaml` |
| `search` | see [Search settings](#search-settings-search-in-configyaml) | |

## Output

```
../leadership-coach-datasets/
  <id>/                  # one folder per newsletter, named by its id in config.yaml
    manifest.json        # every post: url, slug, categories, status, last_attempt, error, content_hash
    raw/{slug}.html      # cached pages (extraction can re-run offline)
    posts/{slug}.json    # one clean record per post
  postgres/              # the search database (shared)
  models/                # the local re-ranker model (shared)
  logs/run-*.log         # one log per run, for all newsletters
  eval-queries.yaml      # your search test questions (optional)
  eval-judgments.yaml    # saved LLM judge grades (optional)
```

### Moving an existing archive (one-time)

Archives made before newsletters had their own folders keep `manifest.json`, `raw/` and `posts/` at the top. Every command refuses that layout until you move it once:

1. Back up the data folder.
2. Stop the database: `docker compose down`.
3. Rename `../newsletter-archive-data` to `../leadership-coach-datasets`.
4. Update `output_dir` in `config.yaml`, `ARCHIVE_DB_DATA` in `.env` (if set) and the launchd log path (if set).
5. Convert `config.yaml` to the `sources:` list. Any command prints the entry to paste in.
6. Run `archive migrate --source <id> --dry-run` to see what will move, then `archive migrate --source <id>`.
7. Start the database with `docker compose up -d --wait db`, then run `archive index --dry-run --allow-mass-delete` and `archive index --allow-mass-delete`. Every post has a new id, so the index drops every old row and adds the new ones (that is why the deletion guard has to be switched off for this one run). The embeddings come from the cache, so it should cost about $0.

Post ids become `<id>/<slug>`, and the ids in your eval files are updated automatically. If the move stops partway, run it again; nothing old is deleted until every new file is in place.

Each `<id>/posts/{slug}.json` (schema version 2):

```json
{
  "schema_version": 2,
  "id": "main/example-post",
  "source": "main",
  "url": "https://www.example.com/example-post",
  "title": "Example Post",
  "subtitle": "…",
  "author": "Author Name",
  "published_date": "2026-01-15",
  "categories": ["Example Category"],
  "word_count": 2000,
  "summary": "…",
  "sections": [
    {"heading": null, "level": 0, "text": "…", "parents": []},
    {"heading": "First heading", "level": 2, "text": "…", "parents": []},
    {"heading": "A smaller heading", "level": 3, "text": "…", "parents": ["First heading"]}
  ],
  "text": "…",
  "links": [{"text": "…", "url": "https://…"}],
  "content_hash": "sha256 of text",
  "fetched_at": "2026-10-31T11:03:00Z",
  "status": "ok"
}
```

- `text` is always the `sections` texts joined with blank lines.
- `parents` lists the headings a section sits under, outermost first, including headings with no text of their own. Files saved before it was added stay valid; the next `archive extract` rewrites them once.
- Images, captions, comments, share/subscribe/related boxes and the standard "Welcome to my newsletter!" intro are removed.
- A post file is rewritten only when its text or categories change.

Manifest statuses: `discovered → fetched → ok | partial`, or `failed` with `error` set.

## Search (MCP server)

Claude Code, Claude Desktop or any MCP client can search your archive through a local MCP server. It uses hybrid search: keywords (BM25) plus meaning (a local embedding model, see below), re-ranked by a small local model. The server only returns archive data, passages and one stored summary per post. Your agent writes the answer and cites the post URLs.

### Set up (once)

1. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) and start the database:

   ```bash
   docker compose up -d --wait db     # ParadeDB (Postgres 17 + pg_search + pgvector) on 127.0.0.1:5433
   ```

   Its data lives in `../leadership-coach-datasets/postgres/`, outside the repo.

2. In `.env`, add three database passwords of your choice (see `.env.example`), and `GEMINI_API_KEY` (from [Google AI Studio](https://aistudio.google.com/apikey)) for post summaries and `archive ask`. Embedding needs no key with the local model.
3. Install the local models' packages (the re-ranker downloads ~1.2 GB on first use; Apple Silicon or CPU), and put the embedding model's folder in place (see [The embedding model](#the-embedding-model-local)):

   ```bash
   pip install -e '.[rerank]'
   ```

   Without the packages, search runs on keywords only.
4. Build the index: `archive index --dry-run` shows the cost, then run `archive index` (add `--yes` if it says the estimate is over the per-run limit). Embedding is local and free; the cost is the post summaries. The first build of about 840 posts takes ~35 minutes for the embeddings. Later runs only process new or changed posts, and the weekly `archive run` keeps the index up to date.

### Connect your agent

The server is called `leadership-coach`.

Claude Code (`--scope user` makes it work in every folder):

```bash
claude mcp add --scope user leadership-coach -- /path/to/leadership-guidance/.venv/bin/archive mcp --config /path/to/leadership-guidance/config.yaml
```

If you registered it earlier as `newsletter-archive`, remove that first: `claude mcp remove --scope user newsletter-archive`.

Claude Desktop: add this to `~/Library/Application Support/Claude/claude_desktop_config.json`, then restart the app:

```json
{
  "mcpServers": {
    "leadership-coach": {
      "command": "/path/to/leadership-guidance/.venv/bin/archive",
      "args": ["mcp", "--config", "/path/to/leadership-guidance/config.yaml"]
    }
  }
}
```

Then ask, for example: *"Using the newsletter archive, how should I give feedback to a senior engineer?"*

### Ask for a full answer

This has Claude research the question (post summaries first, then passages from the best posts) and answer as a short write-up, like a blog post by a writer explaining the topic to you: a title and a few connected sections that merge what the posts say into one argument, a few things to try this week, and a further-reading list at the end with the links. The text doesn't name or quote the posts, so it reads straight through. It never claims experience of its own, and it says where posts disagree or where the archive is silent.

- **Claude Code:** install the `/ask-coach` command once:

  ```bash
  archive mcp --install-command
  ```

  Then, in a new session: `/ask-coach how do I give implicit feedback?`

  It writes `~/.claude/commands/ask-coach.md` (or under `$CLAUDE_CONFIG_DIR`). Run it again after updating this project to pick up new instructions (for example, after the switch to writer-style answers). It never replaces a file of that name that it didn't write, unless you add `--force`.
- **Claude Desktop:** pick **ask** from the leadership-coach prompts in the chat box menu, then type your question.

Why a separate command for Claude Code? Its built-in command for a server prompt (`/mcp__leadership-coach__ask`) passes only the first word of your question. The instructions only shape the answer: they don't search by themselves and cost nothing extra.

The `search` tool takes:
- `query`
- `limit` (1–30, default 10)
- `category` (one or more names)
- `since` and `until` (`YYYY-MM-DD`)
- `kind` (`all`, `passages` or `summaries`)

A search takes about 5–8 seconds. If the embedding model is still loading or missing (or Gemini is unreachable, for a Gemini index), results come from keywords only. If the re-ranker isn't installed or is busy, results keep their combined order. Either way, the response says so. The server listens on no network port. It logs to `../leadership-coach-datasets/logs/mcp-*.log` and to stderr, never the query text, passage text or any key. It picks up index updates without a restart.

### The embedding model (local)

**Upgrading an install that already has a Gemini index:** the default is now the local model, so `archive index` (and the weekly `archive run`) stops with "a new index version is needed" until you either set `search.embedding_model: gemini-embedding-2` in `config.yaml` to stay on Gemini, or put the model folder in place and build the local version (see [Index versions](#index-versions)).

Passages and queries are embedded on your Mac by a local model, so searching sends nothing anywhere and needs no API key. The default is a Qwen3-Embedding-0.6B fine-tuned on this archive (`local:qwen3-embedding-0.6b-archive-v5`). Its weights are private: they live outside the repo and are never uploaded.

- **Where it goes:** put the model folder (with `config.json`, `model.safetensors` and the tokenizer files) at `../leadership-coach-datasets/models/qwen3-embedding-0.6b-archive-v5/`, or point `search.local_model_path` at it. It loads offline only and is never downloaded. It needs the re-ranker's packages: `pip install -e '.[rerank]'`.
- **New weights need a new name.** The first index run records a hash of the model's files; later runs and the MCP server refuse different files under the same name. Name new weights `local:<new name>` and run `archive index --refresh`.
- **Quality:** measured on 20 Nov 2026, recall@10 0.83 on 191 questions about posts it never trained on and 0.85 on the 36 human eval questions (Gemini: 0.87 and 0.86).
- **Gemini instead:** set `embedding_model: gemini-embedding-2` and run `archive index --refresh`. An index built with Gemini is always searched with Gemini, so `--rollback` to one keeps working (it needs `GEMINI_API_KEY`).

### What is sent to Gemini

- **Indexing:** each post's cleaned text is sent once to write its summary (cached, so unchanged text is never sent again). With a Gemini embedding model, passages are sent for embedding too.
- **Searching:** nothing, with the local model. With a Gemini index, only your query text is sent, for embedding.
- Your cookie and member details are never sent. The embedding model (when local) and the re-ranker run on your machine.
- **Use a paid Gemini plan** when a newsletter's `robots.txt` says `ai-train=no` (The Pragmatic Engineer does). Google's paid-tier terms don't use your prompts or content to train its models; the free tier's do.

### Index versions

Changing `search.embedding_model` needs a new index version. `archive index --refresh` builds one beside the live one and then switches to it. Switching from Gemini to the local model: `archive index --refresh --no-swap --dry-run` (shows the local embeddings, $0), then `archive index --refresh --no-swap` (about 35 minutes on Apple Silicon), then `archive index --swap` (the quality check embeds the eval questions with Gemini for the live version, under 1¢).
- `--no-swap`: build without switching; `--swap` switches later.
- `--rollback`: go back to the previous version.
- `--force`: switch even if the quality check fails.
- Every one of these honours `--dry-run`.

### Check search quality

Write your own test questions in `../leadership-coach-datasets/eval-queries.yaml`, which is never committed. Each question has the posts it should find:

```yaml
questions:
  - id: trust-equation
    type: local        # local (a fact in one post), intent (paraphrased), global (broad), multi-hop
    question: What is the trust equation?
    expected: [trust-equation-how-to-be-a-decent-human]    # post ids = file names in posts/
    quote: a short sentence copied from the post           # optional, up to 300 characters
```

Then run `python scripts/eval_search.py`. For each stage, with and without summaries, overall and per question type, it prints:
- recall@10: the share of expected posts in the first 10
- MRR: how high the first expected post ranks
- which questions missed posts
- passage hit@10, for questions with a `quote`: the share where a returned passage from an expected post contains the quote, ignoring spaces and line breaks. Recall only says the right post came back; this says the right part of it did.

The stages are keyword only, semantic only, combined, and re-ranked. Options:
- `--rerank-top N` (with `--selection rows`) and `--no-rerank` compare re-ranking settings.
- `--selection posts`, `--post-score max|sum_top3`, `--rerank-posts N` and `--rows-per-post N` try the post-level selection without changing `config.yaml`; `--summaries-only` halves the run time. The report also shows the median number of distinct posts returned and the share of expected posts that were never re-ranked.
- `--generation N` scores an index version that isn't live yet.
- `--json FILE` saves the full report.
- `--compare-reports BEFORE.json AFTER.json` compares two saved reports (below).
- `--judge` also asks Gemini (`summaries.model`) to grade the results, so you can check your `expected` lists (below).

**Before and after a change (`--compare-reports`).** Save a report before the change and another after it, on the same questions, then compare them:

```bash
python scripts/eval_search.py --json before.json     # then make the change and re-index
python scripts/eval_search.py --json after.json
python scripts/eval_search.py --compare-reports before.json after.json
```

For recall@10, MRR and passage hit@10, overall and per question type, it shows both scores, the change in points with a 95% interval, and which questions got better or worse. "No clear change" means the difference could be chance: the interval includes zero, or too few questions changed (the p-value is 0.05 or more); a group with fewer than 10 questions gets no interval. It runs no searches. It refuses reports with different questions (or different `expected` lists or quotes), and warns when the number of posts, the embedding model or the search settings differ.

**Data quality (`scripts/data_quality.py`).** Counts damaged or missing text in what search indexes, by comparing each post with its saved page: words run together, headings that reach no passage, passages without their parent headings, sections on the skip list that are still indexed, subtitles search can't see, and passages the re-ranker cuts short. It takes a couple of minutes, reads only local files and changes nothing. Run it before and after a change:

```bash
python scripts/data_quality.py --json quality-before.json   # planning a skip list? add --skip-headings FILE, one heading per line
python scripts/data_quality.py --before quality-before.json
```

It shows counts, and `--json` adds the affected post ids, never any post text.

**LLM judge (`--judge`).** For each question, Gemini grades the posts that any stage put in its top 10, plus your expected ones, from 0 (not relevant) to 3 (essential). It sees each post's title, summary and the passages search found. Grades are saved in `../leadership-coach-datasets/eval-judgments.yaml` (never committed) and reused, so later runs grade only new posts or reworded questions. The report adds:
- posts to consider adding to `expected` (graded 2–3 but not listed)
- expected posts the judge rates weak (0–1), worth a second look
- nDCG@10 per stage, a graded score that rewards the best posts ranking first

The judge only advises: you decide what goes in the file, and the swap check below keeps using your lists. The first run makes about one request per question per 12 posts (a few cents); delete the grades file to grade everything again.

**Answer evaluation (`--answers`).** This checks the answers, not just the search. For each question it runs a summaries search and a passages search, the way the `ask` prompt starts, and has Gemini (`search.answers.model`) write the answer from those results and the version 2 `ask` instructions, which link each post inline so citations can be checked. The eval keeps that version even when the live `ask` prompt changes, so runs stay comparable. A second Gemini call (`search.answers.judge_model`) lists the answer's claims and checks each against the passages it cites. The report gives, overall and per question type:
- **faithfulness:** the share of claims that the cited passages support
- **citations:** the share of linked posts that the searches actually returned
- **coverage:** the share of the question's relevant posts (your expected ones plus the judge's grade 2–3 posts) that the answer draws on
- **overall:** the judge's 0–3 grade

```bash
python scripts/eval_search.py --answers --dry-run           # the cost, nothing else
python scripts/eval_search.py --answers --label baseline    # answer and grade
python scripts/eval_search.py --compare baseline posts-15x2 # two runs side by side
```

The cost is shown before any search or Gemini call, as an upper bound: about $1.50 for 36 questions (the actual cost is usually lower). A run over `search.answers.max_tokens_per_run` needs `--yes`. Answers and grades are saved in `../leadership-coach-datasets/eval-answers/<label>.json` (never committed) and reused, so a second run with nothing changed costs nothing. Gemini stands in for your agent here, so compare runs with each other rather than reading the scores as your agent's quality.

A run costs a fraction of a cent (query embeddings only). While the file exists, `archive index --refresh` and `--swap` compare a new index version with the live one, and won't switch if it scores more than 2 points worse unless you pass `--force`.

### Search settings (`search:` in `config.yaml`)

| Setting | Default | |
|---|---|---|
| `enabled` | `true` | `false` skips indexing in `archive run` |
| `embedding_model` / `embedding_dimension` | `local:qwen3-embedding-0.6b-archive-v5` / `1024` | `local:<name>` or `gemini-embedding-2` (3072); the dimension follows the model when left out; changing either needs `archive index --refresh` |
| `local_model_path` / `local_batch_size` | `../leadership-coach-datasets/models/<name>` / `8` | the local model's folder, and texts per forward pass when indexing |
| `summaries.enabled` / `summaries.model` | `true` / `gemini-3.8-flash` | one summary per post, written at index time |
| `max_embed_tokens_per_run` / `summaries.max_tokens_per_run` | `1500000` each | spending ceilings; `--yes` goes over them |
| `chunk_words` / `chunk_overlap_words` | `300` / `50` | passage size |
| `heading_path` | `false` | `true` adds the headings above each passage ("Running meetings > Agendas") to keyword and semantic search, and keeps the heading of a short section that is merged into another. Results show the same heading as before. Run `archive extract` once first, so post files have their parent headings. Measured on one archive (855 posts): no clear change, and the right passage was found slightly less often, so it stays off |
| `skip_headings` | `[]` | sections to leave out of search, such as timestamps or references: any section with one of these headings, or under one. Whole headings are compared, ignoring case, accents and punctuation. Post files and summaries don't change, so changing the list costs nothing. Measured with two headings: 152 sections fewer, no clear change in search |
| `index_subtitle` | `false` | `true` also searches each post's subtitle, through its summary (needs `summaries.enabled`). Measured: no clear change, so it stays off |
| `candidates` | `100` | results taken from each of keyword and semantic search (was 50; with keyword weight 0.25 it measured +1 point for Gemini and +3 for the local model) |
| `rerank_top` / `rerank_timeout_seconds` | `20` / `20` | `rerank_top` applies only to `selection: rows` (the passages re-ranked there). Re-ranking takes ~0.15 s per passage on Apple Silicon (measured), about 6–7 s for the `posts` default; past the timeout a search returns unranked results with a note |
| `query_timeout_seconds` | `8` | after this, search uses keywords only |
| `bm25_boosts` | heading `2`, title `1.5`, body `1` | |
| `fusion_weights` | keyword `0.25`, semantic `2` | how much each list counts when combining (keyword was 1; at 0.25, keyword hits stop pushing meaning matches out of the top 10) |
| `max_per_post` | `3` | passages per post in one result list (plus one summary) |
| `selection` | `posts` | how results are chosen. `posts` groups passages by post and re-ranks the best 3 passages of the best 10 posts, so a search returns results from about 10 posts instead of 4 (measured: recall@10 0.71 → 0.84, nDCG@10 0.71 → 0.90, answers cite 57% → 70% of the relevant posts, p90 search 5.3 s → 7.4 s). Set `rows` to switch back to re-ranking the first `rerank_top` passages |
| `post_score` / `rerank_posts` / `rerank_rows_per_post` | `max` / `10` / `3` | for `selection: posts`: how a post is scored from its passages (`max` = its best passage; `sum_top3` found slightly more posts but ranked them worse), how many posts are re-ranked, and how many passages of each (plus its summary). More rows per post costs ~0.15 s each |
| `answers` | Flash, 10 results, 1.5M tokens | for the answer evaluation: `model`, `judge_model`, `thinking_level`, `results_per_search`, `max_tokens_per_run` (over it a run needs `--yes`) |
| `source_min_score` | `0.5` | when you search every newsletter, one that's missing from the top results gets its best result in if the re-ranker scores it at least this (0-1); measured: it shows the other newsletter on 5 of 6 cross-newsletter eval questions (3 of 6 with the rule off) without lowering recall |
| `db_host` / `db_port` / `db_name` | `127.0.0.1` / `5433` / `archive` | |

## Development

```bash
pip install -r requirements-dev.lock && pip install --no-deps -e .   # pinned dev setup (same as CI)
pre-commit install     # ruff, ruff-format, mypy and the safety check before each commit

pytest                 # unit + integration tests; network and DNS are blocked except loopback
pytest -m slow         # the real-clock spacing test (CI runs everything)
pytest -m db           # search-database tests (need `docker compose up -d --wait db`; skipped otherwise)
ARCHIVE_API_TESTS=1 pytest -m api   # opt-in checks against the real Gemini API (needs GEMINI_API_KEY; never in CI)
ARCHIVE_MODEL_TESTS=1 pytest -m model   # opt-in check of the real local embedding model (needs the model folder; never in CI)
ruff check . && ruff format --check . && mypy   # lint, format, strict types (CI "lint" job)
python scripts/check_safety.py   # what CI runs to keep secrets and content out of the repo
```

Update the lockfile after changing dependencies: `pip-compile --extra dev --strip-extras --allow-unsafe -o requirements-dev.lock pyproject.toml`.

- Integration tests run the real CLI and HTTP stack against a fake Ghost site on `127.0.0.1`.
- CI jobs: `test` (unit, Python 3.11 and 3.12), `integration` (`db` tests against the compose database), `coverage` (unit + integration combined, branch coverage, fails under 95%), `lint`, `safety`. `main` requires all of them.
- Fixtures are rebuilt from pages saved in `data/inspect/` (git-ignored) with `python scripts/make_fixtures.py`.
- Specs live in `openspec/specs/`. The original design, low-level design and plan are in `openspec/changes/archive/2026-10-31-add-newsletter-archive/`.

**Never commit** `.env`, anything under `data/` or the archive folder, or real article text. See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

## License

The code is [MIT](LICENSE). It archives content only for the subscriber's own reading; the archived posts belong to their author and must not be shared or published.
