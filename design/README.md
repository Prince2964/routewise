# RouteWise design

The approved design for the web console. This is Direction 3, "Map as canvas", reviewed and approved for #28 on 2026-11-18.

- **Stitch project:** [RouteWise — Design System v2](https://stitch.withgoogle.com/projects/10516028685550444140). It holds the source screens, their generated HTML, and the design system notes ("RW v2 · 3 Map as canvas (chosen)").
- **This folder:** exported screenshots (2× retina PNG) and the logo. The PNGs are a visual reference. Build from the tokens and rules below, not by measuring pixels.

## Screens

| File | Stitch screen (ID) | Built in |
|---|---|---|
| [01-login.png](screens/01-login.png) | Login v2 (`fa89b13b6e8843fb9e4fd009488cf193`) | #28 |
| [02-live-ops.png](screens/02-live-ops.png) | Live Ops (final v2) (`b56d448e2b1549ba994a85ba889c1727`) | #17 (the shell from #28) |
| [03-live-ops-tablet.png](screens/03-live-ops-tablet.png) | Live Ops · Tablet v2 (`92795cc92085429aa17dba684255b243`) | #17 |
| [04-route-planner.png](screens/04-route-planner.png) | Route Planner v2 (`6f62c1fb87dc4903bfb898d5ce579cea`) | #13, #14 |
| [05-orders.png](screens/05-orders.png) | Orders (`f6ee399839594185a6e1b4038b9e8808`) | #11 |
| [06-vehicles.png](screens/06-vehicles.png) | Vehicles (`ef69744abc0d4f8fad6a464f8189ee96`) | #10 |
| [07-drivers.png](screens/07-drivers.png) | Drivers (`8bc0298b17bf4748b6d43f83ba970500`) | #10 |
| [08-analytics.png](screens/08-analytics.png) | Analytics (`581c568af94c48c188b72193c93b96c0`) | #19 |
| [alternatives/live-ops-control-room-dark.png](screens/alternatives/live-ops-control-room-dark.png) | Live Ops · Direction 2 · Control room (`de6525889c1848a2a85d93463481ea16`) | Not scheduled; a possible night / wall-screen mode |

The live data in the screens (Okhla Hub, 186 orders, the drivers and vehicles) is demo content.

## Two layouts, one product

- **Map layout** (Live Ops, Route Planner): the map fills the screen edge to edge, and the UI floats above it on panels.
  - **Panels:** white at 96% opacity with a 16px background blur, 14px radius, and soft shadow `0 8px 24px rgba(28,25,23,.10)`. No borders.
  - **Spacing:** panels sit 16px from the edges and 16px apart, and never overlap.
  - **Map content** stays in the free area between panels. Nothing important sits underneath a panel.
- **Content layout** (Orders, Vehicles, Drivers, Analytics, Settings): page background `#F7F5F2`, white cards (same radius and shadow), and 24–32px page padding.
- **Shared by both:**
  - **Icon dock:** a slim 56px floating dock on the left, in one fixed order:
    1. logo at the top
    2. Live Ops
    3. Orders
    4. Route Planner
    5. Vehicles
    6. Drivers
    7. Analytics
    8. Settings at the bottom

    The active item is a teal `#0F766E` icon on `#F0FDFA`. Hovering shows a dark tooltip.
  - **Top-right cluster:** depot select and avatar. The user menu opens below it and never covers page content.
  - **Tablet** (1024px wide): the same dock, a compact KPI ribbon, an alerts pill instead of the alerts panel, and touch targets of at least 44px.

## Tokens

### Colour

| Role | Value | Notes |
|---|---|---|
| Brand (buttons, links, teal text, active) | `#0F766E` | White text on it is 5.5:1 |
| Brand hover | `#115E59` | |
| Brand subtle (active backgrounds) | `#F0FDFA` | |
| Brand accent (non-text only) | `#0D9488` | The timeline's "now" line, selection outlines, map highlights. Never for text: white on it is only 3.7:1 |
| Text primary | `#1C1917` | |
| Text secondary | `#57534E` | The lightest grey allowed for text |
| Dividers | `#E7E5E4` | Decorative only |
| Secondary button border | `#D6D3D1` | |
| Page (content layout) | `#F7F5F2` | |
| Surface | `#FFFFFF` (96% on the map) | |
| Map | land `#F4F1EC`, roads `#FFFFFF`, water `#D6E4EA` | Area labels get a 3px white halo |
| Danger button | `#B91C1C` | |

### Status

Every status is shown as a pill with an icon and a label. Colour is never the only cue.

| Status | Text / icon | Background | Icon |
|---|---|---|---|
| On time | `#15803D` | `#F0FDF4` | clock-check |
| Delayed | `#B45309` | `#FFFBEB` | clock-alert |
| Failed | `#B91C1C` | `#FEF2F2` | x-circle |
| Completed | `#57534E` | `#F5F5F4` | check-circle |

Alert severity uses the same colours: delays and overspeed are amber, failures are red.

### Route colours (light map, in this order)

| R1 | R2 | R3 | R4 | R5 | R6 | R7 | R8 | R9 | R10 |
|---|---|---|---|---|---|---|---|---|---|
| `#EC4899` | `#4D7C0F` | `#075985` | `#EA580C` | `#9333EA` | `#3B82F6` | `#86198F` | `#115E59` | `#3730A3` | `#0891B2` |

- **Why these:** we searched candidate colours for the most distinct set, excluding the red, amber, green and grey families so no route can be mistaken for a status. On a light map the closest pair of routes is ΔE 25 apart, the closest route to a status colour is ΔE 21, and every colour has at least 3.1:1 contrast.
- **Always numbered:** every route chip, van marker and timeline bar shows its number (R1…R10). This is what keeps routes distinguishable for colour-blind users; colour alone can't do that for 10 routes.
- **More than 10 routes:** reuse the colours from R1 with a dashed line.
- **Dark map:** Direction 2 has its own palette, kept with that screen in Stitch. Only build it if night mode is scheduled.

### Type

Inter throughout. Use tabular figures (`font-variant-numeric: tabular-nums`) for km, times, counts and rupee amounts, and right-align numbers in tables.

| Token | Size / line height | Weight |
|---|---|---|
| Page title | 26 / 32 | 800 |
| Section title | 15 / 22 | 600 |
| KPI number | 28 / 32 | 700, tabular |
| Body, table text | 13–14 / 20 | 400 |
| Label | 12 / 16 | 500 |

Formats: rupees as `₹48,250` (Indian digit grouping), times in 24h IST (`14:20`), distances as `642 km`.

### Shape and spacing

- **Spacing grid:** 8px.
- **Radius:** 8px on controls, 14px on panels and cards.
- **Buttons:** 36px tall.
  - **Primary:** teal fill.
  - **Secondary:** white, with a `#D6D3D1` border.
  - **Ghost:** no fill or border.
  - **Danger:** `#B91C1C`.
- **Focus ring:** always visible.

### Day timeline (map layout)

- **Axis:** hour labels on their own row, never covered by the bars.
- **Bars:** one per van, in its route colour, with its route number on the left. Solid shows what's done, a 35% tint shows what remains, and small ticks mark stops.
- **Now line:** a `#0D9488` line at the current time, with a time chip above the label row.

## Logo

Drawn once as SVG. Use these files everywhere; don't redraw the mark.

| File | Use |
|---|---|
| [logo/routewise-mark.svg](logo/routewise-mark.svg) | App icon, favicon, the dock |
| [logo/routewise-mark-mono.svg](logo/routewise-mark-mono.svg) | Takes `currentColor`; for inline use on coloured backgrounds |
| [logo/routewise-lockup.svg](logo/routewise-lockup.svg) | Mark plus wordmark, on light backgrounds |
| [logo/routewise-lockup-light.svg](logo/routewise-lockup-light.svg) | Mark plus wordmark, on dark backgrounds |

The mark is a route: an S-shaped path through three stops, with the last stop (the destination) the largest. In the lockups the wordmark is live Inter 700 text, so in the app render it as HTML text next to the mark rather than embedding the SVG text.

## Known fixes (apply in code, not in Stitch)

The screens were approved with these known differences. The build follows this README where they disagree.

1. **Logo:** Stitch drew a different glyph on most screens. Use the SVGs above.
2. **Dock order:** varies between screens. Use the single order in "Two layouts, one product".
3. **Live Ops:** the KPI ribbon's secondary lines wrap ("142 / delivered"). Keep each KPI on one line, shortening the caption if needed.
4. **Vehicles:**
   - add a Status column (Active / Inactive)
   - drop the "ID #VH-…" chip
   - show each vehicle's real capacity, not 200 units / 750 kg for every row
5. **Drivers:** demo data only. Karan Mehta's default vehicle is DL-1LA-1120, and Rahul Saini has none.
6. **Analytics:**
   - replace the "+34% avg" chip with "34% fewer km" (no plus sign)
   - route chips use the same solid style as the other screens
7. **Map labels:** never under a route line, a marker or a panel edge. Give them a white halo.

## Out of scope on purpose

| Idea | Decision |
|---|---|
| Replaying the day on the timeline | Phase 2 issue; needs stored GPS history from #17 |
| Fleet utilisation | Phase 2 analytics issue |
| Notifications bell | No; alerts live on Live Ops |
| Telematics indicator | No, until vehicle telematics in Phase 3 |
