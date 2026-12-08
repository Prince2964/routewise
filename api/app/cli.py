"""Admin commands, until self-serve signup (Phase 5).

    python -m app.cli create-org --name "Acme Logistics" --slug acme \\
        --admin-name "Asha" --admin-email asha@acme.test
    python -m app.cli create-user --org acme --role dispatcher --name "Dev" --email dev@acme.test
    python -m app.cli create-user --org acme --role driver --name "Ravi" --phone 9000000001
    python -m app.cli create-depot --org acme --name "Okhla Hub" --lat 28.5355 --lng 77.2910         --address "Okhla Phase II, New Delhi" --pincode 110020
    python -m app.cli deactivate-user --org acme --email dev@acme.test   (or --phone)
    python -m app.cli load-pincodes [data/pincodes.csv.gz]
    python -m app.cli aggregate-pincodes --source geonames IN.txt -o data/pincodes.csv.gz
    python -m app.cli purge-geocode-cache          (expired shared-cache rows; owner role)
    python -m app.cli seed-demo [--date 2026-11-19] [--password-stdin] [--reset] [--publish]
        [--if-no-plan]
    python -m app.cli set-cost-per-km --org acme --rupees 9.5
    python -m app.cli set-cost-per-van-day --org acme --rupees 1800
    python -m app.cli geocode-bakeoff --prepare-truth
    python -m app.cli geocode-bakeoff --providers mappls,nominatim

    python -m app.cli db-bootstrap --admin-url postgresql://postgres:...@localhost:5432/postgres
    python -m app.cli storage-bootstrap            (create the photo bucket; dev and CI)
    python -m app.cli set-photo-retention --org acme --days 90
    python -m app.cli purge-pod-photos [--as-of 2027-03-01T00:00+05:30]
    python -m app.cli set-gps-retention --org acme --days 90
    python -m app.cli purge-gps [--as-of 2027-03-01T00:00+05:30]

Passwords are prompted for (or read from stdin with --password-stdin). Drivers log in by OTP
and get no password; creating a driver user also creates their driver profile.

deactivate-user also revokes the user's refresh tokens (and deactivates a driver's profile).

create-org / create-user / create-depot / deactivate-user act across orgs, so they connect as the owner role
(MIGRATION_DATABASE_URL), which bypasses row-level security. db-bootstrap needs an admin
(superuser) URL; see app/db/bootstrap.py.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import selectors
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import pincodes
from app.auth.passwords import MIN_PASSWORD_LENGTH, hash_password
from app.auth.repository import revoke_all_for_user
from app.config import Settings, load_settings
from app.db.bootstrap import BootstrapError, bootstrap, target_from
from app.db.models import Depot, Driver, Org, User
from app.deps import create_resources
from app.geocode import LatLng
from app.geocode.assess import haversine_km
from app.phone import normalize_phone
from app.storage import S3PhotoStore


class CliError(Exception):
    pass


def _password(args: argparse.Namespace) -> str:
    if args.password_stdin:
        pw = sys.stdin.readline().rstrip("\r\n")
    else:
        pw = getpass.getpass("Password: ")
        if getpass.getpass("Repeat password: ") != pw:
            raise CliError("passwords don't match")
    if len(pw) < MIN_PASSWORD_LENGTH:
        raise CliError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    return pw


def _contact(args: argparse.Namespace) -> tuple[str | None, str | None]:
    email = args.email.strip().lower() if getattr(args, "email", None) else None
    try:
        phone = normalize_phone(args.phone) if getattr(args, "phone", None) else None
    except ValueError as exc:
        raise CliError(str(exc)) from None
    return email, phone


async def _create_user(
    session: AsyncSession, org: Org, args: argparse.Namespace, role: str, name: str
) -> User:
    email, phone = _contact(args)
    if role == "driver":
        if not phone:
            raise CliError("a driver needs --phone (drivers log in by OTP)")
        password_hash = None
    else:
        if not email:
            raise CliError(f"a {role} needs --email")
        password_hash = hash_password(_password(args))
    user = User(
        org_id=org.id, name=name, role=role, email=email, phone=phone, password_hash=password_hash
    )
    session.add(user)
    await session.flush()
    if role == "driver":
        session.add(Driver(org_id=org.id, user_id=user.id, name=name, phone=phone))
    return user


async def _create_depot(session: AsyncSession, org: Org, args: argparse.Namespace) -> str:
    if not (-90 <= args.lat <= 90 and -180 <= args.lng <= 180):
        raise CliError("--lat must be -90..90 and --lng -180..180")
    depot = Depot(
        org_id=org.id,
        name=args.name,
        address=args.address,
        pincode=args.pincode,
        location=f"SRID=4326;POINT({args.lng} {args.lat})",  # PostGIS order: lng, lat
    )
    session.add(depot)
    await session.flush()
    return f"depot {depot.name} ({depot.id}) in {org.slug}"


async def _deactivate_user(session: AsyncSession, org: Org, args: argparse.Namespace) -> str:
    email, phone = _contact(args)
    if not (email or phone):
        raise CliError("give --email or --phone")
    user = await session.scalar(
        select(User).where(
            User.org_id == org.id,
            User.is_active,
            User.email == email if email else User.phone == phone,
        )
    )
    if user is None:
        raise CliError("no active user with that email or phone in this org")
    user.is_active = False
    driver = await session.scalar(select(Driver).where(Driver.user_id == user.id))
    if driver is not None:
        driver.is_active = False
    revoked = await revoke_all_for_user(session, user.id, datetime.now(UTC))
    return f"deactivated {user.email or user.phone}; revoked {revoked} refresh token(s)"


async def _bakeoff(args: argparse.Namespace) -> str:
    """Compare providers (see app/geocode/bakeoff.py). Calls the real APIs: keys come from the
    environment (api/.env). Nominatim's public server is kept to 1 request/s."""
    import httpx

    from app.geocode import bakeoff
    from app.geocode.factory import make_geocoder

    settings = load_settings()
    data = Path(args.data)
    places = bakeoff.read_places(data)
    async with httpx.AsyncClient(timeout=settings.geocode_timeout_s) as client:

        def provider(name: str):
            return make_geocoder(settings, None, None, client=client, provider=name)  # type: ignore[arg-type]

        if args.prepare_truth:
            filled = await bakeoff.prepare_truth(places, provider("nominatim"))
            bakeoff.write_places(data, places)
            return f"filled {filled} ground-truth points from OSM in {data}: verify them by hand"

        runs = {}
        for name in [p.strip() for p in args.providers.split(",") if p.strip()]:
            try:
                g = provider(name)
            except ValueError as exc:
                raise CliError(f"{name}: {exc}") from None
            runs[name] = await bakeoff.run(places, g)

    centroid_sets = {"geonames": pincodes.DEFAULT_PATH}
    for spec in args.centroids:
        label, _, path = spec.partition("=")
        centroid_sets[label] = Path(path)
    centroid_errors = {}
    for label, path in centroid_sets.items():
        if not path.exists():
            continue
        by_pin = {c.pincode: c for c in pincodes.read_canonical(path)}
        errs = []
        for p in places:
            c = by_pin.get(p.pincode)
            if c and p.truth:
                errs.append(haversine_km(p.truth, LatLng(c.lat, c.lng)) * 1000)
        centroid_errors[label] = errs

    text_ = bakeoff.report(runs, centroid_errors, dataset=str(data), terms=bakeoff.TERMS)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    report_path = out / f"geocoding-{date.today().isoformat()}.md"  # same date as the title
    report_path.write_text(text_, encoding="utf-8")
    return f"report: {report_path}"


