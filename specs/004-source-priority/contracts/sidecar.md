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

- In one step, with its sync, beside the file it describes, named after it (`side_file`).
- When the program starts with the file, when the file's path changes, and when the priority, the device id or
  the point changes; never on a crossing.
- A failure is one line in the action log; the next change writes it again.
