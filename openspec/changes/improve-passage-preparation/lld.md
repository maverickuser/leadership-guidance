# Low-level design: improve passage preparation

Builds on the approved `design.md`. Everything in section 1 was measured on 13 Dec 2026, offline and read-only, unless stated otherwise.

## 1. Measured facts

| Fact | Value | How |
|---|---|---|
| Posts, passages, summaries | 855, 16,572, 855 | live generation 2 |
| Posts with joined words | 312 (1,621 places by the detector in §8; 1,643 by counting the words the fix adds) | all saved pages |
| Same detector on the prototype fix | 0 posts, 0 places | all saved pages |
| Characters changed by the fix, other than whitespace | 0 | old and new text compared with whitespace removed |
| Headings lost | 301 with no text of their own, 463 merged away | extractor and chunker run over all posts |
| Headings under another heading | 3,957 of 9,630, in 431 posts | all saved pages |
| Non-content passages | 264 in 84 posts | four heading patterns, live index |
| Passages the re-ranker cuts short | 661 of 17,427 rows, median 16 tokens over | its own tokenizer, 20-word question, 464 tokens of room |
| Recall@10 / MRR (returned), 20 Nov, 839 posts | synthetic 0.83 / 0.58, human 0.85 / 0.80 | `results/v5A-*` |
| p90 search time, 20 Nov | 7.9 s / 7.8 s | same |
| Weekly run | Saturdays 12:00, re-extracts every post | launchd job, run log of 12 Dec |

## 2. Extraction (`extract.py`, `models.py`)

```python
# models.py
@dataclass
class Section:
    heading: str | None
    level: int
    text: str
    parents: list[str] = field(default_factory=list)   # outermost first

# extract.py
BREAK_TAGS = frozenset({"lb", "br", "item", "li", "list", "ul", "ol", "p", "quote", "blockquote",
                        "row", "tr", "cell", "td", "th", "div", "section"})
def _join(parts: Iterable[str | None]) -> str          # None marks a break; squashes whitespace
def _xml_text(el) -> str                               # lxml tree from trafilatura
def _soup_text(node: Tag) -> str                       # BeautifulSoup tree, same rule
def _code_text(el) -> str                              # line breaks become "\n", nothing squashed
```

- **Rule:** walk the tree in document order and emit a break before and after every element in `BREAK_TAGS`. Everything else is inline and emits only its text.
- **Where it applies:** `_xml_text` in `sections_from_trafilatura`, and `_soup_text` in place of every `get_text(" ")` and heading `get_text()` in `sections_from_soup`. Code blocks use `_code_text`.
- **Parents:** `_SectionBuilder.heading(text, level)` pops open headings whose level is at or below the new one, records what is left as the new section's parents, then pushes the heading. `build()` still drops sections with no text.
  - A skipped level (`h2` then `h4`) is fine: the `h4`'s parent is the `h2`.
  - A heading with no words is ignored, as today.
- **Unchanged:** `build_sections`' word-count check, `text`, links, metadata and boilerplate prefixes.

## 3. Post files (`schema.py`, `store.py`)

- The section schema gains an optional `"parents": {"type": "array", "items": {"type": "string", "minLength": 1}}`. `SCHEMA_VERSION` stays 2.
- `_stored_fields(path)` returns a third value: the list of `(heading, level, parents)` per section, with a missing `parents` read as `None`, so it never equals a list. `run_extract` adds it to the `unchanged` check.
- **Effect:** the first extraction rewrites all 855 files once (46 MB, local). The next run rewrites none.

## 4. Settings (`config.py`, `config.example.yaml`, README)

| Setting | Type | Default |
|---|---|---|
| `search.heading_path` | bool | `false` |
| `search.skip_headings` | list of strings | `()` |
| `search.index_subtitle` | bool | `false` |

- `skip_headings` is taken out of the mapping before the generic `_coerce` loop, as `bm25_boosts` is, and parsed by a helper shared with `_parse_prefixes`. Error: `search.skip_headings must be a list of non-empty strings`.
- An entry that normalises to nothing (`"---"`) is rejected with the same message.
- The example file shows `# skip_headings: ["Timestamps", "References"]`, which are generic words and not site text.

## 5. Preparation (`search/prepare.py`, new, pure)

