# Quickstart: how to prove it works

`uv run pytest`; no network, no devices.

1. **The setting** (US1): a new folder reads priority 50; set 2 in the window: `http_config.txt` holds
   `priority=2` after a restart; a file holding `priority=0` reads as 50 and the action log says why; the hint
   beside the field names 1-99.
2. **The uploads** (US1): with a stubbed transport, record a crossing: the finish upload carries `priority`.
   Change the priority with no crossing: after it settles, the finish stream is sent again with a new revision
   and the lines of the file it last sent -- and the groups stream only if it was sent to this target before.
   Hold the arrow from 50 to 1: one upload. Change the point from 0 to 3 step by step: nothing is sent.
3. **Another target** (R2): a groups file never sent with today's token, a new token and priority 2: the groups
   stream is not sent; the point changed to 3, or the device id made anew, then priority 2: nothing is sent until
   the next mark. Change the priority while an upload is in flight, or set it back: the answer records the number that
   upload carried, and the check after it sends the current one; an upload carrying another number that timed out, or
   whose answer a close dropped, leaves it unknown and it is sent again, at start too. With the priority untouched
   and the network gone, nothing more is sent than today; offline, a failed re-send waits its pause, no loop. All
   crossings deleted on purpose, then a new priority: the empty stream carries it.
4. **No network, a restart, a stick pulled out** (R2): a priority change is tried again with a growing pause and
   reaches the site when it is back; the action log says each try. Change it offline and restart: it is sent at
   start. Pull out the stick holding the results file: the re-send waits, and no empty snapshot is sent.
5. **The sidecars** (FR-007): at start beside an existing results file and an existing groups file, also when
   started from another working directory; after the first crossing of a new file
   chosen mid-session; after "Save group" beside the groups file; type a new results path letter by letter: one
   sidecar, beside the file that exists; two changes a moment apart: one file with the last values; make the
   folder read-only: crossings go on being written, the log says so once, the write is tried again; close the
   window then: it closes within two seconds. The tests leave `data/` untouched.
6. **Nothing else changes** (SC-002): a meeting where nobody touches the setting writes the same results and
   groups files as before, byte for byte, and sends what it sent before plus the field.
