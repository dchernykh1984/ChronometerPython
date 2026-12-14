# Implementation Plan: A timing device says its own priority

**Branch**: `docs/source-priority-spec` | **Date**: 2026-12-14 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/004-source-priority/spec.md`

**Status**: A plan only, made at the maintainer's word of 2026-12-14. No code is written until they say so.

## Summary

The chronometer gets one more site setting, its priority -- a whole number 1-99, 50 by default, a smaller one
the more trusted. It sends it with every upload of its three streams, sends again the streams it already sent to
the event when the number changes, and writes it into a sidecar beside its results file and its groups file, `results.source.txt` and
`groups.source.txt`, so that a meeting run from files, without the site, has priorities too. Crossings, their
files and their format do not change (constitution I, V). The sidecar's format is the protocol generator's
contract, shared with the phone chronometer and the photo finish (FinishProtocolGeneratorPython
`specs/002-source-priorities/contracts/local-sources.md`); the upload's field is the site's (cycling-site
`specs/447-online-judge/contracts/timing-streams.md`). Decisions in [research.md](research.md), the settings and
files in [data-model.md](data-model.md), the exchanges in [contracts/](contracts/), the proofs in
[quickstart.md](quickstart.md).

## Technical Context

**Language/Version**: Python, PySide6, run through `uv` (the program as it is).

**Primary Dependencies**: none new.

**Storage**: `data/http_config.txt` gains `priority` and, for each stream, what its last successful upload carried
(`sent_finish`, `sent_group`, `sent_priority_finish`, `sent_priority_group`); two sidecar files beside the results
and groups files.

**Testing**: pytest with the 90% gate; a Qt-level test through the `win` fixture for the setting; no network
(the upload functions are called with a stubbed transport, as today). The `win` fixture -- and
`tests/test_sources_window.py`, which builds the window without it -- stubs the sidecar writer before the window is
built, so the start's write never touches the repository's `data/` (`_data_untouched`).

**Target Platform**: Windows, macOS, Linux, portable builds.

**Project Type**: desktop application.

**Performance Goals**: none new: one more field in a request, one small file written on a change.

**Constraints**: a crossing is on disk before anything else happens to it, and nothing this feature does can
delay or lose one (constitution II); the judge is never blocked (III).

**Scale/Scope**: one setting, three uploads, two sidecars.

## Constitution Check

*GATE: passed before Phase 0; re-checked after Phase 1 -- no violations.*

| Principle | How the plan keeps it |
| --- | --- |
| I. Crossings only | The chronometer only says how far it is trusted; choosing between sources is the protocol generator's. |
| II. A crossing is never lost | The sidecar is written apart from the results file and after it; a sidecar that cannot be written is a line in the action log, and crossings go on being written. |
| III. The judge is never blocked | Uploads stay on their worker threads; the sidecar is a small one-step write on a change, not on every crossing. |
| IV. Files are the source of truth | The priority is kept in `http_config.txt` and in the sidecars; the network only carries it. |
| V. Formats are a shared contract | No line, separator or time format changes; the sidecar is the shared contract of the generator, written by every timing program alike. |
| VI. One folder per event | The setting lives in the event's folder; the sidecars beside the event's files. |
| VII. Behaviour is proven by tests | Each slice names its tests; the window's change has its Qt-level test. |
| VIII. Plain, attributable history | One-line commits, a pull request, no AI credit. |

## Project Structure

### Documentation (this feature)

```text
specs/004-source-priority/
  spec.md
  plan.md               this file
  research.md
  data-model.md
  quickstart.md
  contracts/
    upload.md           the priority in the three uploads
    sidecar.md          what the chronometer writes beside its files
  checklists/requirements.md
```

### Source Code (repository root)

```text
app/models.py           + `priority` in the site settings, with its default and its check
app/http_io.py          + `priority` in the three uploads
app/device_files.py     + the sidecar's name, beside the existing side files
app/source_file.py      new: the sidecar's text, written in one step (results_file.write_in_one_step), and its
                        writer thread: the latest request a file, one file at a time
app/priority_resend.py  new, Qt-free: what a stream's last upload carried, the four conditions, the pauses
app/main_window.py      + the "Priority" field beside the point in the site's box, with its hint; the settle
                        timer, the start check and the retries calling priority_resend; the upload's own values
                        handed back with its answer; the writer waited for at close
specs/app/chronometer.md   the Files and Site exchange sections
tests/                  test_models (setting), test_http_io (payload), test_priority_resend (conditions, pauses),
                        test_source_file (sidecar, writer), a Qt test
```

**Structure Decision**: two small Qt-free modules, the sidecar's and the re-send's rules; the rest is a field more
where the settings and the uploads already are.

## The order of work

One pull request: the setting, the uploads and the sidecars belong together -- a priority the site has and the
files lack would give a run from files another result than a run through the site. It can be merged before the
site has the field (the site ignores an unknown field) and before the generator reads it (a sidecar no program
reads is harmless).

## Complexity Tracking

No violations to justify.
