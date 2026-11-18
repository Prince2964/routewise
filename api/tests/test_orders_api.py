"""Orders import end to end (#11a): upload -> mapping -> fix/skip -> import (worker job run
in-process) -> orders list. Uses the synthetic Delhi NCR fixture, the synthetic pincodes and the
fake geocoder: no external calls."""

import csv
import io
import uuid
from pathlib import Path

import pytest
from openpyxl import load_workbook

from app.jobs import JOBS
from tests.apienv import Env, People, error_code, seed

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).parent / "fixtures"
CSV = (FIXTURES / "orders_delhi_ncr.csv").read_bytes()
XLSX = (FIXTURES / "orders_delhi_ncr.xlsx").read_bytes()
DATE = "2026-11-19"


class Api:
    def __init__(self, env: Env, email: str | None = None, access: str | None = None) -> None:
        self.env = env
        self.h = {"Authorization": f"Bearer {access or env.tokens(email)['accessToken']}"}

    def upload(self, data: bytes = CSV, name: str = "orders_18nov.csv"):
        return self.env.client.post("/v1/imports", files={"file": (name, data)}, headers=self.h)

    def get(self, path: str, **params):
        return self.env.client.get(path, params=params, headers=self.h)

    def put(self, path: str, body: dict):
        return self.env.client.put(path, json=body, headers=self.h)

    def patch(self, path: str, body: dict):
        return self.env.client.patch(path, json=body, headers=self.h)

    def post(self, path: str, body: dict):
        return self.env.client.post(path, json=body, headers=self.h)

    def confirm(self, job: dict, mapping: dict | None = None):
        res = self.put(
            f"/v1/imports/{job['id']}/mapping",
            {"mapping": mapping or job["mapping"], "deliveryDate": DATE},
        )
        assert res.status_code == 200, res.text
        return res.json()

    def staged(self, data: bytes = CSV, name: str = "orders.csv") -> dict:
        res = self.upload(data, name)
        assert res.status_code == 201, res.text
        return self.confirm(res.json())

    def commit(self, job: dict, on_duplicate: str = "skip") -> dict:
        res = self.post(f"/v1/imports/{job['id']}/commit", {"onDuplicate": on_duplicate})
        assert res.status_code == 202, res.text
        done = self.get(f"/v1/imports/{job['id']}").json()
        assert done["status"] == "done", done
        return done


@pytest.fixture
def env(make_env) -> Env:
    return make_env(geocoder="fake")


@pytest.fixture
def people(env) -> People:
    return seed(env.db)


@pytest.fixture
def api(env, people) -> Api:
    return Api(env, people.dispatcher)


def rows_of(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text.lstrip("﻿"))))


# ------------------------------------------------------------------ the whole flow


