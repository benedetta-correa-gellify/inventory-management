import itertools
import threading
from datetime import datetime, timedelta
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from typing import List, Optional
from pydantic import BaseModel, Field
from mock_data import inventory_items, orders, demand_forecasts, backlog_items, spending_summary, monthly_spending, category_spending, recent_transactions, purchase_orders, submitted_orders

app = FastAPI(title="Factory Inventory Management System")

# Quarter mapping for date filtering
QUARTER_MAP = {
    'Q1-2025': ['2025-01', '2025-02', '2025-03'],
    'Q2-2025': ['2025-04', '2025-05', '2025-06'],
    'Q3-2025': ['2025-07', '2025-08', '2025-09'],
    'Q4-2025': ['2025-10', '2025-11', '2025-12']
}

def filter_by_month(items: list, month: Optional[str]) -> list:
    """Filter items by month/quarter based on order_date field"""
    if not month or month == 'all':
        return items

    if month.startswith('Q'):
        # Handle quarters
        if month in QUARTER_MAP:
            months = QUARTER_MAP[month]
            return [item for item in items if any(m in item.get('order_date', '') for m in months)]
    else:
        # Direct month match
        return [item for item in items if month in item.get('order_date', '')]

    return items

def apply_filters(items: list, warehouse: Optional[str] = None, category: Optional[str] = None,
                 status: Optional[str] = None) -> list:
    """Apply common filters to a list of items"""
    filtered = items

    if warehouse and warehouse != 'all':
        filtered = [item for item in filtered if item.get('warehouse') == warehouse]

    if category and category != 'all':
        filtered = [item for item in filtered if item.get('category', '').lower() == category.lower()]

    if status and status != 'all':
        filtered = [item for item in filtered if item.get('status', '').lower() == status.lower()]

    return filtered

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Data models
class InventoryItem(BaseModel):
    id: str
    sku: str
    name: str
    category: str
    warehouse: str
    quantity_on_hand: int
    reorder_point: int
    unit_cost: float
    location: str
    last_updated: str
    lead_time_days: int

class Order(BaseModel):
    id: str
    order_number: str
    customer: str
    items: List[dict]
    status: str
    order_date: str
    expected_delivery: str
    total_value: float
    actual_delivery: Optional[str] = None
    warehouse: Optional[str] = None
    category: Optional[str] = None

class DemandForecast(BaseModel):
    id: str
    item_sku: str
    item_name: str
    current_demand: int
    forecasted_demand: int
    trend: str
    period: str

class BacklogItem(BaseModel):
    id: str
    order_id: str
    item_sku: str
    item_name: str
    quantity_needed: int
    quantity_available: int
    days_delayed: int
    priority: str
    has_purchase_order: Optional[bool] = False

class PurchaseOrder(BaseModel):
    id: str
    backlog_item_id: str
    supplier_name: str
    quantity: int
    unit_cost: float
    expected_delivery_date: str
    status: str
    created_date: str
    notes: Optional[str] = None

class CreatePurchaseOrderRequest(BaseModel):
    backlog_item_id: str
    supplier_name: str
    quantity: int
    unit_cost: float
    expected_delivery_date: str
    notes: Optional[str] = None

class RestockRecommendation(BaseModel):
    sku: str
    name: str
    trend: str
    current_stock: int
    forecasted_demand: int
    shortfall: int
    recommended_qty: int
    unit_cost: float
    line_cost: float
    lead_time_days: int

class RestockRecommendations(BaseModel):
    budget: float
    items: List[RestockRecommendation]
    total_cost: float
    budget_remaining: float
    # Cost to cover every shortfall in full; the UI uses it as the slider maximum
    max_budget: float

class RestockOrderLine(BaseModel):
    sku: str
    quantity: int = Field(gt=0)

class PlaceRestockOrderRequest(BaseModel):
    items: List[RestockOrderLine] = Field(min_length=1)
    budget: float = Field(ge=0, allow_inf_nan=False)

