# Research: decisions of the plan and their reasons

Facts about the program are from its code on 2026-12-14 (main 6524a65).

## R1. Where the setting lives

- **Decision**: `priority` in `data/http_config.txt`, beside `device_id` and `point_number`, 50 by default
  (`_HTTP_CONFIG_DEFAULTS` in `app/models.py`); a value that is no whole number of 1-99 reads as 50 and is a line
  in the action log. On the window: a spin box "Priority" (1-99) beside "Device id" and "Point", with a hint that a
  smaller number is more trusted and that equal numbers on every device change nothing.
- **Why**: it is a property of this device on this event, as the device id and the point are; the event's
  folder keeps it (constitution VI).
- **An older version** that opens the folder keeps its own keys only and writes the file without `priority`:
  the priority is then 50 again. Said in the spec's file description.

## R2. The uploads

- **Decision**: `upload_finish_times`, `upload_remote_points` and `upload_group_times` send `priority` beside
  `device_id`. A change of the priority -- or of the device id or the point, which the sidecar also names --
  uploads both streams again at once, with new revisions and the same lines: the site keeps a priority that comes
  with a larger revision (cycling-site `contracts/timing-streams.md`). An upload that fails is reported as today.
- **Why**: FR-003, FR-004.

## R3. The sidecar

- **Decision**: beside the results file, `side_file(results_path, "source")` -- `results.source.txt` --, and
  beside the groups file `groups.source.txt`, each `key=value`: `device_id`, `priority`, `stream` (`crossings` or
  `groups`) and, for the results file, `point` (FinishProtocolGeneratorPython
  `specs/002-source-priorities/contracts/local-sources.md`). Written in one step (`write_in_one_step`, with its
  sync) when the program starts with a results or a groups file, when either path changes, and when the
  priority, the device id or the point changes.
- **Why**: FR-007: a meeting run from files has priorities as one run through the site has. The existing
  convention for files beside the results file (`results.chip_reads.txt`) names it; a referee copies the pair.
- **Never in the way of a crossing**: the sidecar is a file of its own; writing it never touches the results
  file; a failure is a line in the action log and is tried again at the next change (constitution II).
- **Without a device id** (the site never set up) the sidecar still names the priority and the stream, the
  device id empty: the generator then names the device by its folder.

## R4. The time of a mark

Unchanged: local standard time and the summer hour as today; no zone is added (the maintainer, 2026-12-14).