async def _seed_demo(resources: Any, settings: Any, args: argparse.Namespace) -> str:
    from concurrent.futures import ProcessPoolExecutor

    from app import demo

    day = date.fromisoformat(args.date) if args.date else _today_ist()
    async with resources.sessions() as session, session.begin():
        if args.if_no_plan and await demo.published_plan_on(session, day) is not None:
            return f"{demo.SLUG} already has a published plan for {day}; left as it is"
        exists = await session.scalar(select(Org).where(Org.slug == demo.SLUG))
        password = _password(args) if (args.password_stdin or exists is None) else None
        dispatcher = (
            (settings.demo_console_email, settings.demo_console_password.get_secret_value())
            if settings.demo_console_email and settings.demo_console_password
            else None
        )
        reset = None
        if args.reset:
            keep = {args.admin_email} | ({dispatcher[0]} if dispatcher else set())
            try:
                reset = await demo.reset_demo_org(session, keep_emails=keep)
            except ValueError as exc:
                raise CliError(str(exc)) from None
        try:
            r = await demo.seed_demo(
                session, day=day, admin_email=args.admin_email, password=password,
                replace_published=args.publish, dispatcher=dispatcher,
                around_the_clock=args.around_the_clock,
            )  # fmt: skip
        except ValueError as exc:
            raise CliError(str(exc)) from None
    out = (
        f"{'created' if r.created_org else 'refreshed'} {r.org_slug}: {r.vans} vans, "
        f"{r.drivers} drivers, {r.orders} orders for {r.day}; sign in as {r.admin_email}"
        f"\npractice plan: {r.practice_orders} orders for {r.day}, not optimized"
    )
    if dispatcher is not None:
        out += f" (Try the demo: {dispatcher[0]})"
    if reset is not None:
        # After the commit: the photos and the live map's last positions (#122).
        from app import tracking

        photos = await _photo_store(settings).delete_prefix(f"pod/{reset.org_id}/")
        await tracking.forget_positions(resources.redis, settings.redis_key_prefix, reset.org_id)
        out = (
            f"reset {demo.SLUG}: {reset.rows} rows, {reset.users_removed} visitors' users, "
            f"{photos} photos deleted; settings back to defaults\n{out}"
        )
    if not args.publish:
        return out
    if day != _today_ist():
        raise CliError("--publish needs today's date (a plan can't be published for another day)")
    # One process per solver start, like the worker.
    with ProcessPoolExecutor(max_workers=settings.optimize_starts) as pool:
        try:
            clock = args.around_the_clock
            day_vans = [f"DL-1DM-{1001 + i}" for i in range(len(demo.DAY_STARTS_S))]
            p = await demo.publish_demo_plan(
                resources.sessions, settings, day=day, admin_email=args.admin_email,
                now=lambda: datetime.now(UTC), pool=pool, vans=day_vans if clock else None,
            )  # fmt: skip
            night = None
            if clock:  # the next date's 00:00-05:00, so Live Ops has vans until the reset (#20)
                night = await demo.publish_demo_plan(
                    resources.sessions, settings, day=day + timedelta(days=1),
                    admin_email=args.admin_email, now=lambda: datetime.now(UTC), pool=pool,
                    vans=[demo.night_registration(k) for k in range(len(demo.NIGHT_STARTS_S))],
                    name="Demo night", featured=False,
                )  # fmt: skip
        except ValueError as exc:
            raise CliError(str(exc)) from None
    out = (
        f"{out}\npublished: {p.routes} routes, {p.served} stops; {p.featured_driver} "
        f"({demo.FEATURED_DRIVER_PHONE}) has {p.featured_stops} stops"
    )
    if night is not None:
        out += f"\nnight of {day + timedelta(days=1)}: {night.routes} routes, {night.served} stops"
    return out


