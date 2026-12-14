# Data model

## Site settings (`data/http_config.txt`, `key=value`)

| Key | Value | Rule |
| --- | --- | --- |
| site_url, token, device_id, point_number, rev_finish, rev_group | as today | the priority's field beside `point_number` in the site's box (R1) |
| priority | whole number 1-99 | 50 by default; another value reads as 50 with a line in the action log |
| sent_finish, sent_group | text | a digest of the site, the token, the device id, the point (results) and the file's path the stream's last successful upload carried, with its revision and its number of lines (R2) |
| sent_priority_finish, sent_priority_group | whole number, empty | the priority that upload carried; emptied when an upload carrying another starts -- unknown until a success (R2) |

## Sidecars

| File | Beside | Keys |
| --- | --- | --- |
| `side_file(results, "source")` | the results file | device_id, priority, stream=crossings, point |
| `side_file(groups, "source")` | the groups file | device_id, priority, stream=groups |

`results.txt` gives `results.source.txt`, `finish.day1` gives `finish.day1.source.txt`, `finish` gives
`finish..source.txt`; the generator pairs each back with its file (FinishProtocolGeneratorPython
`specs/002-source-priorities/contracts/local-sources.md`).