def test_upload_map_fix_skip_import(env, api, capsys) -> None:
    res = api.upload()
    assert res.status_code == 201, res.text
    job = res.json()
    assert job["status"] == "staged" and job["totalRows"] == 60
    assert job["mappingSource"] == "auto"
    assert job["mapping"] == {
        "externalRef": 0, "customerName": 1, "customerPhone": 2, "address": 3, "landmark": 4,
        "pincode": 5, "demand": 6, "codAmount": 7, "timeWindow": 8, "deliveryDate": 9,
        "notes": 10,
    }  # fmt: skip
    assert len(job["sampleRows"]) == 5 and job["sampleRows"][0][0] == "AWB1000"
    assert {f["key"] for f in job["fields"]} >= {"address", "pincode", "codAmount"}

    job = api.confirm(job)
    assert job["status"] == "validated"
    assert (job["validRows"], job["warningRows"], job["errorRows"]) == (53, 2, 5)
    errors = [i for i in job["issues"] if i["level"] == "error"]
    assert [i["row"] for i in errors] == [9, 14, 21, 27, 33]
    assert errors[0] == {
        "row": 9, "field": "pincode", "level": "error",
        "message": "Pincode '11001' must be 6 digits", "value": "11001",
    }  # fmt: skip
    assert {i["row"] for i in job["issues"] if i["level"] == "warning"} == {38, 44}

    # Fix row 9 in place; skip row 21.
    job = api.patch(f"/v1/imports/{job['id']}/rows/9", {"values": {"pincode": "110 001"}}).json()
    job = api.patch(f"/v1/imports/{job['id']}/rows/21", {"skip": True}).json()
    assert (job["errorRows"], job["skippedRows"], job["validRows"]) == (3, 1, 54)

    done = api.commit(job)
    assert done["createdOrders"] == 56 and done["unchangedOrders"] == 0
    geo = done["geocode"]
    assert geo["total"] == 55  # row 38 repeats row 5's address: one address, two orders
    assert geo["done"] == geo["total"] == geo["new"] + geo["approx"] + geo["failed"] + geo["cached"]
    assert geo["approx"] == 1  # row 56: provider found nothing -> pincode centroid
    assert geo["low"] == 1  # row 50: "[low]" marker
    assert done["issues"] == [] and done["sampleRows"] == []  # staged rows deleted

    orders = api.get("/v1/orders", date=DATE, pageSize=100).json()
    assert orders["total"] == 56 and orders["counts"]["all"] == 56
    assert orders["counts"]["needsReview"] == 2  # [low] row 50 and the fallback, row 56
    by_ref = {o["externalRef"]: o for o in orders["items"]}
    first = by_ref["AWB1000"]
    assert first["codPaise"] == 125000
    assert (first["timeWindowStartS"], first["timeWindowEndS"]) == (36000, 43200)
    assert first["customerPhone"].startswith("+9190000")
    assert first["address"]["area"] == "Block C, Saket"
    assert first["address"]["geocodeStatus"] == "ok" and first["address"]["location"]
    assert by_ref["AWB1048"]["address"]["geocodeStatus"] == "low_confidence"  # row 50
    assert by_ref["AWB1054"]["address"]["geocodeStatus"] == "pincode_fallback"  # row 56
    assert by_ref["AWB1007"]["address"]["pincode"] == "110001"  # the fixed row 9
    assert by_ref["AWB1003"]["address"]["id"] == by_ref["AWB1036"]["address"]["id"]  # 5 & 38

    review = api.get("/v1/orders", date=DATE, tab="needs_review").json()
    assert {o["externalRef"] for o in review["items"]} == {"AWB1048", "AWB1054"}
    found = api.get("/v1/orders", q="awb1000").json()
    assert [o["externalRef"] for o in found["items"]] == ["AWB1000"]
    page2 = api.get("/v1/orders", date=DATE, page=2, pageSize=25).json()
    assert len(page2["items"]) == 25 and page2["page"] == 2
    assert api.get(f"/v1/orders/{first['id']}").json() == first

    # DPDP: no customer names, phones or addresses in the logs.
    logs = capsys.readouterr().out + capsys.readouterr().err
    for secret in ("Neha Gupta", "9000071033", "Block C, Saket", "Gali no 3"):
        assert secret not in logs


def test_xlsx_upload_validates_the_same(api) -> None:
    job = api.staged(XLSX, "Orders.xlsx")
    assert job["fileKind"] == "xlsx"
    assert (job["validRows"], job["warningRows"], job["errorRows"]) == (53, 2, 5)


def test_reupload_skips_or_updates_and_reuses_the_address_book(env, api) -> None:
    first = api.commit(api.staged())
    assert first["createdOrders"] == 55

    again = api.staged()
    assert again["existingRefs"] == 55
    skipped = api.commit(again, "skip")
    assert (skipped["createdOrders"], skipped["unchangedOrders"]) == (0, 55)
    assert skipped["geocode"]["total"] == 0  # nothing changed, nothing to locate

    # A planned order is never changed by an import.
    env.db.execute("UPDATE orders SET status = 'planned' WHERE external_ref = 'AWB1000'")
    env.db.commit()
    third = api.staged()
    planned = [i for i in third["issues"] if i["row"] == 2]
    assert planned and "already exists and is planned" in planned[0]["message"]
    updated = api.commit(third, "update")
    assert (updated["updatedOrders"], updated["unchangedOrders"]) == (54, 1)
    # Same addresses: located already, so no new lookups.
    assert updated["geocode"]["new"] == 0
    assert updated["geocode"]["cached"] == updated["geocode"]["total"] > 0


def test_same_addresses_under_new_refs_are_not_looked_up_again(api) -> None:
    api.commit(api.staged())
    text = CSV.decode().replace("AWB1", "NEW1")
    done = api.commit(api.staged(text.encode()))
    assert done["createdOrders"] == 55
    assert done["geocode"]["new"] == 0 and done["geocode"]["cached"] == done["geocode"]["total"]


