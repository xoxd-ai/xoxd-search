# Private index

Linear: TIN-8889. Design only. Nothing in this note is built.

Jess's words, TIN-8889, 2026-11-30: "Add private index".

The reading in this note: a personal index of files and photos that one
signed-in person can search from the same search page. Nobody else sees its
results, and nothing from it reaches the public result cache or the typeahead.

Every open choice is marked **Question for Jess**.

## Shape

| Part | What it does | Where it runs |
|---|---|---|
| File store | Holds the files and photos. The index never moves or edits them | Existing storage, read-only to the indexer |
| Indexer | Walks the store, extracts text and metadata, asks for embeddings, writes index rows | A job in the cluster, off the request path |
| Index database | Holds one row per file or chunk: owner, path, text, vector | PostgreSQL with pgvector, apart from the cache database |
| Private engine | A SearXNG engine that queries the index for the signed-in owner | Inside the search pod |
| Sign-in | Proves who the visitor is | The SSO provider, in front of the private route |

## Where files live

The files stay where they are. The indexer reads them in place and stores
only derived data: extracted text, a thumbnail reference, metadata and
vectors. A result links to the file through a route that checks the owner
again before it serves any byte.

The index is a second copy of the content in another form. Extracted text and
vectors can reveal what a file says. The index database needs the same care
as the files: encryption at rest, backups with the same access rule and
deletion when the file goes.

Open choices:

- **Question for Jess:** which store is the source? The candidates are a
  directory on the rack's storage, an S3 bucket, or a synced folder from a
  laptop or phone.
- **Question for Jess:** is this for her alone at first, or for several
  people each with their own index? The design below keeps an owner on every
  row so either works.
- **Question for Jess:** do photos come from a phone library, a camera
  import folder or an existing photo application?
- **Question for Jess:** may the index keep extracted text, or only vectors
  and metadata? Text gives keyword search and snippets. Vectors alone give
  less and leak less.

## Indexer

The indexer is a job, not part of the search application. It runs on a
schedule or on a file change event.

1. List the store and compare each file's size, modified time and content
   hash with the index. Skip files that have not changed.
2. Extract text by type: plain text and Markdown as they are, PDF and office
   documents through a text extractor, photos through EXIF metadata.
3. Split long text into chunks.
4. Ask the embedding gateway for one vector per chunk.
5. Write the rows in one transaction per file. Delete the rows of files that
   are gone.

The content hash is the key. A file that moves keeps its vectors, and the
same file under two owners is embedded once. This fits the GloriousFlywheel
measure: one execution per distinct content, and the second asker gets the
stored answer.

Photo search by what a photo shows needs an image embedder or a caption
model. That is a second model on the gateway and a larger decision than text.
The first version can index photos by EXIF date, place and file name only.

Open choices:

- **Question for Jess:** which file types come first?
- **Question for Jess:** photo search by content, or by date, place and name
  only at first?
- **Question for Jess:** is text recognition wanted for scans and
  screenshots? It needs another model.
- **Question for Jess:** where may the indexer run? Capacity on honey gates
  other work today.

## Embedding path

Text chunks go to the models switch at `POST /v1/embeddings`, the same route
the result cache uses. The space is bge-m3, `bge-m3-q8_0`, 1024 dimensions,
halfvec with an HNSW cosine index. A query to the private index is embedded
once in that space and can reuse the vector the result cache already asked
for.

Rules that carry over from the cache:

- The indexer has its own caller row on the switch, apart from
  `searxng-cache`, so its load and its key are separate.
- Every row records its model. A different model needs a new column and a
  migration, never a swap in place.
- File content leaves the indexer only for the in-cluster switch. No file
  text goes to a third-party API.
- The switch must not log request bodies from this caller.

The typeahead's small space, `multilingual-e5-small` in migration 0003, is not
used here. Private queries never enter the typeahead.

Open choices:

- **Question for Jess:** is bge-m3 the space for private text, or should the
  private index have its own model?
- **Question for Jess:** which image model, if photo content search is
  wanted? No model is downloaded until she names one.

## Access control

Every index row carries an owner id. Every query filters by the signed-in
owner. Three layers enforce it:

1. **Route.** The private engine answers only on a route behind sign-in. A
   request with no valid session never reaches it.
2. **Query.** The engine takes the owner from the verified session. It never
   takes it from a request parameter. Every SQL statement has the owner in
   its `WHERE` clause.
3. **Database.** Row-level security on the index table, keyed on a session
   setting the engine sets per connection. A statement that forgets the
   filter returns nothing.

File bytes and thumbnails are served by a route that runs the same check. A
result link is never a public URL and never a signed URL that outlives the
session by long.

Sharing between people is not in the first version.

Open choices:

- **Question for Jess:** private results in the same list as web results, or
  in their own category that the person selects?
- **Question for Jess:** is a private search also sent to the public engines?
  Typing a private phrase into a mixed search sends it to third parties. A
  private-only category avoids that.

## Staying out of the public cache

The public result cache, the typeahead and the asker counts are shared by all
visitors. A private result or a private query in any of them is a leak. The
design keeps them apart in five places:

| Shared thing | Risk | Guard |
|---|---|---|
| `searxng_cache` rows | A private result stored under a key any visitor can hit | The cache plugin skips lookup and store when the search includes the private category or a signed-in session |
| The semantic key | A public query near a private one answers with private rows | Same guard. A private search writes no vector to the cache table |
| Typeahead, prefix and neighbours | A private query offered to the next person | Private queries are never stored, so neither source can see them |
| Distinct asker counts in Valkey | A private query's digest counted | `counter.record` is skipped for private searches |
| The image proxy and its cache | A private thumbnail cached at the front | Private bytes are served with `Cache-Control: private, no-store` and do not pass through the shared image cache |

The index lives in its own database with its own credentials. The search
application's cache role has no grant on it. Two tests would hold the line. A
private search must leave `searxng_cache` and Valkey unchanged. A public
search must never return a row with an owner.

The page itself must also carry `Cache-Control: private, no-store` for a
signed-in response, so no proxy keeps it.

## SSO dependency

The private index cannot ship before sign-in exists for search.xoxd.ai. The
public search has no account today. What sign-in must give:

- A verified, stable subject id for each person. It becomes the owner id.
- A session the search pod can check on every request without a call out.
- A sign-out that ends the session at once.
- A way to gate one route while the rest of the site stays public and
  anonymous.

The usual shape is an OIDC provider with an authenticating proxy in front of
the private route only. The public routes stay outside it, so anonymous
search and the onion service are unchanged. The proxy passes the subject in a
header the pod trusts only from the proxy.

The onion service cannot offer the private index unless sign-in works there
too. The simple rule is that the private route does not exist on the onion
address.

Open choices:

- **Question for Jess:** which identity provider? The xoxd.ai client sign-in
  work (TIN-4435) may already name one. This note has not read it.
- **Question for Jess:** who can get an account? Her alone, invited people, or
  anyone who reads as local under the local free tier note?
- **Question for Jess:** is the private index part of a paid tier? The local
  free tier note asks what a paid tier would buy.

## Order of work

1. Sign-in for one private route, with an empty page behind it.
2. The index database, its migrations and row-level security, tested on a
   pgvector database.
3. The indexer for plain text and PDF from one store.
4. The private engine and the cache guards, with the two leak tests.
5. Photos by metadata. Photo content search after an image model is chosen.

Each step waits on the answers above. Step 1 depends on the identity provider
choice and nothing else in this repository.
