import pandas as pd
import pm4py

# Create sample business event data
data = [
    ["Order 1", "Order Received", "2026-12-01 09:00:00"],
    ["Order 1", "Payment Processed", "2026-12-01 09:05:00"],
    ["Order 1", "Inventory Checked", "2026-12-01 09:10:00"],
    ["Order 1", "Product Shipped", "2026-12-01 10:00:00"],
    ["Order 1", "Order Delivered", "2026-12-02 12:00:00"],

    ["Order 2", "Order Received", "2026-12-01 10:00:00"],
    ["Order 2", "Payment Processed", "2026-12-01 10:10:00"],
    ["Order 2", "Inventory Checked", "2026-12-01 10:20:00"],
    ["Order 2", "Product Shipped", "2026-12-02 09:00:00"],
    ["Order 2", "Order Delivered", "2026-12-03 11:00:00"],

    ["Order 3", "Order Received", "2026-12-02 09:00:00"],
    ["Order 3", "Payment Processed", "2026-12-02 09:05:00"],
    ["Order 3", "Inventory Checked", "2026-12-02 09:15:00"],
    ["Order 3", "Product Shipped", "2026-12-02 11:00:00"],
    ["Order 3", "Order Delivered", "2026-12-03 10:00:00"],

    ["Order 4", "Order Received", "2026-12-03 09:00:00"],
    ["Order 4", "Payment Processed", "2026-12-03 09:10:00"],
    ["Order 4", "Inventory Checked", "2026-12-03 09:20:00"],
    ["Order 4", "Inventory Restocked", "2026-12-04 10:00:00"],
    ["Order 4", "Product Shipped", "2026-12-05 09:00:00"],
    ["Order 4", "Order Delivered", "2026-12-06 12:00:00"],

    ["Order 5", "Order Received", "2026-12-04 09:00:00"],
    ["Order 5", "Payment Processed", "2026-12-04 09:05:00"],
    ["Order 5", "Inventory Checked", "2026-12-04 09:15:00"],
    ["Order 5", "Product Shipped", "2026-12-04 12:00:00"],
    ["Order 5", "Order Delivered", "2026-12-05 10:00:00"],
]

df = pd.DataFrame(
    data,
    columns=["case_id", "activity", "timestamp"]
)

df["timestamp"] = pd.to_datetime(df["timestamp"])

# Format data for PM4Py
event_log = pm4py.format_dataframe(
    df,
    case_id="case_id",
    activity_key="activity",
    timestamp_key="timestamp"
)

# Discover business process
tree = pm4py.discover_process_tree_inductive(event_log)

# Visualize discovered process
pm4py.view_process_tree(tree)

# Discover directly-follows graph
dfg, start_activities, end_activities = pm4py.discover_dfg(event_log)

# Visualize workflow
pm4py.view_dfg(dfg, start_activities, end_activities)

print("Process mining completed!")