def test_a_confirmed_mapping_is_remembered_for_the_same_layout(api) -> None:
    job = api.upload().json()
    changed = dict(job["mapping"])
    changed.pop("landmark")  # the dispatcher doesn't want landmarks
    assert api.confirm(job, changed)["mappingSource"] == "user"
    again = api.upload().json()
    assert again["mappingSource"] == "saved" and "landmark" not in again["mapping"]


def test_mistakes_are_reported(api) -> None:
    res = api.upload(b"x", "orders.xls")
    assert res.status_code == 422 and res.json()["error"]["details"][0]["loc"] == ["body", "file"]
    assert api.upload(b"", "orders.csv").status_code == 422
    job = api.upload().json()
    res = api.post(f"/v1/imports/{job['id']}/commit", {})
    assert res.status_code == 409  # mapping not confirmed yet
    res = api.put(f"/v1/imports/{job['id']}/mapping", {"mapping": {"pincode": 5}})
    assert res.status_code == 422 and "Address" in res.json()["error"]["message"]
    job = api.confirm(job)
    assert api.patch(f"/v1/imports/{job['id']}/rows/999", {"skip": True}).status_code == 404
    res = api.patch(f"/v1/imports/{job['id']}/rows/9", {"values": {"notAField": "x"}})
    assert res.status_code == 422

    only_bad = b"Order,Address\nA1,\n"
    bad = api.staged(only_bad)
    assert bad["errorRows"] == 1
    assert api.post(f"/v1/imports/{bad['id']}/commit", {}).status_code == 409

    discarded = api.upload().json()
    assert api.env.client.delete(f"/v1/imports/{discarded['id']}", headers=api.h).status_code == 204
    assert api.get(f"/v1/imports/{discarded['id']}").status_code == 404


def test_template_downloads_map_themselves(api) -> None:
    res = api.get("/v1/orders/template", format="csv")
    assert res.status_code == 200 and "attachment" in res.headers["content-disposition"]
    rows = rows_of(res.text)
    assert rows[0][:4] == ["Order ref", "Customer name", "Phone", "Address"]
    job = api.staged(res.content, "template.csv")
    assert (job["validRows"], job["errorRows"]) == (2, 0)

    res = api.get("/v1/orders/template", format="xlsx")
    wb = load_workbook(io.BytesIO(res.content))
    assert wb.sheetnames == ["Orders", "Instructions"]
    job = api.staged(res.content, "template.xlsx")
    assert (job["validRows"], job["errorRows"]) == (2, 0)
    assert len(job["mapping"]) == 11


def test_roles_and_tenancy(env, api, people) -> None:
    job = api.upload().json()
    driver = Api(env, access=env.driver_tokens(people.driver_phone)["accessToken"])
    assert driver.upload().status_code == 403
    assert driver.get(f"/v1/imports/{job['id']}").status_code == 403
    assert driver.get("/v1/orders").status_code == 403
    assert driver.get("/v1/orders/template").status_code == 403

    api.commit(api.confirm(job))
    other = Api(env, seed(env.db).admin)
    assert other.get(f"/v1/imports/{job['id']}").status_code == 404
    assert other.get("/v1/orders").json()["total"] == 0
    some = api.get("/v1/orders").json()["items"][0]
    assert other.get(f"/v1/orders/{some['id']}").status_code == 404
    assert error_code(other.post(f"/v1/imports/{job['id']}/commit", {})) == "not_found"


def test_staged_rows_expire(env, api) -> None:
    job = api.upload().json()
    assert ("purge_import", {"org_id": str(api_org(env, job)), "job_id": job["id"]}) in (
        env.jobs.deferred
    )
    import asyncio

    asyncio.run(JOBS["purge_import"](env.jobs.ctx, org_id=str(api_org(env, job)),
                                     job_id=job["id"]))  # fmt: skip
    assert api.get(f"/v1/imports/{job['id']}").status_code == 404
    left = env.db.execute(
        "SELECT count(*) FROM import_rows WHERE job_id = %s", (uuid.UUID(job["id"]),)
    ).fetchone()
    assert left == (0,)


def api_org(env: Env, job: dict) -> uuid.UUID:
    return env.db.execute(
        "SELECT org_id FROM import_jobs WHERE id = %s", (uuid.UUID(job["id"]),)
    ).fetchone()[0]
