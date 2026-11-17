# Clubs and shared sport rules

[简体中文](CLUBS.zh-CN.md) · [Administrator guide (Chinese)](ADMIN_GUIDE.zh-CN.md)

## Access and responsibilities

- **Club administration, `/admin`**: select a club and enter its independent administrator password. Manage that club's members, venues, sessions, registrations, bots, groups, events and messages.
- **Platform administration, `/platform`**: use a separate password to create, configure, archive or restore clubs, reset club passwords, assign club administrators and maintain shared sport rules.
- **Chat administrators**: select approved members through the club's “Administrators” action or assign club roles in its existing role page. Chat roles do not create individual web administrator accounts.

An existing installation becomes the default badminton club. Its password, callbacks, identifiers and business history remain valid. The platform administrator can rename it.

Set `ROBORT_PLATFORM_ADMIN_PASSWORD` in the private deployment environment for an independent initial platform password. If absent, the original club password works for the first platform login, which requires a **different platform password** before any club management is permitted. Subsequent password changes are independent.

## Create and archive

1. Open **Platform → Clubs → New club**.
2. Provide a name, supported sports, primary sport and independent club password.
3. Enter the club to configure venues, sessions and bots, and import or approve members.
4. Return to platform administration to select approved members as club administrators.

Removing a club archives it: login, callbacks and scheduled tasks stop, while business history remains available for restoration. Resetting a password invalidates existing club administrator sessions.

![Platform administration](../app/static/guide-images/clubs-platform-desktop.png)

## Boundaries

Membership, groups, ratings and roles are shared across a club's venues and bots. Another club has an independent member directory, even when a chat account participates in both.

Each bot belongs to one club and one current group. A group may contain multiple bots, all owned by the same club. Physical bot/group claims remain reserved after disconnection or archival to protect historical routing. Editing an address does not transfer ownership.

Existing bot capabilities, venue/session scope, member conditions, feedback permissions and schedules continue inside each club. Message-center announcements reach only that club's connected groups, once per group.

## Sport rules

Sport rules are shared platform resources rather than copies tied to a club. Clubs may select multiple sports. Event creation selects a sport, rule preset and schedule format.

- Existing badminton formats, disciplines and gender constraints remain available.
- Generic **team round robin** and **team knockout** accept configurable team sizes of 1–20. At least two complete teams are required.
- A five-player air-volleyball practice preset includes configurable set counts, target/cap, winning margin and deciding-set target/cap. This is a club practice template, not complete federation-rule enforcement.
- Platform administrators can add generic team presets for other sports. Technical rules, basketball clocks and foul adjudication require sport-specific extensions.

For a club whose primary sport uses generic teams, send `@bot 组织比赛`, then `组队循环赛` or `组队淘汰赛`. The web interface can select any supported club sport.

Rule edits create a new version. Each event freezes its selected version and full preset snapshot. Later catalog edits cannot change historical events or scoring. Permitted event-level parameters can still be adjusted before drawing.

## Deployment and integration

One application service and port serve all clubs. Use one worker so scheduled delivery has a single owner.

```text
state/
  .env.local
  registry.sqlite3              default club authentication and bots
  workspace/business.sqlite3    default club business/history
  clubs.sqlite3                 platform authentication, clubs, ownership, rules
  clubs/<generated-id>/
    .env.local                  independent club settings
    registry.sqlite3
    workspace/business.sqlite3
    bots/
```

New club URLs start with `/c/<generated-id>/`, including `/admin`, APIs, registration/enrollment links and media. Bot callbacks use a shared entry point: the unique bot ID selects its owning club before token and group validation. Copy the generated address from the interface; previously issued club-prefixed callbacks still work. The default club retains its original URLs.

Each business API requires the destination club's session or valid club-scoped operational credential. Changing the URL does not authorize access. Administrator and member sessions use independent club cookies and paths.

New clubs do not inherit model keys, bot credentials, members or queued messages. Deployment endpoint allowlists can be reused; configure secrets separately within each club.

Back up and migrate the **entire state directory**, including the platform directory, club subdirectories and private environment files. A consistent backup requires pausing this application's writes or using the deployment backup procedure. Copying only the default business database is insufficient.

Platform APIs use `/platform/api/`, an authenticated `/platform/auth/login` session and `X-CSRF-Token` on writes. Operations include club list/create/update/archive, `restore`, `enter`, `password`, `members`, `admins`, and versioned `rules`. Club APIs expose `/api/club` and `/api/sport-rules` within the club URL prefix.
