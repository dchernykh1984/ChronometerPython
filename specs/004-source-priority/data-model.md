# Data model

## Site settings (`data/http_config.txt`, `key=value`)

| Key | Value | Rule |
| --- | --- | --- |
| site_url, token, device_id, point_number, rev_finish, rev_group | as today | |
| priority | whole number 1-99 | 50 by default; another value reads as 50 with a line in the action log |

## Sidecars

| File | Beside | Keys |
| --- | --- | --- |
| `<results stem>.source.txt` | the results file | device_id, priority, stream=crossings, point |
| `<groups stem>.source.txt` | the groups file | device_id, priority, stream=groups |

The names follow `app/device_files.side_file`: `results.txt` gives `results.source.txt`, `finish.day1` gives
`finish.day1.source.txt`. The format is FinishProtocolGeneratorPython's
`specs/002-source-priorities/contracts/local-sources.md`.
