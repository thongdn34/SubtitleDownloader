# April subtitle matching benchmark

The desktop and hosted players use the same signals in **Best match**. A provider-confirmed video hash takes priority. For title searches, a different known release year or episode moves a result below compatible or incomplete metadata. Title, year, season and episode, and release filename evidence then rank the candidates. Trusted status, downloads and ratings break ties between results with the same evidence.

Filename parsing handles bracketed release groups, trailing movie years, and specials such as S00E03, 0x03, and Special 03. For names such as video_001.mp4, a hash match can still identify the video. If the hash returns no usable files, Subframe asks for the movie or series title. **Load more** ranks the combined list of results from the pages already loaded.

## Results

Each scored case has one or more known-good subtitle IDs. A top-three hit means at least one appears among the first three results on the first page. The benchmark also checks whether Subframe asks for a title in two deliberately ambiguous cases.

| Edition and revision | Top one | Top three | Ambiguous title prompts |
| --- | ---: | ---: | ---: |
| Desktop, March 7031154 | 3/13 | 4/13 | 0/2 |
| Hosted, March 7031154 | 3/13 | 4/13 | 0/2 |
| Desktop, April | 13/13 | 13/13 | 2/2 |
| Hosted, April | 13/13 | 13/13 | 2/2 |

The April editions returned identical subtitle order, match reasons, and title prompts across all 15 cases. The cases are synthetic and target known failure modes. Both APIs run normally, while a fixture provides the upstream data for the expected query. The results measure query construction and ranking on these cases. Live catalog coverage and the provider's ordering across pages require a separate measurement. Release year affects local ranking, so the broader upstream results remain available even when the filename year differs from the catalog year.

## Reproduce

From the repository root, run the shared fixture through the desktop search route and the Pages Function. Python 3.12, uv and Node 22 or later are required.

~~~sh
uv run --python 3.12 --no-project --with-requirements requirements.txt python scripts/subtitle_benchmark.py
~~~

To repeat the March comparison using the same cases, extract the earlier source into a temporary directory.

~~~sh
baseline=$(mktemp -d)
git archive 7031154 | tar -x -C "$baseline"
uv run --python 3.12 --no-project --with-requirements requirements.txt python scripts/subtitle_benchmark.py --checkout "$baseline"
rm -r "$baseline"
~~~

The existing Python and Node CI jobs replay the [shared fixtures](../tests/fixtures/subtitle-matching-benchmark.json) and check the query parameters, order, selected reason codes, and prompts. Fixtures contain titles and metadata only.
