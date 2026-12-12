"""Inventory searches use displayed product names and permanent node numbers."""
import re

from inventory_names import name_key

NODE_NUMBER = re.compile(r"(?:node[\s\-\u2010-\u2015]*)?([0-9]+)", re.IGNORECASE)


def _tokens(text):
    return re.findall(r"[^\W\d_]+|\d+", name_key(text))


def _matches(query, value):
    words = _tokens(value)
    return all(any(word == term if term.isdecimal() else word.startswith(term) for word in words) for term in query)


def inventory_matches(db, query, rows_for):
    query = query.strip()
    node_ids = set()
    shelf_ids = set()
    number = NODE_NUMBER.fullmatch(query)
    if number:
        digits = number[1].lstrip("0")
        if digits and len(digits) <= 6:
            node = db.camera_numbers.find_one({"number": int(digits)}, {"_id": 1})
            if node:
                return {"node_ids": [node["_id"]], "shelf_ids": [], "rows": list(rows_for({"node_id": node["_id"]}))}
        return {"node_ids": [], "shelf_ids": [], "rows": []}

    terms = _tokens(query)
    if not terms:
        return {"node_ids": [], "shelf_ids": [], "rows": []}

    if terms in (["node"], ["nodes"]):
        # Match the dashboard's groups, including cameras and shelf assignments
        # that have not sent an inventory reading yet.
        rows = list(rows_for({}))
        registered = set(db.cameras.distinct("_id")) | set(db.nodes.distinct("_id"))
        assigned = db.shelves.distinct("node_id", {"node_id": {"$type": "string"}})
        all_nodes = registered | set(assigned) | {row["node_id"] for row in rows}
        return {"node_ids": sorted(all_nodes), "shelf_ids": [], "rows": rows}

    # An exact internal device ID is also direct navigation to that node.
    key = query.lower()
    if any(table.find_one({field: key}, {"_id": 1}) for table, field in (
        (db.nodes, "_id"), (db.cameras, "_id"), (db.inventory, "node_id"),
    )):
        return {"node_ids": [key], "shelf_ids": [], "rows": list(rows_for({"node_id": key}))}

    for camera in db.cameras.find({}, {"name": 1}):
        if _matches(terms, camera.get("name") or ""):
            node_ids.add(camera["_id"])
    if any("node".startswith(term) for term in terms):
        for node in db.camera_numbers.find({}, {"number": 1}):
            if _matches(terms, f"Node-{node['number']}"):
                node_ids.add(node["_id"])
    for shelf in db.shelves.find({}, {"name": 1, "node_id": 1}):
        if _matches(terms, shelf.get("name") or ""):
            if shelf.get("node_id"):
                node_ids.add(shelf["node_id"])
            else:
                shelf_ids.add(str(shelf["_id"]))

    return {
        "node_ids": sorted(node_ids),
        "shelf_ids": sorted(shelf_ids),
        "rows": [row for row in rows_for({})
                 if row["node_id"] in node_ids or _matches(terms, row["display_name"])],
    }