class SubmittedOrderItem(BaseModel):
    sku: str
    name: str
    quantity: int
    unit_cost: float
    line_cost: float
    lead_time_days: int

class SubmittedOrder(BaseModel):
    id: str
    order_number: str
    items: List[SubmittedOrderItem]
    total_cost: float
    budget: float
    submitted_at: str
    lead_time_days: int
    expected_delivery: str
    status: str

# Higher priority first: items with growing demand are restocked before flat/shrinking ones
TREND_PRIORITY = {"increasing": 0, "stable": 1, "decreasing": 2}

# Order numbers come from a counter guarded by a lock: sync endpoints run in a threadpool,
# so len(list)+1 could hand two concurrent requests the same number.
_order_seq = itertools.count(1)
_order_lock = threading.Lock()

def to_cents(amount: float) -> int:
    """Money as integer cents. Float floor-division drops units (0.3 // 0.1 == 2.0), so all
    budget/cost comparisons are done in cents; the client mirrors this per-line rounding."""
    return round(amount * 100)

# API endpoints
@app.get("/")
def root():
    return {"message": "Factory Inventory Management System API", "version": "1.0.0"}

@app.get("/api/inventory", response_model=List[InventoryItem])
def get_inventory(
    warehouse: Optional[str] = None,
    category: Optional[str] = None
):
    """Get all inventory items with optional filtering"""
    return apply_filters(inventory_items, warehouse, category)