async def _simulate_trip(resources: Any, settings: Any, args: argparse.Namespace) -> str:
    from app import demo, simulate, tracking

    day = _today_ist()
    try:
        async with resources.sessions() as session, session.begin():
            trip = await simulate.choose_trip(
                session, day=day, featured_phone=demo.FEATURED_DRIVER_PHONE, driver=args.driver,
                from_depot=args.from_depot,
            )  # fmt: skip
        print(
            f"{trip.driver_name}: {trip.stops} stops, {len(trip.path)} path points; "
            f"a ping every {args.every_s} s (Ctrl+C stops; the route stays in progress)",
            flush=True,
        )

        async def publish(pos: Any) -> None:
            await tracking.publish(resources.redis, settings.redis_key_prefix, trip.org_id, pos)

        async def on_road() -> None:
            # The customers' tracking links (#18), as the API makes them on a start. A demo
            # org's texts only ever go to the console sender.
            from app import tracking_link
            from app.auth.sms import ConsoleSmsSender

            console = ConsoleSmsSender()
            await tracking_link.send_route_links(
                resources.sessions, settings, trip.org_id, trip.route_id, sms=console,
                demo_sms=console, now=datetime.now(UTC),
            )  # fmt: skip
            links = await tracking_link.route_links(
                resources.sessions, settings, trip.org_id, trip.route_id
            )
            for ref, url in links[:3]:
                print(f"tracking link for {ref}: {url}", flush=True)

        played = await simulate.play(
            resources.sessions, publish, trip, speed_kmh=args.speed_kmh, every_s=args.every_s,
            speedup=args.speedup, report=lambda line: print(line, flush=True),
            max_pings=args.max_pings, on_road=on_road,
        )  # fmt: skip
    except simulate.SimulateError as exc:
        raise CliError(str(exc)) from None
    return (
        f"{'started and ' if played.started else ''}drove {trip.driver_name}'s route: "
        f"{played.pings} pings, {played.km:.1f} km; the route is still in progress"
    )


