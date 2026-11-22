"""`python -m app.cli seed-demo`: a ready-to-plan demo org.

Creates or refreshes "Demo Logistics" (slug demo-logistics): the Okhla depot, 10 vans, 10
drivers (one per van) and the 200 orders of the Delhi NCR benchmark dataset for a given date
(today in IST by default), with pins straight from the dataset (no geocoding). Idempotent:
running it again updates the same rows and replaces that date's demo orders and draft plans
(published plans are left alone). All names and phone numbers are invented.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date

from routewise_optimizer.bench import dataset as bench
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.passwords import hash_password
from app.db.models import Address, Depot, Driver, Order, Org, Plan, User, Vehicle

SLUG = "demo-logistics"
NAME = "Demo Logistics"
DEPOT_NAME = "Okhla Hub"
REF_PREFIX = "DEMO-"
DRIVERS = [
    "Ravi Kumar", "Suresh Yadav", "Imran Khan", "Amit Sharma", "Deepak Singh",
    "Mohd. Arif", "Vikram Chauhan", "Sunil Rawat", "Pooja Verma", "Karan Mehta",
]  # fmt: skip
VAN_TYPES = ["Tata Ace Gold", "Mahindra Supro", "Ashok Leyland Dost+", "Tata Ace Gold",
             "Piaggio Ape e-Xtra (EV)"]  # fmt: skip
CUSTOMERS = ["Neha Gupta", "Rohit Malhotra", "Farhan Ali", "Priya Nair", "Gurpreet Kaur",
             "Anil Bansal", "Vikram Mehra", "Sunita Rao", "Rajesh Khanna", "Kavita Sharma",
             "Amitabh Sen", "Meena Iyer", "Sanjay Chauhan", "Divya Kapoor", "Harish Joshi"]  # fmt: skip


@dataclass
class DemoResult:
    org_slug: str
    admin_email: str
    created_org: bool
    vans: int
    drivers: int
    orders: int
    day: date


def _key(stop_id: str) -> str:
    return hashlib.sha256(f"demo|{stop_id}".encode()).hexdigest()


async def seed_demo(
    s: AsyncSession, *, day: date, admin_email: str, password: str | None
) -> DemoResult:
    """Run as the owner role (bypasses RLS), inside one transaction."""
    data = bench.load()
    org = await s.scalar(select(Org).where(Org.slug == SLUG))
    created = org is None
    if org is None:
        org = Org(name=NAME, slug=SLUG)
        s.add(org)
    org.is_demo = True  # demo login (#15) works only in a demo org
    await s.flush()

    admin = await s.scalar(select(User).where(User.org_id == org.id, User.email == admin_email))
    if admin is None:
        if password is None:
            raise ValueError("a new demo org needs an admin password (--password-stdin)")
        s.add(User(org_id=org.id, name="Demo Admin", role="org_admin", email=admin_email,
                   password_hash=hash_password(password)))  # fmt: skip
    elif password is not None:
        admin.password_hash, admin.is_active = hash_password(password), True

    loc = data["depot"]["location"]
    depot = await s.scalar(select(Depot).where(Depot.org_id == org.id, Depot.name == DEPOT_NAME))
    if depot is None:
        depot = Depot(org_id=org.id, name=DEPOT_NAME, location="")
        s.add(depot)
    depot.address, depot.pincode = data["depot"]["label"], "110020"
    depot.location = f"SRID=4326;POINT({loc['lng']} {loc['lat']})"
    await s.flush()

    vans: list[Vehicle] = []
    for i, v in enumerate(data["vehicles"]):
        reg = f"DL-1DM-{1001 + i}"
        van = await s.scalar(
            select(Vehicle).where(Vehicle.org_id == org.id, Vehicle.registration_number == reg)
        )
        if van is None:
            van = Vehicle(org_id=org.id, registration_number=reg, capacity=0)
            s.add(van)
        van.name, van.vehicle_type = v["name"], VAN_TYPES[i % len(VAN_TYPES)]
        van.capacity, van.depot_id, van.is_active = v["capacity"], depot.id, True
        van.shift_start_s, van.shift_end_s = v["shift"]
        vans.append(van)
    await s.flush()

    for i, name in enumerate(DRIVERS[: len(vans)]):
        phone = f"+91900002{1001 + i:04d}"
        user = await s.scalar(
            select(User).where(User.org_id == org.id, User.phone == phone, User.role == "driver")
        )
        if user is None:
            user = User(org_id=org.id, name=name, role="driver", phone=phone)
            s.add(user)
            await s.flush()
        user.is_active = True
        driver = await s.scalar(
            select(Driver).where(Driver.org_id == org.id, Driver.user_id == user.id)
        )
        if driver is None:
            driver = Driver(org_id=org.id, user_id=user.id, name=name, phone=phone)
            s.add(driver)
        driver.is_active, driver.default_vehicle_id = True, vans[i].id
        await s.flush()

    # The demo orders move to this day. References are unique per org, so the set from an
    # earlier run (any day) is replaced, with this day's plans and any plan holding demo
    # orders. Published plans and their orders stay; those references are skipped below.
    demo_orders = (Order.org_id == org.id) & Order.external_ref.like(f"{REF_PREFIX}%")
    holding = select(Order.plan_id).where(demo_orders, Order.plan_id.is_not(None))
    await s.execute(
        delete(Plan).where(
            Plan.org_id == org.id,
            Plan.status != "published",
            or_(Plan.plan_date == day, Plan.id.in_(holding)),
        )
    )
    await s.execute(
        delete(Order).where(
            demo_orders,
            Order.status.in_(("pending", "planned")),
            Order.plan_id.is_(None),  # orders on a published plan stay
        )
    )
    kept = set(await s.scalars(select(Order.external_ref).where(demo_orders)))
    addresses = {
        a.address_key: a for a in await s.scalars(select(Address).where(Address.org_id == org.id))
    }
    added = 0
    for i, stop in enumerate(data["stops"]):
        key = _key(stop["id"])
        a = addresses.get(key)
        if a is None:
            a = Address(org_id=org.id, raw_text="", address_key=key)
            s.add(a)
        a.raw_text = f"House {i + 1}, {stop['label']}, Delhi NCR"
        a.normalized_text = a.raw_text.lower()
        a.location = f"SRID=4326;POINT({stop['location']['lng']} {stop['location']['lat']})"
        a.geocode_status, a.geocode_provider, a.geocode_confidence = "ok", "benchmark", 1.0
        a.geocode_reason = None
        await s.flush()
        ref = f"{REF_PREFIX}{stop['id']}"
        if ref in kept:
            continue
        window = stop.get("timeWindow")
        added += 1
        s.add(
            Order(
                org_id=org.id, external_ref=ref,
                customer_name=CUSTOMERS[i % len(CUSTOMERS)], address_id=a.id, delivery_date=day,
                demand=stop["demand"], service_time_s=stop.get("serviceTimeSeconds", 0),
                time_window_start_s=window[0] if window else None,
                time_window_end_s=window[1] if window else None,
                cod_amount_paise=(i % 4) * 45000, status="pending",
            )
        )  # fmt: skip
    await s.flush()
    return DemoResult(SLUG, admin_email, created, len(vans), len(vans), added, day)
