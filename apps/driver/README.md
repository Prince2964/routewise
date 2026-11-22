# RouteWise Driver

The driver app (#15): Expo SDK 58 with expo-router. Drivers sign in with their phone number and
a 6-digit code, in हिंदी or English.

| Where | What |
|---|---|
| `app/` | Routes (expo-router). `_layout.tsx` shows `login` when signed out and the app when signed in (`Stack.Protected`). |
| `src/api/client.ts` | API client: adds the access token, refreshes once on a 401 (one refresh at a time, because refresh tokens rotate), signs out when the refresh is refused. Errors are `ApiRequestError` with the API's `code`. |
| `src/auth/` | `tokens.ts` (the login in expo-secure-store), `AuthProvider.tsx` (`useAuth()`), `phone.ts` (Indian mobile numbers to E.164). |
| `src/i18n/` | `en.json`, `hi.json`, i18next setup. Language: the driver's choice (saved on the phone), else Hindi if the phone is in Hindi, else English. |
| `src/screens/` | Screens and their tests. |

## Rules

- **Every string goes in `en.json` and `hi.json`.** `src/i18n/i18n.test.ts` fails if an English
  key has no Hindi translation, or if the `{{placeholders}}` differ. A native reader reviews
  `hi.json` before the pilot.
- **Never show the server's English.** Map the error `code` to an `errors.*` key
  (`src/screens/errors.ts`).
- **Tokens only in secure-store**, never in plain storage or logs.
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
3. **Open ports 8081 (Expo) and 8000 (API)**, private networks only (admin PowerShell, once):

   ```powershell
   New-NetFirewallRule -DisplayName "RouteWise Expo 8081" -Direction Inbound -Protocol TCP -LocalPort 8081 -Action Allow -Profile Private
   New-NetFirewallRule -DisplayName "RouteWise API 8000"  -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private
   ```

4. **Run the API on all interfaces** (in `api/`, with `pnpm infra:up` running):
   `python -m app --host 0.0.0.0`. Check it from the phone's browser: `http://<IP>:8000/health`.
5. **Point the app at it:** in `apps/driver/.env` (copy `.env.example`), set
   `EXPO_PUBLIC_API_URL=http://<IP>:8000`.
6. **Start Expo:** `pnpm --filter @routewise/driver dev`, then scan the QR code with Expo Go.
   Restart Expo after changing `.env` (press `r` isn't enough: stop and start it).
7. **Sign in as a demo driver:** run `python -m app.cli seed-demo` once, then enter
   `9000021002` (Suresh Yadav, the demo org's 2nd driver). The API's console shows a line
   `otp sms (console sender, not sent)` with `code=`: type that code. (If `DEMO_LOGIN_PHONE` is
   set in `.env`, that number signs in with `DEMO_LOGIN_CODE` instead and logs no code.)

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
