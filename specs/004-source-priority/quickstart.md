# Quickstart: how to prove it works

`uv run pytest`; no network, no devices.

1. **The setting** (US1): a new folder reads priority 50; set 2 in the window: `http_config.txt` holds
   `priority=2` after a restart; type 0 or 100: refused with the reason.
2. **The uploads** (US1): with a stubbed transport, record a crossing: the finish upload carries `priority`;
   change the priority with no crossing: both streams are uploaded again, revisions raised, lines the same.
3. **The sidecars** (FR-007): `results.source.txt` and `groups.source.txt` appear beside their files with the
   device id, the priority, the stream and the point; change the point: the results sidecar follows; make the
   folder read-only: the action log says so, crossings go on being written.
4. **Nothing else changes** (SC-002): a meeting where nobody touches the setting writes the same results and
   groups files as before, byte for byte.
5. **With the generator** (US2, in FinishProtocolGeneratorPython): copy two chronometers' results files with
   their sidecars into the finish stream's folder; the generator keeps the smaller priority's marks.