The steps between a post record and its passages move out of `Indexer` into one module, so the indexer and the data quality report can't drift apart.

```python
def boilerplate_by_source(posts, s: SearchConfig) -> dict[str, Boilerplate]
def matching_sections(sections, skip_headings) -> tuple[int, ...]    # positions on the skip list
def split_passages(sections, s: SearchConfig) -> list[Chunk]
def fit_path(title: str, path: Sequence[str]) -> str   # drops outermost headings until title + path
                                                       # fit EMBED_PREFIX_CHARS; cuts the last one if needed
```

- `search.models.Section` gains `parents: tuple[str, ...] = ()` and a `path` property (`parents + (heading,)`, without the `None`). `Post.from_record` reads it.
- `Boilerplate.clean` builds sections with `dataclasses.replace`, so parents survive it.
- `planner.Prepared` gains `skipped` (positions) and an `indexed` property (`sections` without them). `sections` stays what the summary reads, so no summary key changes when the skip list does.
- **All matched:** nothing is skipped, and the post is reported: "every section of <post id> is on search.skip_headings; indexed in full".

## 6. Passages (`search/chunking.py`)

```python
def merge_small_sections(sections, min_words=40, *, heading_path=False) -> list[Section]
def chunk_sections(sections, chunk_words=300, overlap_words=50, *, heading_path=False) -> list[Chunk]
# Chunk gains: path: tuple[str, ...] = ()
```

- **`heading_path=False`** gives exactly today's passages. The golden files don't change, and `CHUNKER_VERSION` stays 2.
- **`heading_path=True`:**
  - The same sections merge as today. The 40-word test counts body words only, not heading lines.
  - When sections merge, the shown heading is the first one's (the next one's if the first has none, with no line added), as today.
  - Each later section's text starts with a paragraph holding its path, minus the leading headings it shares with the section before it. After "Pay > Bonuses", a merged "Pay > Equity" adds the line "Equity", and "Hiring > Loops" adds "Hiring > Loops". A section with the same path as the one before adds nothing.
  - A passage's path is that of the section its new text starts in, so later passages of a long section keep their real headings even when a short section was merged in front.
  - A passage over 4,000 characters (a list of links) is embedded with only its own heading, as today, so a longer path can't push it over the local model's 2,048-token limit.
  - That line is an ordinary paragraph for packing, so it counts towards `chunk_words`.
- `versions.py` gains `HEADING_PATH_VERSION = 1`. New golden files pin the output with the path on.

## 7. Indexer and fingerprint (`search/indexer.py`, `search/fingerprint.py`, `search/embeddings.py`)

- **Embedding input:** `_inputs` passes `fit_path(title, chunk.path, chunk.text)` as the heading argument of the existing `input_format(model).passage`, when the path is on. The formats themselves don't change.
- **Rows:** `_passage_row` gains `search_heading: str | None`, the text to fold into that column. Passages pass the path or the heading; summaries pass the subtitle or `None`. The `heading` column is unchanged.
- **Subtitle:** `_summary_text(p, summary)` returns `summary` or `subtitle + "\n" + summary`, and feeds only the embedding input. Both writers (`_write_post` and `_write_summary`) and the summary-only path use it, so they can't differ.
- **Fingerprint:** `fingerprint_payload` adds a key only when it changes this post's rows:

| Key | Added when | Value |
|---|---|---|
| `heading_path` | the setting is on and a section has parents, or a merge hides a heading | `[HEADING_PATH_VERSION, [path, …]]` |
| `skipped` | at least one section was skipped | the positions of the skipped sections |
| `index_subtitle` | the setting and summaries are on, and there is a subtitle | `true` |

- `sections` in the payload stays the full cleaned list. With the settings off the JSON is byte-identical to today's. A test compares against fingerprints frozen from the current code.
- **Report:** `IndexReport` gains `sections_skipped` and `all_skipped`, shown in the summary lines when not zero.

## 8. Data quality report (`search/quality.py`, `scripts/data_quality.py`, new)

```
python scripts/data_quality.py [--config config.yaml] [--json out.json] [--before earlier.json] [--no-tokenizer]
```

