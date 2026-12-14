# Feature Specification: A timing device says its own priority

**Feature Branch**: `docs/source-priority-spec`

**Created**: 2026-12-14

**Status**: Draft. A specification only. The maintainer, 2026-12-14: "we only analyse, clarify and write the
specification now; then a plan, and only then the building. Do not go on to building without my direct word."

**Input**: The maintainer, 2026-12-14, in cycling-site issue
[#447](https://github.com/dchernykh1984/cycling-site/issues/447) ("Online judge") and their answers of the same
day. The marks of several timing sources meet in FinishProtocolGenerator: a chronometer and its backup, chips, a
light beam, and soon the crossings the site counts from the riders' phone tracks. Each source gets a priority:
with several judges, whom to believe first and who is the backup. Of two marks of one rider's crossing the
generator keeps the more trusted source's.

**Decisions (the maintainer, 2026-12-14)**:

- Every source's priority is set by the organizer or judge, a smaller number the more trusted, with a default.
- The tracks' priority is set on the event's page on the site; every other source's in the program that makes
  its marks -- this one among them.
- Equal priorities work as today. Which source is trusted more is the user's to say.
- Second round, the same day: the default is one number for every timing program, 50, the tracks' on the site
  being larger; the priorities work without the site too -- with local files and FTP --, so the chronometer
  writes its priority into its files as well; the photo finish will send its crossings to the site by itself.

The rule is shared with the phone chronometer (ChronometerAndroid, its `specs/002-source-priority/`), which
refers to this specification; the site's part is cycling-site `specs/447-online-judge/`, the generator's
FinishProtocolGeneratorPython `specs/002-source-priorities/`.

## User Scenarios & Testing

### User Story 1 - The judge says how far this chronometer is to be trusted (Priority: P1)

Beside the site's address, the token and the control point the judge sets the chronometer's priority, a whole
number. The chronometer sends it to the site with everything it uploads, and the site hands it to the generator
with the chronometer's marks. Left alone, the setting has its default and a meeting timed as today gives today's
results.

**Why this priority**: It is the whole feature on this program's side.

**Independent Test**: Set the priority to 2 and record a cutoff: the upload of the finish times carries 2; set
it to 5: the next upload carries 5, with no new cutoff needed. A chronometer never touched uploads the default.

**Acceptance Scenarios**:

1. **Given** a priority set, **When** the chronometer uploads finish times, control point times or group
   starts, **Then** each upload carries it.
2. **Given** the priority changed with marks already sent, **Then** the chronometer uploads again, so the site
   holds the new number without waiting for the next mark.
3. **Given** a site that does not know the field, **Then** the upload succeeds as today.
5. **Given** a meeting run without the site, **Then** the files the chronometer writes carry its priority, and
   a protocol generator that does not know of it reads them as today.
4. **Given** the program restarted, **Then** the priority is the one set.

---

### User Story 2 - A backup chronometer beside the main one (Priority: P2)

Two judges time one line, each with a chronometer and the event's token. The main one is set to 1 and the backup
to 2; the generator makes the results from the main one's marks and takes the backup's only where the main one
has none.

**Why this priority**: It is what the priority is for; it is seen in the generator, not here.

**Independent Test**: With both set and both uploading, the site's answer for the line names each device with
its number.

**Acceptance Scenarios**:

1. **Given** two chronometers of different priorities on one line, **Then** the site lists each device's marks
   with its priority.

### Edge Cases

- A priority that is no whole number, or out of the range, typed into the setting.
- "New competition": the priority stays, as the site's address and the token do.
- The priority changed while the site cannot be reached.
- One chronometer timing by hand and by its beam or chips at once: its marks share its priority.

## Requirements

### Functional Requirements

- **FR-001**: The chronometer MUST have a priority setting: a whole number from 1 to 99, a smaller one the more
  trusted, kept with the site's settings and through a restart.
- **FR-002**: The setting's default MUST be 50, the same in every timing program: a meeting where nobody sets
  anything has equal priorities and works as today.
- **FR-003**: Every upload of finish times, control point times and group starts MUST carry the priority.
- **FR-004**: A change of the priority MUST be uploaded without waiting for the next mark.
- **FR-005**: A site that ignores the priority MUST be served as today.
- **FR-006**: The setting MUST refuse what is no whole number of the range, and say why.
- **FR-007**: The chronometer's own files MUST carry its priority, so that a meeting run from local files or
  FTP has priorities as one run through the site has; an older version of the protocol generator MUST still
  read the files.
- **FR-009**: The chronometer MUST say the time zone its marks are written in, with its priority
  [NEEDS CLARIFICATION: the protocol generator counts its delay in UTC (the maintainer: races cross several
  time zones) and must know each source's zone. Is a chronometer's clock always in the event's zone, which the
  site knows, or does each device say its own? Assumed: each device says its own].
- **FR-008**: All of one chronometer's marks MUST share its priority, whatever made them -- a hand, its beam,
  its chips.

### Key Entities

- **Priority**: this chronometer's number, a setting; a smaller one the more trusted.

## Success Criteria

- **SC-001**: A judge sets the priority in under a minute without reading a manual.
- **SC-002**: A meeting where no chronometer's priority is touched gives the results it gives today.
- **SC-003**: After a change of the priority the site names the new number within a minute, with a link.

## Assumptions

Each stands until the maintainer confirms it (asked 2026-12-14).

- A priority is of the chronometer, not of each mark: the line `number#time#action#` stays as it is, and the
  priority travels beside the lines.
