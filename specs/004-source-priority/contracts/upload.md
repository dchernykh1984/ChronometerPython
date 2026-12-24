# Contract: the priority in the uploads

The site's side: cycling-site `specs/447-online-judge/contracts/timing-streams.md`.

- `POST /api/v1/finish-times/`, `/remote-points/`, `/group-times/`: the body as today and `"priority": <1..99>`,
  sent when the stream is sent today.
- A change of the priority, once settled -- and at start, and after each answer --, sends again each stream whose
  last successful upload went to the current site, token, device id, point (the results stream) and file and
  carried another priority -- or whose priority is unknown since an upload carrying another started --, and none
  is in flight, with `client_revision` raised and the lines of that file as they are; a file missing waits, an
  empty one too unless the last upload was empty; a failure arms a growing pause, and a try not answered goes
  again as it went, `client_revision` and lines alike (research R2).
- A change of the device id or the point sends nothing by itself.
- A site that does not know the field ignores it; the answer is read as today.
