import asyncio

import httpx
import pytest
from apps.ingest.rpm_promotions import router, transform_rpm_promotions
from apps.security.authentication import current_user
from fastapi import FastAPI


def source_row(detail, head, event="-2"):
    return "|".join(
        [detail, head, event, "1", "RPM", "SERVICE", "FORMAT", "20261130", "Deal", "Regular", "Simple", ""]
    )


def test_transforms_active_rpm_detail_to_sales_audit_promotion_and_offer_pair():
    payload = (source_row("301", "55") + "\n" + source_row("302", "55") + "\n").encode()

    result = transform_rpm_promotions(payload)

    assert result.record_count == 2
    assert result.output == b"55|301\n55|302\n"


def test_empty_rpm_snapshot_produces_a_valid_empty_reference_file():
    result = transform_rpm_promotions(b"")

    assert result.record_count == 0
    assert result.output == b""


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (b"1|55|-2|1|RPM|1|1|20261130|Deal|Regular|Simple\n", "12 fields"),
        (source_row("x", "55").encode(), "numeric"),
        ((source_row("301", "55") + "\n" + source_row("301", "55") + "\n").encode(), "duplicate"),
        (source_row("301", "55", event="").encode(), "event"),
    ],
)
def test_rejects_invalid_or_duplicate_source_rows(payload, message):
    with pytest.raises(ValueError, match=message):
        transform_rpm_promotions(payload)


def test_transform_endpoint_returns_oracle_layout_and_is_it_only():
    async def run():
        app = FastAPI()
        app.include_router(router)
        identity = {"user": "it@example.test", "role": "it"}

        async def test_identity():
            return identity

        app.dependency_overrides[current_user] = test_identity
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            payload = (source_row("301", "55") + "\n").encode()
            response = await client.post(
                "/api/reference-imports/rpm-promotions/transform",
                content=payload,
                headers={"content-type": "text/plain"},
            )
            assert response.status_code == 200
            assert response.content == b"55|301\n"
            assert response.headers["x-input-records"] == "1"
            assert response.headers["x-output-records"] == "1"
            assert "promfile.txt" in response.headers["content-disposition"]

            invalid = await client.post(
                "/api/reference-imports/rpm-promotions/transform",
                content=b"bad row\n",
                headers={"content-type": "text/plain"},
            )
            assert invalid.status_code == 422
            assert "12 fields" in invalid.json()["detail"]

            identity["role"] = "finance"
            forbidden = await client.post(
                "/api/reference-imports/rpm-promotions/transform",
                content=payload,
                headers={"content-type": "text/plain"},
            )
            assert forbidden.status_code == 403

    asyncio.run(run())
