# Quickstart: how to prove it works

`uv run pytest`; no network, no devices.

1. **The setting** (US1): a new folder reads priority 50; set 2 in the window: `http_config.txt` holds
   `priority=2` after a restart; a file holding `priority=0` reads as 50 and the action log says why.
2. **The uploads** (US1): with a stubbed transport, record a crossing: the finish upload carries `priority`.
   Change the priority with no crossing: after it settles, the finish stream is sent again with a new revision
   and the same lines -- and the groups stream only if it was sent to this site and token before. Hold the
   arrow from 50 to 1: one upload. Change the point from 0 to 3 step by step: nothing is sent.
3. **A laptop from last week** (R2): a groups file never sent with today's token, a new token and priority 2:
   the groups stream is not sent.
4. **No network** (R2): a priority change is tried again with a growing pause and reaches the site when it is
   back; the action log says each try.
5. **The sidecars** (FR-007): after the first crossing `results.source.txt` is beside the results file with the
   device id, the priority, the stream and the point; after "Save group" `groups.source.txt` is beside the groups
   file; type a new results path letter by letter: one sidecar, beside the file that exists; make the folder
   read-only: crossings go on being written, the log says so once, the write is tried again.
6. **Nothing else changes** (SC-002): a meeting where nobody touches the setting writes the same results and
   groups files as before, byte for byte, and sends what it sent before plus the field.