def _photo_store(settings: Settings) -> Any:
    from app.storage import create_photo_store

    return create_photo_store(settings)


async def _simulate_demo(resources: Any, settings: Any, args: argparse.Namespace) -> str:
    from app import demo, simulate, tracking, tracking_link
    from app.auth.sms import ConsoleSmsSender

    async def publish(org_id: Any, pos: Any) -> None:
        await tracking.publish(resources.redis, settings.redis_key_prefix, org_id, pos)

    console = ConsoleSmsSender()  # a demo org's texts only ever go to the console sender

    async def on_road(trip: Any) -> None:
        # The customers' tracking links (#18), as the API makes them on a start.
        await tracking_link.send_route_links(
            resources.sessions, settings, trip.org_id, trip.route_id, sms=console,
            demo_sms=console, now=datetime.now(UTC),
        )  # fmt: skip

    vans = "every demo route" if args.routes is None else f"at most {args.routes} demo vans"
    print(f"driving {vans} by the plan's times (Ctrl+C stops)", flush=True)
    started = await simulate.run_demo(
        resources.sessions, publish, _photo_store(settings), settings,
        featured_phone=demo.FEATURED_DRIVER_PHONE, routes=args.routes,
        speed_kmh=args.speed_kmh, every_s=args.every_s, rounds=args.rounds, max_pings=args.max_pings,
        report=lambda line: print(line, flush=True), on_road=on_road,
    )  # fmt: skip
    return f"started {started} trips"


def _today_ist() -> date:
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("Asia/Kolkata")).date()