@app.get("/api/inventory/{item_id}", response_model=InventoryItem)
def get_inventory_item(item_id: str):
    """Get a specific inventory item"""
    item = next((item for item in inventory_items if item["id"] == item_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    return item

@app.get("/api/orders", response_model=List[Order])
def get_orders(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get all orders with optional filtering"""
    filtered_orders = apply_filters(orders, warehouse, category, status)
    filtered_orders = filter_by_month(filtered_orders, month)
    return filtered_orders

@app.get("/api/orders/{order_id}", response_model=Order)
def get_order(order_id: str):
    """Get a specific order"""
    order = next((order for order in orders if order["id"] == order_id), None)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return order

@app.get("/api/demand", response_model=List[DemandForecast])
def get_demand_forecasts():
    """Get demand forecasts"""
    return demand_forecasts

@app.get("/api/backlog", response_model=List[BacklogItem])
def get_backlog():
    """Get backlog items with purchase order status"""
    # Add has_purchase_order flag to each backlog item
    result = []
    for item in backlog_items:
        item_dict = dict(item)
        # Check if this backlog item has a purchase order
        has_po = any(po["backlog_item_id"] == item["id"] for po in purchase_orders)
        item_dict["has_purchase_order"] = has_po
        result.append(item_dict)
    return result

def build_inventory_by_sku() -> dict:
    """Aggregate inventory per SKU. Stock is summed across warehouses; price, lead time and
    name come from the first record for that SKU. Shared by recommendations and order
    placement so both price an item identically."""
    by_sku = {}
    for inv in inventory_items:
        entry = by_sku.setdefault(inv["sku"], {"stock": 0, "unit_cost": inv["unit_cost"],
                                               "lead_time_days": inv["lead_time_days"], "name": inv["name"]})
        entry["stock"] += inv["quantity_on_hand"]
    return by_sku

def build_shortfalls() -> list:
    """Forecast items whose forecasted demand exceeds stock on hand, in restock priority order.

    Stock, unit cost and lead time come from inventory (joined by SKU) because the
    forecast data carries none of them. Forecast SKUs missing from inventory are skipped:
    they cannot be priced. Sort: trend priority first, then largest shortfall.
    """
    inventory_by_sku = build_inventory_by_sku()

    shortfalls = []
    for forecast in demand_forecasts:
        inv = inventory_by_sku.get(forecast["item_sku"])
        if not inv:
            continue
        shortfall = forecast["forecasted_demand"] - inv["stock"]
        if shortfall <= 0:
            continue
        shortfalls.append({
            "sku": forecast["item_sku"], "name": forecast["item_name"], "trend": forecast["trend"],
            "current_stock": inv["stock"], "forecasted_demand": forecast["forecasted_demand"],
            "shortfall": shortfall, "unit_cost": inv["unit_cost"], "lead_time_days": inv["lead_time_days"],
        })
    shortfalls.sort(key=lambda x: (TREND_PRIORITY.get(x["trend"], 3), -x["shortfall"]))
    return shortfalls

@app.get("/api/restocking/recommendations", response_model=RestockRecommendations)
def get_restock_recommendations(budget: float = Query(0, ge=0, allow_inf_nan=False)):
    """Recommend restock quantities that fit within the budget"""
    shortfalls = build_shortfalls()
    remaining_c = to_cents(budget)
    items = []
    for s in shortfalls:
        # Greedy fill: take the full shortfall if affordable, else as many whole units as remain.
        # Cheaper items later in the list can still fit after a partial/skipped line.
        cost_c = to_cents(s["unit_cost"])
        qty = min(s["shortfall"], remaining_c // cost_c) if cost_c > 0 else s["shortfall"]
        if qty <= 0:
            continue
        remaining_c -= qty * cost_c
        items.append({**s, "recommended_qty": qty, "line_cost": qty * cost_c / 100})

    total_cost = round(sum(i["line_cost"] for i in items), 2)
    return {
        "budget": budget,
        "items": items,
        "total_cost": total_cost,
        "budget_remaining": round(budget - total_cost, 2),
        "max_budget": sum(s["shortfall"] * to_cents(s["unit_cost"]) for s in shortfalls) / 100,
    }

@app.post("/api/restocking/orders", response_model=SubmittedOrder, status_code=201)
def place_restock_order(request: PlaceRestockOrderRequest):
    """Submit a restocking order. Prices and lead times are taken from inventory, not the client."""
    inventory_by_sku = build_inventory_by_sku()
    shortfall_by_sku = {s["sku"]: s["shortfall"] for s in build_shortfalls()}
    skus = [line.sku for line in request.items]
    if len(set(skus)) != len(skus):
        raise HTTPException(status_code=400, detail="Duplicate SKU in order")

    lines = []
    for line in request.items:
        inv = inventory_by_sku.get(line.sku)
        if not inv:
            raise HTTPException(status_code=400, detail=f"Unknown SKU {line.sku}")
        # Restocking only covers forecast shortfalls; ordering beyond that is rejected
        if line.quantity > shortfall_by_sku.get(line.sku, 0):
            raise HTTPException(status_code=400, detail=f"Quantity for {line.sku} exceeds its forecast shortfall")
        lines.append({
            "sku": line.sku, "name": inv["name"], "quantity": line.quantity,
            "unit_cost": inv["unit_cost"], "line_cost": line.quantity * to_cents(inv["unit_cost"]) / 100,
            "lead_time_days": inv["lead_time_days"],
        })

    total_c = sum(round(l["line_cost"] * 100) for l in lines)
    total_cost = total_c / 100
    # Compare in cents so float noise cannot flip the result; the client rounds per line the same way
    if total_c > to_cents(request.budget):
        raise HTTPException(status_code=400, detail="Order total exceeds budget")

    # The order arrives when its slowest line arrives
    lead_time = max(l["lead_time_days"] for l in lines)
    now = datetime.now()
    with _order_lock:
        number = next(_order_seq)
        order = {
            "id": f"SO-{number:04d}", "order_number": f"RST-{number:04d}", "items": lines,
            "total_cost": total_cost, "budget": request.budget,
            "submitted_at": now.isoformat(timespec="seconds"), "lead_time_days": lead_time,
            "expected_delivery": (now + timedelta(days=lead_time)).date().isoformat(), "status": "Submitted",
        }
        submitted_orders.append(order)
    # NOTE: placing an order does not change stock (demo has no receiving flow), so the same
    # shortfalls are recommended again afterwards.
    return order

@app.get("/api/restocking/orders", response_model=List[SubmittedOrder])
def get_submitted_orders():
    """Get submitted restocking orders, newest first"""
    return list(reversed(submitted_orders))

@app.get("/api/dashboard/summary")
def get_dashboard_summary(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get summary statistics for dashboard with optional filtering"""
    # Filter inventory
    filtered_inventory = apply_filters(inventory_items, warehouse, category)

    # Filter orders
    filtered_orders = apply_filters(orders, warehouse, category, status)
    filtered_orders = filter_by_month(filtered_orders, month)

    total_inventory_value = sum(item["quantity_on_hand"] * item["unit_cost"] for item in filtered_inventory)
    low_stock_items = len([item for item in filtered_inventory if item["quantity_on_hand"] <= item["reorder_point"]])
    pending_orders = len([order for order in filtered_orders if order["status"] in ["Processing", "Backordered"]])
    total_backlog_items = len(backlog_items)

    return {
        "total_inventory_value": round(total_inventory_value, 2),
        "low_stock_items": low_stock_items,
        "pending_orders": pending_orders,
        "total_backlog_items": total_backlog_items,
        "total_orders_value": sum(order["total_value"] for order in filtered_orders)
    }

@app.get("/api/spending/summary")
def get_spending_summary():
    """Get spending summary statistics"""
    return spending_summary

@app.get("/api/spending/monthly")
def get_monthly_spending():
    """Get monthly spending breakdown"""
    return monthly_spending

@app.get("/api/spending/categories")
def get_category_spending():
    """Get spending by category"""
    return category_spending

@app.get("/api/spending/transactions")
def get_recent_transactions():
    """Get recent transactions"""
    return recent_transactions

@app.get("/api/reports/quarterly")
def get_quarterly_reports():
    """Get quarterly performance reports"""
    # Calculate quarterly statistics from orders
    quarters = {}

    for order in orders:
        order_date = order.get('order_date', '')
        # Determine quarter
        if '2025-01' in order_date or '2025-02' in order_date or '2025-03' in order_date:
            quarter = 'Q1-2025'
        elif '2025-04' in order_date or '2025-05' in order_date or '2025-06' in order_date:
            quarter = 'Q2-2025'
        elif '2025-07' in order_date or '2025-08' in order_date or '2025-09' in order_date:
            quarter = 'Q3-2025'
        elif '2025-10' in order_date or '2025-11' in order_date or '2025-12' in order_date:
            quarter = 'Q4-2025'
        else:
            continue

        if quarter not in quarters:
            quarters[quarter] = {
                'quarter': quarter,
                'total_orders': 0,
                'total_revenue': 0,
                'delivered_orders': 0,
                'avg_order_value': 0
            }

        quarters[quarter]['total_orders'] += 1
        quarters[quarter]['total_revenue'] += order.get('total_value', 0)
        if order.get('status') == 'Delivered':
            quarters[quarter]['delivered_orders'] += 1

    # Calculate averages and fulfillment rate
    result = []
    for q, data in quarters.items():
        if data['total_orders'] > 0:
            data['avg_order_value'] = round(data['total_revenue'] / data['total_orders'], 2)
            data['fulfillment_rate'] = round((data['delivered_orders'] / data['total_orders']) * 100, 1)
        result.append(data)

    # Sort by quarter
    result.sort(key=lambda x: x['quarter'])
    return result

@app.get("/api/reports/monthly-trends")
def get_monthly_trends():
    """Get month-over-month trends"""
    months = {}

    for order in orders:
        order_date = order.get('order_date', '')
        if not order_date:
            continue

        # Extract month (format: YYYY-MM-DD)
        month = order_date[:7]  # Gets YYYY-MM

        if month not in months:
            months[month] = {
                'month': month,
                'order_count': 0,
                'revenue': 0,
                'delivered_count': 0
            }

        months[month]['order_count'] += 1
        months[month]['revenue'] += order.get('total_value', 0)
        if order.get('status') == 'Delivered':
            months[month]['delivered_count'] += 1

    # Convert to list and sort
    result = list(months.values())
    result.sort(key=lambda x: x['month'])
    return result

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8001)