- **Reads:** saved pages, post files and config. It opens no database connection and no network connection, and writes only the `--json` file.
- **Joined words** (independent of §2): copy the cleaned page body, put spaces around every block tag and `<br>`, and take its words as the reference. An extracted word counts as joined when it isn't a reference word and equals 2 to 4 neighbouring reference words run together.
- **Headings:** for each heading on the page, look for it (normalised) in the post's passage headings, paths or heading lines. Missing ones are counted as "lost", once per post, unless they are in a skipped section or the boilerplate filter removed all their text. Measured 13 Dec 2026: 650 in 368 posts, and 22 with the path on (9 have no text under them, 13 the extractor drops).
- **No parent:** passages whose heading always sits under another one on the page, but that don't carry it.
- **Skip list:** sections that match it and are still indexed, including ones merged into another passage. The before-run passes the planned list with `--skip-headings FILE`, one heading per line.
- **Subtitle:** posts with one, when `index_subtitle` is off or there is no summary setting.
- **Cut short:** the pair text built by `format_pair` with a 20-word question, counted with the re-ranker's tokenizer from the local cache. If it isn't there, the line says "not measured".
- **Output:** a table per source and in total, with `before → after` when `--before` is given. `--json` adds the affected post ids. No post text in either.
- **Speed:** about 2 minutes with 6 worker processes.

## 9. Evaluation (`search/evaluate.py`, `search/compare.py`)

- **Quote:** `Question.quote: str | None = None`. `load_questions` checks that it is a non-empty string of at most 300 characters.
- **Passage hit@10:** `quote_found(quote, texts)` compares with all whitespace removed, over the first 10 returned results of kind `passage`. `Outcome.passage_hit: bool | None` is `None` without a quote.
- **Report:** the printed report gains a "passage hit@10" line, overall and per type, when any question has a quote.
- **JSON additions:**
  - per question: `type`, `passage_hit`, whether semantic search and re-ranking ran, and `sha256` (of the question, its type, expected posts and quote, so an edited `expected` list also counts as a different question);
  - per report: `posts`, `passages` and `settings`, which holds the search settings that affect results and no host, path or key.
- **Comparison:** `eval_search.py --compare-reports BEFORE.json AFTER.json` (`--compare` already means answer runs).

```python
def paired_interval(diffs: Sequence[float], resamples=10_000, seed=20261213) -> tuple[float, float, float]
def compare_reports(before: dict, after: dict) -> Comparison      # .lines(), .to_dict()
```

  - The interval is the 2.5th and 97.5th percentiles of the resampled means, with numpy, so the same files always give the same numbers.
  - Verdict: "better" when the interval is above 0, "worse" when below, and in both cases only if a sign-flip test on the paired differences gives p < 0.05; otherwise "no clear change". The test is needed because the interval is too narrow when few questions change: 4 won and 0 lost always clears zero, but chance gives that 1 time in 8. At least 6 questions have to change. Fewer than 10 questions in a group: the scores and the won and lost lists are shown, with no interval or verdict.
  - Questions are matched on id and `sha256`. Any difference: exit 1, "these reports used different questions; run both on the same file".
  - Older JSON without the new fields: exit 1, "re-run the evaluation to save a newer report".
  - Different post counts, model or settings: a warning that names each difference. A changed preparation setting is listed as a note, because that is what is being tested.

## 10. Errors

| Situation | What happens |
|---|---|
| A page that can't be parsed | As today: that post fails and the others carry on. The quality report lists it as "not checked". |
| A post file without `parents` while `heading_path` is on | It is indexed with the heading alone. The index summary says "N posts have no parent headings yet; run `archive extract`". |
| A path too long for the embedding input | Shortened by `fit_path`, never an error. |
| A quote that is in no returned passage | A miss, not an error. |
| The copy's config points at the live database | The setup script refuses (§11). |

Messages hold post ids and settings, never post text or secrets.

## 11. The measurement copy (private folder, not in the repo)

`experiments/2026-12-passage-preparation/` in the datasets folder:

```
config.yaml       db_name: archive_prep, output_dir: ./data, local_model_path: the live model folder
.env              link to the repo's .env
data/<source>/    posts/ and manifest.json copied; raw/ linked
data/models       link to the live models folder
questions/        targeted.yaml, controls.yaml, plus links to the two existing sets
results/          <version>-<set>.json and quality-<version>.json
run_step.sh       extract → index → quality → the evals, for one version
```