async def _run(args: argparse.Namespace) -> str:
    if args.command == "geocode-bakeoff":
        return await _bakeoff(args)
    if args.command == "aggregate-pincodes":
        count = pincodes.aggregate_file(args.source, Path(args.input), Path(args.output))
        return f"{count} pincodes -> {args.output}"
    settings = load_settings()
    if args.command == "db-bootstrap":
        try:
            lines = bootstrap(args.admin_url, target_from(settings))
        except BootstrapError as exc:
            raise CliError(str(exc)) from None
        return "\n".join(f"ok: {line}" for line in lines)
    if args.command == "purge-gps":
        return await _purge_gps(settings, args)
    if args.command == "purge-pod-photos":
        # As the app role, like the worker's daily run: RLS applies per org.
        return await _purge_pod_photos(settings, args)
    if args.command == "storage-bootstrap":
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            created = S3PhotoStore(settings).ensure_bucket()
        except (BotoCoreError, ClientError) as exc:  # unreachable store, bad keys
            raise CliError(f"object storage at {settings.s3_endpoint_url}: {exc}") from None
        return f"{'created' if created else 'ok'}: bucket {settings.s3_bucket}"

    if args.command in ("simulate-trip", "simulate-demo"):
        from app.simulate import SIM_ENVS

        if settings.app_env not in SIM_ENVS:
            # Invented positions must never reach a real org's live map.
            raise CliError(
                f"{args.command} runs only in dev and staging (APP_ENV is {settings.app_env})"
            )

    # Admin commands work across orgs: connect as the owner role (bypasses RLS).
    resources = create_resources(
        settings.model_copy(update={"database_url": settings.migration_database_url})
    )
    try:
        if args.command == "seed-demo":
            return await _seed_demo(resources, settings, args)
        if args.command == "simulate-trip":
            return await _simulate_trip(resources, settings, args)
        if args.command == "simulate-demo":
            return await _simulate_demo(resources, settings, args)
        async with resources.sessions() as session, session.begin():
            if args.command == "set-cost-per-km":
                if args.rupees < 0 or args.rupees > 1000:
                    raise CliError("--rupees must be between 0 and 1000")
                org = await session.scalar(select(Org).where(Org.slug == args.org))
                if org is None:
                    raise CliError(f"no org with slug {args.org!r}")
                org.cost_per_km_paise = round(args.rupees * 100)
                return f"{org.slug}: cost per km = Rs {org.cost_per_km_paise / 100:.2f}"
            if args.command == "set-photo-retention":
                if not 1 <= args.days <= 3650:
                    raise CliError("--days must be between 1 and 3650")
                org = await session.scalar(select(Org).where(Org.slug == args.org))
                if org is None:
                    raise CliError(f"no org with slug {args.org!r}")
                org.pod_photo_retention_days = args.days
                return f"{org.slug}: delivery photos kept {args.days} days"
            if args.command == "set-gps-retention":
                if not 1 <= args.days <= 3650:
                    raise CliError("--days must be between 1 and 3650")
                org = await session.scalar(select(Org).where(Org.slug == args.org))
                if org is None:
                    raise CliError(f"no org with slug {args.org!r}")
                org.gps_retention_days = args.days
                return f"{org.slug}: GPS history kept {args.days} days"
            if args.command == "set-cost-per-van-day":
                if args.rupees < 0 or args.rupees > 100_000:
                    raise CliError("--rupees must be between 0 and 100000")
                org = await session.scalar(select(Org).where(Org.slug == args.org))
                if org is None:
                    raise CliError(f"no org with slug {args.org!r}")
                org.cost_per_vehicle_day_paise = round(args.rupees * 100)
                return (
                    f"{org.slug}: cost per van-day = Rs {org.cost_per_vehicle_day_paise / 100:,.2f}"
                )
            if args.command == "purge-geocode-cache":
                result = await session.execute(
                    text("DELETE FROM geocode_cache WHERE expires_at <= now()")
                )
                return f"purged {result.rowcount} expired geocode cache rows"
            if args.command == "load-pincodes":
                try:
                    centroids = pincodes.read_canonical(Path(args.path))
                except (OSError, ValueError) as exc:
                    raise CliError(str(exc)) from None
                n = await pincodes.load(session, centroids, args.source)
                return f"loaded {n} pincodes ({args.source})"
            if args.command == "create-org":
                org = Org(name=args.name, slug=args.slug)
                session.add(org)
                await session.flush()
                args.email = args.admin_email
                user = await _create_user(session, org, args, "org_admin", args.admin_name)
                return f"org {org.slug} ({org.id}); admin {user.email} ({user.id})"

            org = await session.scalar(select(Org).where(Org.slug == args.org))
            if org is None:
                raise CliError(f"no org with slug {args.org!r}")
            if args.command == "create-depot":
                return await _create_depot(session, org, args)
            if args.command == "deactivate-user":
                return await _deactivate_user(session, org, args)
            user = await _create_user(session, org, args, args.role, args.name)
            return f"{user.role} {user.email or user.phone} ({user.id}) in {org.slug}"
    except IntegrityError as exc:
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        raise CliError(
            f"already exists or invalid ({constraint or 'constraint violation'})"
        ) from None
    finally:
        await resources.aclose()


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m app.cli", description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="command", required=True)

    org = sub.add_parser("create-org", help="create an org and its first admin")
    org.add_argument("--name", required=True)
    org.add_argument("--slug", required=True, help="lowercase, e.g. acme-logistics")
    org.add_argument("--admin-name", required=True)
    org.add_argument("--admin-email", required=True)
    org.add_argument("--password-stdin", action="store_true")

    user = sub.add_parser("create-user", help="add a user to an org")
    user.add_argument("--org", required=True, help="org slug")
    user.add_argument("--role", required=True, choices=("org_admin", "dispatcher", "driver"))
    user.add_argument("--name", required=True)
    user.add_argument("--email")
    user.add_argument("--phone")
    user.add_argument("--password-stdin", action="store_true")

    depot = sub.add_parser("create-depot", help="add a depot to an org")
    depot.add_argument("--org", required=True, help="org slug")
    depot.add_argument("--name", required=True)
    depot.add_argument("--lat", required=True, type=float)
    depot.add_argument("--lng", required=True, type=float)
    depot.add_argument("--address")
    depot.add_argument("--pincode", help="6 digits")

    off = sub.add_parser("deactivate-user", help="deactivate a user and sign them out")
    off.add_argument("--org", required=True, help="org slug")
    off.add_argument("--email")
    off.add_argument("--phone")

    pins = sub.add_parser("load-pincodes", help="load pincode centroids (canonical CSV)")
    pins.add_argument("path", nargs="?", default=str(pincodes.DEFAULT_PATH))
    pins.add_argument(
        "--source", default="geonames", choices=("geonames", "indiapost"),
        help="where the centroids came from (default: geonames, the committed data)",
    )  # fmt: skip

    agg = sub.add_parser(
        "aggregate-pincodes", help="raw directory -> canonical pincode centroids (CSV.gz)"
    )
    agg.add_argument("--source", required=True, choices=sorted(pincodes.READERS))
    agg.add_argument("input", help="GeoNames IN.txt or the India Post directory CSV")
    agg.add_argument("-o", "--output", default=str(pincodes.DEFAULT_PATH))

    sub.add_parser("purge-geocode-cache", help="delete expired shared geocode cache rows")

    demo_p = sub.add_parser(
        "seed-demo", help="create/refresh the Demo Logistics org with 200 orders to plan"
    )
    demo_p.add_argument("--date", help="delivery date (YYYY-MM-DD); default: today in India")
    demo_p.add_argument("--admin-email", default="demo-admin@demo-logistics.test")
    demo_p.add_argument("--password-stdin", action="store_true")
    demo_p.add_argument(
        "--publish", action="store_true",
        help="also optimize and publish today's plan (replaces earlier demo plans, published too)",
    )  # fmt: skip
    demo_p.add_argument(
        "--reset", action="store_true",
        help="first delete everything in the demo org but its two accounts (the nightly reset)",
    )  # fmt: skip
    demo_p.add_argument(
        "--around-the-clock", action="store_true",
        help="the public demo's day: staggered shifts 05:05-24:00 and a night plan for the next "
        "date's 00:00-05:00, so vans are on the road at any hour (#20)",
    )  # fmt: skip
    demo_p.add_argument(
        "--if-no-plan", action="store_true",
        help="do nothing if the day already has a published demo plan (keeps started routes)",
    )  # fmt: skip

    demo_sim = sub.add_parser(
        "simulate-demo",
        help="dev/staging: drive the demo's routes by the plan's times, delivering and ending "
        "them (#121, #133)",
    )
    demo_sim.add_argument(
        "--routes", type=int, default=None, help="at most this many vans at once (default: all)"
    )
    demo_sim.add_argument(
        "--speed-kmh", type=float, default=25.0,
        help="van speed where the plan has no times (default 25)",
    )  # fmt: skip
    demo_sim.add_argument("--every-s", type=int, default=10, help="seconds between pings")
    demo_sim.add_argument("--rounds", type=int, default=None, help=argparse.SUPPRESS)  # tests
    demo_sim.add_argument("--max-pings", type=int, default=None, help=argparse.SUPPRESS)

    sim = sub.add_parser(
        "simulate-trip",
        help="dev/staging: drive one demo route with fake pings every 10 s (live map demos)",
    )
    sim.add_argument(
        "--driver", help="the demo driver whose route to drive (default: most stops in Gurugram)"
    )
    sim.add_argument("--speed-kmh", type=float, default=25.0, help="van speed (default 25)")
    sim.add_argument("--every-s", type=int, default=10, help="seconds between pings (default 10)")
    sim.add_argument(
        "--speedup", type=float, default=1.0,
        help="cover N times the distance per ping, e.g. 10 to see a route in minutes",
    )  # fmt: skip
    sim.add_argument("--max-pings", type=int, default=None, help="stop after this many pings")
    sim.add_argument(
        "--from-depot", action="store_true",
        help="drive from the depot and back (default: from the first stop to the last)",
    )  # fmt: skip

    cost = sub.add_parser("set-cost-per-km", help="the org's running cost per km (Rs saved)")
    cost.add_argument("--org", required=True, help="org slug")
    cost.add_argument("--rupees", required=True, type=float, help="e.g. 8 or 9.5")

    van = sub.add_parser(
        "set-cost-per-van-day", help="what a van costs per day it's used (solver + Rs saved)"
    )
    van.add_argument("--org", required=True, help="org slug")
    van.add_argument("--rupees", required=True, type=float, help="e.g. 1800")

    bake = sub.add_parser("geocode-bakeoff", help="compare geocoders on known places (ADR 0002)")
    bake.add_argument("--providers", default="mappls,nominatim", help="comma-separated")
    bake.add_argument("--data", default="bakeoff/delhi_ncr_places.csv")
    bake.add_argument("--out", default="../docs/bakeoff", help="folder for the report")
    bake.add_argument(
        "--prepare-truth", action="store_true",
        help="fill missing ground truth from OpenStreetMap (then verify it by hand)",
    )  # fmt: skip
    bake.add_argument(
        "--centroids", action="append", default=[], metavar="LABEL=PATH",
        help="also measure these canonical pincode files, e.g. indiapost=ip.csv.gz",
    )  # fmt: skip

    boot = sub.add_parser(
        "db-bootstrap", help="create roles, the database, extensions and grants (idempotent)"
    )
    boot.add_argument(
        "--admin-url",
        required=True,
        help="superuser URL, e.g. postgresql://routewise:routewise@localhost:5432/postgres",
    )
    sub.add_parser(
        "storage-bootstrap", help="create the delivery-photo bucket if needed (dev and CI)"
    )
    keep = sub.add_parser(
        "set-photo-retention", help="how many days the org's delivery photos are kept (90)"
    )
    keep.add_argument("--org", required=True, help="org slug")
    keep.add_argument("--days", required=True, type=int)
    purge = sub.add_parser(
        "purge-pod-photos",
        help="delete delivery photos past their org's retention now (the worker does it daily)",
    )
    purge.add_argument(
        "--as-of", type=datetime.fromisoformat, default=None, metavar="ISO_TIME",
        help="act as if it were this time (to test retention), e.g. 2027-03-01T00:00+05:30",
    )  # fmt: skip
    gkeep = sub.add_parser(
        "set-gps-retention", help="how many days the org's GPS history is kept (90)"
    )
    gkeep.add_argument("--org", required=True, help="org slug")
    gkeep.add_argument("--days", required=True, type=int)
    gpurge = sub.add_parser(
        "purge-gps",
        help="delete GPS pings past their org's retention now (the worker does it daily)",
    )
    gpurge.add_argument(
        "--as-of", type=datetime.fromisoformat, default=None, metavar="ISO_TIME",
        help="act as if it were this time (to test retention), e.g. 2027-03-01T00:00+05:30",
    )  # fmt: skip
    return p


