# Contract: the priority in the uploads

The site's side: cycling-site `specs/447-online-judge/contracts/timing-streams.md`.

- `POST /api/v1/finish-times/`, `/remote-points/`, `/group-times/`: the body as today and `"priority": <1..99>`,
  sent when the stream is sent today.
- A change of the priority, once settled, sends again each stream already sent to this event's site and token
  whose site-side priority differs, with `client_revision` raised and the same items; a failure is tried again
  with a growing pause (research R2).
- A change of the device id or the point sends nothing by itself.
- A site that does not know the field ignores it; the answer is read as today.