- **Setup:** `pg_dump` of the live database (a new file in `backups/`), then a restore into `archive_prep` with the same roles and grants.
- **Guard:** `run_step.sh` stops unless `db_name` is `archive_prep` and `output_dir` is inside the experiment folder. It calls only `extract` and `index`, and asks before any run whose dry run estimates a Gemini cost above $0.
- **Versions:** A is today's `main`. B is the extraction branch. C to E are that branch with the settings added to this `config.yaml`.
- **Timing:** the Mac is kept awake with `caffeinate`, no coach searches run meanwhile, and nothing starts if it could overlap Saturday 12:00.
- **Estimated time:** about 25 min of evals per version for the 191 set, 5 for the human set and 20 for the targeted set, plus up to 45 min of embedding. The whole sequence is about 6 hours, mostly unattended.

### Targeted questions
- `gen_targeted.py` picks posts at random with a fixed seed: 90 heading cases, 30 joined-word cases and 40 controls, at most one per post and none from posts the human set expects.
- Gemini gets the section's text from the saved page and returns one question and one quote as JSON.
- **Kept only if:** the quote is on the page once whitespace is ignored; it is 6 to 40 words; the question shares no 5-word run with the page; and it isn't a near-match of an existing question. Rejects are replaced up to a fixed number of calls.
- **Frozen** after you review 20 of them: the file's hash goes in the results table.

## 12. Deciding

| Step | Compared with | Must hold |
|---|---|---|
| B, C | A and the previous version | quality counts at target; recall@10 down no more than 2 points on either set against A; synthetic MRR down no more than 3 points; p90 ≤ 8 s |
| D | the previous version | all of the above, and passage hit@10 on the 120 affected questions is "better" |
| E | the last version kept | the B and C limits, and synthetic recall@10 and MRR not below the last version kept |

- Controls: a "worse" verdict on the 40 controls is brought to you, whatever the rest says.
- Only the human set over its limit: the changed questions are brought to you, and you decide.
- The results table goes in `tasks.md` and the PR body as numbers only, with no questions or post text.

## 13. Testing

- **Unit:**
  - Extraction: line breaks, nested lists, two paragraphs in a quote, a partly bold word, code, both paths. Parents: empty `h2`, skipped level, back to a higher level.
  - Property (Hypothesis): for random nested markup, the new text equals the old with whitespace removed, and every word of the markup appears as its own word.
  - Store: a file without `parents` is rewritten once, then left alone.
  - Chunking: the path-off output equals the golden files, the path-on output has its own, and no words are lost by merging.
  - Fingerprint: equal to frozen values with the settings off; only affected posts change with each one on.
  - Skip list: whole-heading match, child of a skipped heading, everything matched.
  - `fit_path`, config errors, `quote_found`, `paired_interval` (fixed seed, all equal, one question), and refusal of mismatched reports.
  - The quality report finds a planted defect of each kind in fixtures, and its detector fails the old `_xml_text` and passes the new one.
- **Integration (`db`):**
  - A parent-heading word finds the passage, and the result still shows the short heading.
  - A subtitle word finds the summary row, and the text returned is unchanged.
  - Adding a skip heading re-indexes only the posts that have it, with no summary calls (the fake counts them).
  - An index built by the current code stays fully "unchanged" under the new code with the settings off.
- **Coverage:** at least 95% on new modules. Fixtures stay structure-only, with filler text.

## 14. Rollout (each step needs your go-ahead)

1. Merge the measurement and settings PRs. The next weekly run should report the old posts as unchanged.
2. Create the copy, then run version A.
3. Write the targeted questions (Gemini, about $0.15), and review 20.
4. Run B (Gemini, about $1.60, dry run first), C, D and E. Review the results table.
5. Back up the live database. Copy the new `summary_cache` rows from the copy: `INSERT … ON CONFLICT DO NOTHING`.
6. Merge the extraction PR, then run `archive extract` and `archive index --dry-run`. It should show about 312 changed posts and 0 summaries to write; stop if it doesn't. Then run `archive index`.
7. Add the settings that passed to the live `config.yaml`, and run `archive index` again (free).
8. Score the live index once and compare it with the same version on the copy. A difference of more than 1 point means something is wrong: stop and look.
9. Drop `archive_prep` when you say so.

**Avoid the weekly run:** steps 5 to 7 happen on one day, not on a Saturday.
