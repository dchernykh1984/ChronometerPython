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
- Written in one step on a worker thread: after the file's first write of a run (results) or on "Save group"
  (groups), and one second after the priority, the device id, the point or a path last changed, for a file that
  exists. Never on a crossing.
- A failure is tried again two seconds on, and said once in the action log.
