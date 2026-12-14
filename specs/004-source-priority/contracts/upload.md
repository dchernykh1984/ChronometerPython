# Contract: the priority in the uploads

The site's side: cycling-site `specs/447-online-judge/contracts/timing-streams.md`.

- `POST /api/v1/finish-times/`, `/remote-points/`, `/group-times/`: the body as today and `"priority": <1..99>`.
- A change of the priority, the device id or the point: both streams are uploaded again with
  `client_revision` raised and the same items.
- A site that does not know the field ignores it; the answer is read as today.
