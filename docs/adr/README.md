# Architecture decision records

An ADR records one significant decision: the context, what we chose and why, and what follows
from it. Once accepted, an ADR isn't rewritten. When a decision changes, a new ADR supersedes
the old one, and the old one's status is updated to point at it.

| # | Title | Status |
|---|---|---|
| [0001](0001-tenancy.md) | Tenancy with Postgres row-level security | accepted |
| [0002](0002-geocoding-provider.md) | Geocoding provider | proposed |
| [0003](0003-live-websocket-auth.md) | Live map WebSocket authentication with single-use tickets | accepted |
| [0004](0004-demo-hosting.md) | Hosting the public demo (India region) | accepted |

Next: 0005.

## Template

```markdown
# ADR NNNN: <title>

- **Status:** proposed | accepted | superseded by NNNN
- **Date:** YYYY-MM-DD
- **Issue:** #N

## Context
What forces are at play, and what problem needs a decision.

## Decision
What we chose, specifically enough to build from. Alternatives considered and why they lost.

## Consequences
What becomes easier or harder, follow-up work, and risks we accept.
```
