# Contract: what the chronometer writes beside its files

The format is FinishProtocolGeneratorPython's `specs/002-source-priorities/contracts/local-sources.md`, shared by
every timing program. The chronometer writes:

```text
results.source.txt                      groups.source.txt
device_id=0f6b1c9e-...                  device_id=0f6b1c9e-...
priority=50                             priority=50
stream=crossings                        stream=groups
point=0
```

- Named by `side_file` after the file it describes, beside it.
- `device_id` as the generator's contract asks: `#` and line breaks dropped, at most 64 characters.
- To give the protocol generator a device by hand, copy the results file with its sidecar, not the whole data
  folder: the results and groups files side by side there are two pairs, which it refuses.
- Written in one step by a writer thread of its own, one file at a time, with the values current when it writes: at
  start for each file that exists, results and groups; after every write of the results file -- a sidecar that
  holds the values already is left as it is --, or on "Save group" (groups); one second after the priority, the device
  id, the point or a path last changed, for a file that exists. A crossing never waits for it.
- A failure on the disk is tried again two seconds on; one otherwise is not; either is said once in the action
  log, until a write of that file succeeds. At close the pending writes get one
  last try; the close waits two seconds at most.
