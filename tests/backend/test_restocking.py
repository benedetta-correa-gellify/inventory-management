"""Tests for the restocking recommendation and order endpoints."""
import pytest

import mock_data


@pytest.fixture(autouse=True)
def clear_submitted_orders():
    # Submitted orders live in module-level memory; isolate each test from the others
    mock_data.submitted_orders.clear()
    yield
    mock_data.submitted_orders.clear()


class TestRestockRecommendations:
    def test_zero_budget_returns_no_items(self, client):
        response = client.get("/api/restocking/recommendations?budget=0")
        assert response.status_code == 200
        data = response.json()
        assert data["items"] == []
        assert data["total_cost"] == 0
        assert data["max_budget"] > 0

    def test_negative_budget_rejected(self, client):
        assert client.get("/api/restocking/recommendations?budget=-5").status_code == 422

    @pytest.mark.parametrize("budget", [500, 5000, 20000])
    def test_total_never_exceeds_budget(self, client, budget):
        data = client.get(f"/api/restocking/recommendations?budget={budget}").json()
        assert data["total_cost"] <= budget
        assert data["budget_remaining"] == pytest.approx(budget - data["total_cost"], abs=0.01)
        for item in data["items"]:
            assert 0 < item["recommended_qty"] <= item["shortfall"]
            assert item["line_cost"] == pytest.approx(item["recommended_qty"] * item["unit_cost"], abs=0.01)

    def test_full_budget_covers_every_shortfall(self, client):
        max_budget = client.get("/api/restocking/recommendations?budget=0").json()["max_budget"]
        data = client.get(f"/api/restocking/recommendations?budget={max_budget + 1}").json()
        assert data["items"]
        assert all(i["recommended_qty"] == i["shortfall"] for i in data["items"])

    def test_increasing_trend_prioritised(self, client):
        max_budget = client.get("/api/restocking/recommendations?budget=0").json()["max_budget"]
        items = client.get(f"/api/restocking/recommendations?budget={max_budget}").json()["items"]
        order = {"increasing": 0, "stable": 1, "decreasing": 2}
        ranks = [order[i["trend"]] for i in items]
        assert ranks == sorted(ranks)


class TestPlaceRestockOrder:
    def _recommendation(self, client):
        max_budget = client.get("/api/restocking/recommendations?budget=0").json()["max_budget"]
        return client.get(f"/api/restocking/recommendations?budget={max_budget}").json()["items"]

    def test_valid_order_appears_in_submitted_list(self, client):
        items = self._recommendation(client)[:2]
        payload = {"items": [{"sku": i["sku"], "quantity": 1} for i in items], "budget": 100000}
        response = client.post("/api/restocking/orders", json=payload)
        assert response.status_code == 201
        order = response.json()
        assert order["status"] == "Submitted"
        # Order lead time is that of its slowest line
        assert order["lead_time_days"] == max(l["lead_time_days"] for l in order["items"])

        listed = client.get("/api/restocking/orders").json()
        assert [o["id"] for o in listed] == [order["id"]]

    def test_orders_listed_newest_first(self, client):
        sku = self._recommendation(client)[0]["sku"]
        first = client.post("/api/restocking/orders", json={"items": [{"sku": sku, "quantity": 1}], "budget": 100000}).json()
        second = client.post("/api/restocking/orders", json={"items": [{"sku": sku, "quantity": 1}], "budget": 100000}).json()
        assert [o["id"] for o in client.get("/api/restocking/orders").json()] == [second["id"], first["id"]]

    def test_price_comes_from_inventory_not_client(self, client):
        sku = self._recommendation(client)[0]["sku"]
        unit_cost = client.get("/api/inventory").json()
        unit_cost = next(i["unit_cost"] for i in unit_cost if i["sku"] == sku)
        order = client.post("/api/restocking/orders", json={"items": [{"sku": sku, "quantity": 3}], "budget": 100000}).json()
        assert order["total_cost"] == pytest.approx(3 * unit_cost, abs=0.01)

    def test_over_budget_rejected(self, client):
        sku = self._recommendation(client)[0]["sku"]
        response = client.post("/api/restocking/orders", json={"items": [{"sku": sku, "quantity": 1000}], "budget": 1})
        assert response.status_code == 400
        assert client.get("/api/restocking/orders").json() == []

    def test_unknown_sku_rejected(self, client):
        response = client.post("/api/restocking/orders", json={"items": [{"sku": "NOPE-000", "quantity": 1}], "budget": 100000})
        assert response.status_code == 400

    @pytest.mark.parametrize("quantity", [0, -3])
    def test_non_positive_quantity_rejected(self, client, quantity):
        sku = self._recommendation(client)[0]["sku"]
        response = client.post("/api/restocking/orders", json={"items": [{"sku": sku, "quantity": quantity}], "budget": 100000})
        assert response.status_code == 422

    def test_empty_and_duplicate_items_rejected(self, client):
        assert client.post("/api/restocking/orders", json={"items": [], "budget": 100}).status_code == 422
        sku = self._recommendation(client)[0]["sku"]
        dup = {"items": [{"sku": sku, "quantity": 1}, {"sku": sku, "quantity": 1}], "budget": 100000}
        assert client.post("/api/restocking/orders", json=dup).status_code == 400


class TestRestockEdgeCases:
    def test_exact_max_budget_covers_every_shortfall(self, client):
        # Regression: float floor-division used to drop a unit when budget == max_budget
        max_budget = client.get("/api/restocking/recommendations?budget=0").json()["max_budget"]
        data = client.get(f"/api/restocking/recommendations?budget={max_budget}").json()
        assert all(i["recommended_qty"] == i["shortfall"] for i in data["items"])

    @pytest.mark.parametrize("budget", ["inf", "nan"])
    def test_non_finite_budget_rejected(self, client, budget):
        assert client.get(f"/api/restocking/recommendations?budget={budget}").status_code == 422

    def test_quantity_above_shortfall_rejected(self, client):
        top = client.get("/api/restocking/recommendations?budget=1000000").json()["items"][0]
        payload = {"items": [{"sku": top["sku"], "quantity": top["shortfall"] + 1}], "budget": 1000000}
        assert client.post("/api/restocking/orders", json=payload).status_code == 400

    def test_order_numbers_unique(self, client):
        top = client.get("/api/restocking/recommendations?budget=1000000").json()["items"][0]
        payload = {"items": [{"sku": top["sku"], "quantity": 1}], "budget": 1000000}
        ids = {client.post("/api/restocking/orders", json=payload).json()["id"] for _ in range(5)}
        assert len(ids) == 5