async def _purge_gps(settings: Settings, args: argparse.Namespace) -> str:
    from app.gps_retention import purge_expired

    as_of = args.as_of or datetime.now(UTC)
    if as_of.tzinfo is None:
        raise CliError("--as-of needs a timezone, e.g. 2027-03-01T00:00+05:30")
    resources = create_resources(settings)
    try:
        done = await purge_expired(resources.sessions, now=as_of)
    finally:
        await resources.aclose()
    return f"as of {as_of.isoformat()}: deleted {done.pings} GPS pings in {done.orgs} orgs"


async def _purge_pod_photos(settings: Settings, args: argparse.Namespace) -> str:
    from app.driver.retention import purge_expired
    from app.storage import create_photo_store

    as_of = args.as_of or datetime.now(UTC)
    if as_of.tzinfo is None:
        raise CliError("--as-of needs a timezone, e.g. 2027-03-01T00:00+05:30")
    resources = create_resources(settings)
    try:
        done = await purge_expired(resources.sessions, create_photo_store(settings), now=as_of)
    finally:
        await resources.aclose()
    return (
        f"as of {as_of.isoformat()}: deleted {done.photos} photos in {done.orgs} orgs"
        f" ({done.failed} left to retry), {done.codes} old delivery codes"
    )


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    # Psycopg's async mode needs a selector loop; Windows defaults to Proactor.
    factory = (
        (lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()))
        if sys.platform == "win32"
        else None
    )
    try:
        print(asyncio.run(_run(args), loop_factory=factory))
    except CliError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:  # simulate-trip runs until stopped
        print("stopped", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
