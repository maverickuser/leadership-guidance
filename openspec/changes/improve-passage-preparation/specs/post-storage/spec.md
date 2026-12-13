## MODIFIED Requirements

### Requirement: Post JSON schema
Each `{source}/posts/{slug}.json` SHALL contain exactly these fields:
- `schema_version` (2)
- `id` (`{source}/{slug}`)
- `source` (the source id)
- `url`, `title`, `subtitle` (string or null), `author`
- `published_date` (`YYYY-MM-DD`)
- `categories` (list of strings), `word_count` (int), `summary`
- `sections` (list of `{heading: string|null, level: int, text: string, parents: list of strings}`), `text`
- `links` (list of `{text, url}`)
- `content_hash` (sha256 hex of `text`)
- `fetched_at` (UTC ISO 8601)
- `status` (`ok` | `partial`)

Every file MUST validate against this schema, except that a file written before `parents` existed stays valid without it and is read as having no parents. Version-1 files (the old layout) SHALL be accepted only by `archive migrate`.

#### Scenario: Valid output
- **WHEN** a post is stored
- **THEN** its JSON validates against the schema, `content_hash == sha256(text).hexdigest()`, and `id` equals its folder's source id, a `/`, and its file name without `.json`

#### Scenario: File from before parent headings
- **WHEN** a version-2 file has sections without `parents`
- **THEN** it validates, and its sections are read with no parents

### Requirement: Idempotent re-runs
Re-runs SHALL create no duplicate entries, and a post's JSON SHALL be rewritten only when its `content_hash`, its `categories` or its sections' headings, levels or parents change (or `--refresh` is passed).

#### Scenario: Unchanged post
- **WHEN** `archive extract` runs twice on the same raw HTML
- **THEN** the second run does not rewrite the post file (its modification time is unchanged)

#### Scenario: Changed post
- **WHEN** a refreshed raw HTML yields different text
- **THEN** the post file is rewritten with the new `content_hash` and the manifest is updated

#### Scenario: Categories changed, text unchanged
- **WHEN** re-discovery adds a category to a post whose text is unchanged and `archive extract` runs
- **THEN** the post file is rewritten with the new `categories` and the same `content_hash`

#### Scenario: Parent headings added, text unchanged
- **WHEN** a stored post has no `parents`, its text is unchanged and `archive extract` runs
- **THEN** the file is rewritten once with `parents` and the same `content_hash`, and a second run does not rewrite it
