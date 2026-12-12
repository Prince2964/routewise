# RouteWise Driver

The driver app (#15): Expo SDK 58 with expo-router. Drivers sign in with their phone number and
a 6-digit code, in हिंदी or English.

| Where | What |
|---|---|
| `app/` | Routes (expo-router). `_layout.tsx` shows `login` when signed out and the app when signed in (`Stack.Protected`). |
| `src/api/client.ts` | API client: adds the access token, refreshes once on a 401 (one refresh at a time, because refresh tokens rotate), signs out when the refresh is refused. Errors are `ApiRequestError` with the API's `code`. |
| `src/auth/` | `tokens.ts` (the login in expo-secure-store), `AuthProvider.tsx` (`useAuth()`), `phone.ts` (Indian mobile numbers to E.164). |
| `src/i18n/` | `en.json`, `hi.json`, i18next setup. Language: the driver's choice (saved on the phone), else Hindi if the phone is in Hindi, else English. |
| `src/today/` | Today's route: `TodayProvider` (`useToday()`: fetch with the ETag; refresh on start, on pull, and on return to the app at most every 10 s; one request at a time; withdrawn detection), `cache.ts` (the route kept on the phone), `model.ts` (times, rupees, progress, the Google Maps link). |
| `src/outbox/` | What the driver did, saved on the phone and sent when it can be (#16): `outbox.ts` (the engine), `store.ts` (SQLite), `OutboxProvider` (`useOutbox()`, `useRouteView()`), `overlay.ts` (the route with unsent actions applied). |
| `src/location.ts` | Where the phone is, for an action: at most 3 s, never blocking. |
| `src/screens/` | Screens and their tests: `LoginScreen`, `TodayScreen` (the route, Start route, empty, withdrawn, offline and unsent states), `StopScreen` (details, Navigate, Call, Couldn't deliver), `FailedScreen` (the reason and note). |

## Rules

- **Every string goes in `en.json` and `hi.json`.** `src/i18n/i18n.test.ts` fails if an English
  key has no Hindi translation, or if the `{{placeholders}}` differ. A native reader reviews
  `hi.json` before the pilot.
- **Never show the server's English.** Map the error `code` to an `errors.*` key
  (`src/screens/errors.ts`).
- **Tokens only in secure-store**, never in plain storage or logs.
- **No refresh loops.** Nothing that `TodayProvider`'s effects depend on may change when a
  refresh changes state (keep what `request` reads in refs). `TodayProvider.test.tsx` checks
  there are no requests while idle for 60 s.

## Outbox (#16)

Start route and Couldn't deliver go through the outbox (`src/outbox/`):

- Each action gets a client UUID and is saved in SQLite **before** the screen changes. The
  route shows it at once ("On the road", the stop as Failed, with "Waiting to send").
- Sent one at a time, in order. No network, 5xx or 429: retried with backoff (5 s doubling to
  5 min), and straight away when the app comes back to the foreground or the network returns.
  An expired login pauses it until the driver signs in again; nothing is lost.
- Any other refusal marks the action "Not sent" with the reason (for example "it was already
  recorded as delivered"). It blocks only that stop (or, for Start, that route); the driver
  removes it with "OK, remove it".
- **Sign-out is blocked** while anything is unsent: "N updates not sent yet. Connect to the
  internet first."
- Location: the last known position, or a fresh one within 3 s; none if location is off. It
  never holds up an update. Permission is asked once, at Start route.
- The server keeps the first answer per client ID, so a resend (after a crash or a lost reply)
  is always safe, and marks updates that arrive over an hour late as "synced late".

## Offline

The last `/v1/driver/today` answer is kept in SQLite (expo-sqlite, the app's private storage),
one row per driver:

- On start it's shown at once, then refreshed with its ETag. With no signal the screen says
  "Offline. Showing the route from 9:42 AM."
- A route that's gone when the app next reaches the server is shown as **withdrawn**, even if
  the app was closed in between.
- It holds customer names, phones and addresses, so it's deleted **when the day ends** (in the
  org's timezone; a route from another day is never shown) and **at sign-out**, including when
  the login expires.
- Env vars the app reads start with `EXPO_PUBLIC_` and are declared in `env.d.ts`.

## Commands

```sh
pnpm --filter @routewise/driver dev         # Expo dev server (port 8081)
pnpm --filter @routewise/driver test        # jest-expo unit tests (also in CI)
pnpm --filter @routewise/driver typecheck
```

On Windows, run Expo from PowerShell. Under Git Bash, Metro mangles the path to `app/` and
bundling fails ("None of these files exist: ..\..\..\E:\...").

## Testing on a phone over Wi-Fi

The phone and the PC must be on the same Wi-Fi network. Install **Expo Go** from the Play Store
(it must support SDK 58).

1. **Your PC's Wi-Fi IP** (PowerShell):
   `Get-NetIPAddress -InterfaceAlias Wi-Fi -AddressFamily IPv4 | Select IPAddress`.
2. **Make the Wi-Fi network Private:** Settings > Network & internet > Wi-Fi > *your network* >
   Network profile type > Private network. Or, in an admin PowerShell:
   `Set-NetConnectionProfile -InterfaceAlias Wi-Fi -NetworkCategory Private`.
3. **Open ports 8081 (Expo), 8000 (API) and 8333 (photo storage)**, private networks only
   (admin PowerShell, once):

   ```powershell
   New-NetFirewallRule -DisplayName "RouteWise Expo 8081" -Direction Inbound -Protocol TCP -LocalPort 8081 -Action Allow -Profile Private
   New-NetFirewallRule -DisplayName "RouteWise API 8000"  -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private
   New-NetFirewallRule -DisplayName "RouteWise S3 8333"   -Direction Inbound -Protocol TCP -LocalPort 8333 -Action Allow -Profile Private
   ```

4. **Run the API on all interfaces** (in `api/`, with `pnpm infra:up` running):
   `python -m app --host 0.0.0.0`. Check it from the phone's browser: `http://<IP>:8000/health`.
5. **Point the app at it:** in `apps/driver/.env` (copy `.env.example`), set
   `EXPO_PUBLIC_API_URL=http://<IP>:8000`. Delivery photos go from the phone straight to photo
   storage, so also set `S3_PUBLIC_URL=http://<IP>:8333` in the **root** `.env` (the API reads
   it) and restart the API. Create the photo bucket once: `python -m app.cli storage-bootstrap`
   in `api/`.
6. **Start Expo:** `pnpm --filter @routewise/driver dev`, then scan the QR code with Expo Go.
   Restart Expo after changing `.env` (press `r` isn't enough: stop and start it).
7. **Sign in as a demo driver:** run `python -m app.cli seed-demo` once, then enter
   `9000021002` (Suresh Yadav, the demo org's 2nd driver). The API's console shows a line
   `otp sms (console sender, not sent)` with `code=`: type that code. (If `DEMO_LOGIN_PHONE` is
   set in `.env`, that number signs in with `DEMO_LOGIN_CODE` instead and logs no code.)

### Seeing a route

`python -m app.cli seed-demo --publish` (in `api/`) publishes today's demo plan and gives Suresh
Yadav (`9000021002`) a route. Sign in as him and the app shows his stops. Run it again the next
day (plans are per day), or whenever you want a fresh route.

- **Navigate** opens Google Maps with turn-by-turn directions to the stop's pin (or its
  address when it has no pin). **Call customer** opens the dialler (the demo numbers are
  invented: don't call them).
- **Withdrawn:** with the app open on Suresh's route, unpublish the plan in the console
  (Route Planner) or give his route to another driver, then pull to refresh: the app says the
  route was withdrawn. (This needs the app to have seen the route since it started; PR 4 keeps
  it across restarts.)
- **Empty:** sign in as a driver with no route (after unpublishing, or before `--publish`).

### Trying Start route and Couldn't deliver

1. `python -m app.cli seed-demo --publish` (in `api/`): Suresh's route is published and not
   started.
2. Sign in as Suresh (`9000021002`). The summary card has **Start route**: tap it (allow
   location if you like). It shows "On the road".
3. Open a stop, tap **Couldn't deliver**, pick a reason (try "Other reason" without a note:
   it asks for one), and save. The list shows the stop as Failed.
4. Offline: turn on airplane mode, fail another stop. It shows "Waiting to send", and Sign out
   says "1 update not sent yet". Turn airplane mode off: it's sent within seconds.

### Low-end phone check

The pilot phones are 2–3 GB Android phones. Before the pilot, check on a real one, or on an
emulator: Android Studio > Device Manager > a Pixel 4 with Android 10 (API 29), RAM set to
2048 MB under Advanced settings. Install Expo Go from the Play Store on it.

| Check | Pass |
|---|---|
| Cold start (app closed, open it) to the route on screen | under 5 s on Wi-Fi |
| Scroll a 25-stop route fast, top to bottom | no blank rows, no stutter you'd notice |
| Open a stop, Navigate, come back from Google Maps | the route is still there, no reload spinner, one request in the API log |
| Turn on airplane mode, close and reopen the app | the route shows, marked offline |
| Leave it open 10 minutes, watch the API log | no requests while idle |
| Android Settings > Apps > Expo Go > memory, after the checks | under about 250 MB |

### Can't connect?

- **Same Wi-Fi?** The phone must be on the PC's network, not mobile data or a guest network.
  Turn mobile data off while testing.
- **Private network?** On a Public profile, Windows drops the incoming connections even with the
  firewall rules (they're Private only). Check with `Get-NetConnectionProfile`.
- **Firewall rules?** `Get-NetFirewallRule -DisplayName "RouteWise*"`. Some antivirus suites
  have their own firewall: allow the ports there too.
- **Router client isolation?** Many routers (and most office, hotel and guest networks) stop
  devices from talking to each other ("AP isolation", "client isolation"). If
  `http://<IP>:8000/health` doesn't load on the phone, turn it off in the router settings or use
  a phone hotspot with the PC connected to it.
- **IP changed?** The router can give the PC a new IP (after a restart or a new day). Check it
  again, update `.env` and restart Expo. If the QR code shows a different IP from step 1 (Docker
  and WSL add network adapters), start Expo with
  `$env:REACT_NATIVE_PACKAGER_HOSTNAME="<IP>"; pnpm --filter @routewise/driver dev`.
- **"Project is incompatible with this version of Expo Go"?** Update Expo Go from the Play
  Store; this app is on SDK 58.

## Development build (EAS, #17)

Expo Go can't run background location, so GPS tracking (#17) needs a **development build**:
our own copy of the app with the extra native modules, installed once. JavaScript still comes
from Metro on your PC, so code changes reload as with Expo Go. Expo Go keeps working for
everything else (`pnpm --filter @routewise/driver dev` starts it in Expo Go mode).

One-time setup (free Expo account; the free tier has a monthly build quota and a slower queue):

1. In `apps/driver`: `npx eas-cli@latest login`
2. `npx eas-cli init`: links the app to your Expo account. Already done for this repo (`owner`
   and `extra.eas.projectId` in `app.json`). If you run it again, keep only those two: it also
   copies the resolved config (`gitCommit`, `router`) into `app.json`, which must stay computed.
3. `npx eas-cli build --platform android --profile development`. Answer **Yes** to generating
   an Android keystore (EAS keeps it).
4. On the phone, open the build's link (or scan its QR code), download the `.apk`, allow your
   browser to install unknown apps, and install **RouteWise Driver (dev)**
   (`com.routewise.driver.dev`, so it sits next to any release build).

Every day:

- `pnpm --filter @routewise/driver dev:client`, then open RouteWise Driver (dev) on the phone
  (same Wi-Fi; it lists the dev server, or scan the QR code from the terminal).
- **Rebuild only when native code changes:** a new native module (e.g. `expo-task-manager`)
  or a change to `app.json` plugins or permissions. JavaScript changes never need a rebuild.

### Location sharing (#17)

While the route is in progress (Start route until End route, or signing out) the app shares
the van's position: a location **foreground service** with the notification "RouteWise is
sharing your location". It needs only **"While using the app"** location permission (no "Allow
all the time"): expo-location skips the background permission when the service is started
from the app on screen, which Start route is. Opening the app restarts it if Android stopped
it. On Android 13+ the app also asks to show notifications (without it the service still runs,
but its notification is hidden).

- `src/tracking/policy.ts`: which fixes become pings (10 s and 50 m while moving, one a minute
  parked or under 20% battery, every 2 minutes under 10%). "One a minute" means the first fix
  at least 60 s after the last ping; with the screen off Android delivers fixes 10 to 20 s
  apart, so parked gaps on a phone are 60 to 80 s.
- `src/tracking/native.ts`: whether this build has the native modules (location, task manager,
  battery). A build from before #95 doesn't: the app runs without sharing and the Today screen
  says "Update the app to share location" (loading them there crashed the app at startup).
- `src/tracking/buffer.ts`: pings in SQLite (a day at most), sent oldest first in batches of 500.
- `src/tracking/tracker.ts`: the service and sending (from the location callback in the
  background, where JS timers don't run; every 10 s while the app is open).
- `src/tracking/TrackingProvider.tsx`: on while the route (with unsent actions) is in progress;
  a "Your location isn't being shared" banner when it can't start.

It doesn't run in Expo Go (that banner shows there); use the development build.

`eas.json` profiles: `development` (dev client, APK, `APP_VARIANT=development`), `preview`
(a release-mode APK for testers, pointed at the public demo's API: on it, the login screen
offers "Try the driver app", #146), `production` (Play Store, later). No local Android SDK is
needed; `npx expo run:android` also works if you have Android Studio.
