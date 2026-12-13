## ADDED Requirements

### Requirement: Heading paths
When `search.heading_path` is true (default false), each passage SHALL carry its heading path: its section's parent headings, outermost first, then its own heading. When sections were merged, that is the section the passage starts in. The path SHALL be embedded with the passage in place of the heading alone, and SHALL be matched by keyword search with the section heading's weight. The re-ranker's input and the heading shown in results SHALL stay the section's own heading. A path too long for the embedding input SHALL lose its outermost headings first, never the passage text.

#### Scenario: Found by a parent heading
- **WHEN** `heading_path` is on and a passage sits in "Agendas" under "Running meetings", without the word "meetings" in its text
- **THEN** a keyword search for "meetings" matches it, and the result still shows the heading "Agendas"

#### Scenario: Long section after a short one
- **WHEN** `heading_path` is on and a 15-word section "Pay" is merged into a 750-word section "Bonuses"
- **THEN** the passages after the first carry the path of "Bonuses"

#### Scenario: Setting off
- **WHEN** `heading_path` is off
- **THEN** passages, their embedding input and their keyword text are the same as before this setting existed

### Requirement: Skipped sections
The indexer SHALL leave out sections whose own heading, or any parent heading, matches an entry in `search.skip_headings` (default empty), comparing whole headings and ignoring case, accents and punctuation. Sections SHALL be skipped before small sections are merged. Post files SHALL NOT be changed, and the post's summary SHALL still be written from its full cleaned text, so changing the list costs no Gemini calls. If every section of a post would be skipped, the post SHALL be indexed in full and reported with a warning. The index summary SHALL give the number of sections skipped. The repository SHALL hold no site-specific headings.

#### Scenario: Timestamps skipped
- **WHEN** `skip_headings` lists "Timestamps" and a post has a section headed "TIMESTAMPS:"
- **THEN** no passage holds that section's text, and the post's other sections are indexed

#### Scenario: Longer heading kept
- **WHEN** `skip_headings` lists "References" and a post has a section headed "How to check references"
- **THEN** that section is indexed

#### Scenario: Nothing left
- **WHEN** every section of a post matches the list
- **THEN** the post is indexed in full, with a warning

### Requirement: Searchable subtitles
When `search.index_subtitle` is true (default false), a post's subtitle SHALL be searchable by keyword and by meaning through the post's summary row. It SHALL NOT be repeated in the post's passages or added to the summary text shown in results. A post with no subtitle SHALL be indexed as before. The stored summary SHALL be reused, so switching this on makes no Gemini summary calls.

#### Scenario: Match on the subtitle
- **WHEN** `index_subtitle` is on and only a post's subtitle holds the word "sabbatical"
- **THEN** a search for "sabbatical" finds that post's summary row, and the summary text returned is unchanged

## MODIFIED Requirements

### Requirement: Passages
The indexer SHALL split each cleaned post into passages along its `sections`. Sections shorter than 40 words SHALL be merged into the following section of the same post (or the previous one if last). A section longer than `search.chunk_words` (default 300) SHALL be split by packing whole paragraphs, then whole sentences, into windows of at most that many words, where each window after the first begins with trailing whole sentences of the previous window totalling at most `search.chunk_overlap_words` (default 50) words; a single sentence longer than the limit SHALL be split by words. When `search.heading_path` is on, a merged section's own heading SHALL be kept as a line of text in front of its words and counts towards the word limit. Sentence splitting SHALL use code in this repository, not a third-party library. Each passage SHALL have a stable id `{post_id}#{n}`, numbered from 0 in reading order. Splitting SHALL be deterministic, and any change to its output SHALL require a new chunker version.

#### Scenario: Long section
- **WHEN** a section has 700 words with default settings
- **THEN** it becomes 3 passages, none longer than 300 words, each after the first starting with at most 50 words repeated from the one before

#### Scenario: Tiny section
- **WHEN** a post has a 12-word section followed by a 200-word section
- **THEN** both are in one passage whose heading is the first section's heading

#### Scenario: Deterministic ids
- **WHEN** the same post is split twice
- **THEN** both runs produce identical passage ids and text

#### Scenario: Merged heading kept
- **WHEN** `search.heading_path` is on and a 12-word section "Agendas" is followed by a 200-word section "Notes"
- **THEN** both are in one passage whose heading is "Agendas", and the line "Notes" stands in front of the second section's text

### Requirement: Semantic index
The indexer SHALL embed every passage and post summary with the configured embedding model, using the post title and section heading (or heading path, when `search.heading_path` is on) as context together with the text, and SHALL store the vectors with their passages. By default the model SHALL be a local Qwen3-Embedding model loaded from a folder named in `config.yaml` and run on this machine, so indexing makes no embedding API calls. Google's `gemini-embedding-2` through the Gemini API SHALL remain available as a configured option. Queries SHALL be embedded with the same model and dimension as the store being searched, in that model's query form. For the local model the query form is the archive instruction ("Given a question, find passages from a leadership newsletter that answer it") followed by the query, and passages and summaries are embedded without an instruction. The model, its output dimension and its input format SHALL be recorded with each store.

#### Scenario: Every passage embedded
- **WHEN** indexing finishes with N passages
- **THEN** the store holds N vectors of the configured dimension, one per passage

#### Scenario: Local model needs no API key
- **WHEN** the configured model is the local one, `GEMINI_API_KEY` is not set and summaries are disabled
- **THEN** `archive index` embeds every passage and makes no Gemini call

#### Scenario: Store searched with its own model
- **WHEN** the live store was built with `gemini-embedding-2` and the configured model is the local one
- **THEN** queries against the live store are embedded with `gemini-embedding-2`, and queries against a store built with the local model use the local model

### Requirement: Change detection
For each post the indexer SHALL compute a fingerprint covering every input that affects its index entries: cleaned text and headings, title, URL, published date, categories, status, the boilerplate set's effect on the post, chunker version, chunk settings, the heading path, skipped headings and subtitle settings where they affect the post, embedding input format, and, when summaries are enabled, the summary model and prompt version. A later `archive index` SHALL re-index exactly the posts whose fingerprint changed or that are new, SHALL remove posts no longer in the archive, and SHALL reuse stored embeddings for any passage whose embedding input is unchanged. A new store SHALL be required only when the embedding model or dimension changes; `--refresh` SHALL force a new store.

#### Scenario: Nothing changed
- **WHEN** `archive index` runs twice with no post changes
- **THEN** the second run makes no embedding calls and reports every post as unchanged

#### Scenario: Title corrected
- **WHEN** a post's title changes but its text does not
- **THEN** that post's passages are rewritten with the new title and re-embedded

#### Scenario: Chunk setting changed
- **WHEN** `search.chunk_words` changes
- **THEN** all posts are re-split in the live store, and only passages whose text changed are sent for embedding

#### Scenario: Model changed
- **WHEN** `search.embedding_model` differs from the live store's model
- **THEN** `archive index` stops and says a new store is needed, unless `--refresh` is given

#### Scenario: Weekly run while a new store waits
- **WHEN** a store built with the new model waits for `--swap`
- **THEN** weekly runs keep updating the live store with its own model and say the new store is waiting

#### Scenario: Upgrade with the new settings off
- **WHEN** the new version first runs with `heading_path`, `skip_headings` and `index_subtitle` at their defaults and no post's extracted text has changed
- **THEN** every post is reported as unchanged and nothing is re-embedded

#### Scenario: Skip list changed
- **WHEN** "Timestamps" is added to `search.skip_headings` and 30 posts have such a section
- **THEN** only those 30 posts are re-indexed
