"""Name corrections for inventory. Counts continue to use the existing product key."""
import re
import unicodedata
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from auth import current_user
from db import api_doc, database

router = APIRouter(prefix="/api/nodes/{node_id}/inventory")
UNIDENTIFIED_PACKAGE = re.compile(r"^\s*unidentified[\s_-]+packages?[.!]?\s*$", re.IGNORECASE)
NAMED_PRODUCTS = {"$not": UNIDENTIFIED_PACKAGE}


def is_unidentified(name):
    return bool(UNIDENTIFIED_PACKAGE.fullmatch(name))


def name_key(value):
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(re.findall(r"[^\W_]+", plain))


class ProductNames:
    def __init__(self, db, node_id=None):
        query = {} if node_id is None else {"node_id": node_id}
        self.corrections = {}
        self.aliases = {}
        self.labels = {}
        self.current_names = set()
        if node_id is not None:
            self.current_names = {name_key(row["name"]) for row in db.inventory.find(query, {"name": 1})}
        for row in db.product_names.find(query):
            node, source = row["node_id"], row["source_name"]
            if is_unidentified(source) or is_unidentified(row["name"]):
                continue
            self.corrections[node, source] = row
            for table, keys in ((self.aliases, row["aliases"]), (self.labels, row.get("labels", []))):
                for key in keys:
                    candidates = table.setdefault((node, key), set())
                    candidates.add(source)

    def resolve(self, node_id, name, label=""):
        if (node_id, name) in self.corrections:
            return name
        key = name_key(name)
        matches = self.aliases.get((node_id, key), set())
        if len(matches) == 1:
            return next(iter(matches))
        label_matches = self.labels.get((node_id, name_key(label)), set())
        if not matches and key not in self.current_names and len(label_matches) == 1:
            return next(iter(label_matches))
        return name

    def display(self, node_id, name):
        correction = self.corrections.get((node_id, name))
        return correction["name"] if correction else name

    def inventory_row(self, row):
        item = api_doc(row)
        item["source_name"] = item["name"]
        corrected = self.corrections.get((item["node_id"], item["name"]))
        if corrected:
            item.update(name=corrected["name"], name_corrected=True, name_reference=None)
        label = (item.get("label_text") or "").strip()
        item["display_name"] = label if label and item.get("label_confirmed") and not corrected else item["name"]
        return item


class NameCorrection(BaseModel):
    source_name: str = Field(min_length=1, max_length=300)
    name: str = Field(min_length=1, max_length=160)


@router.patch("/name")
def correct_name(node_id: str, body: NameCorrection, user=Depends(current_user)):
    name = " ".join(body.name.split())
    key = name_key(name)
    if not key or is_unidentified(name):
        raise HTTPException(status_code=400, detail="Enter a product name")
    db = database()
    item = db.inventory.find_one({"node_id": node_id, "name": body.source_name})
    if item is None or is_unidentified(body.source_name):
        raise HTTPException(status_code=404, detail="This product is no longer listed for the node")
    corrections = ProductNames(db, node_id)
    for row in db.inventory.find({"node_id": node_id, "name": {"$ne": body.source_name}}, {"name": 1}):
        if name_key(corrections.display(node_id, row["name"])) == key:
            raise HTTPException(status_code=409, detail="Another product on this node already uses that name")
    existing = corrections.corrections.get((node_id, body.source_name), {})
    aliases = {key, name_key(body.source_name)}
    if existing:
        aliases.add(name_key(existing["name"]))
    label = name_key(item.get("label_text") or "")
    db.product_names.update_one(
        {"node_id": node_id, "source_name": body.source_name},
        {"$set": {"name": name, "updated_by": user["id"], "updated_at": datetime.now(timezone.utc)},
         "$addToSet": {"aliases": {"$each": sorted(aliases - {""})},
                       "labels": {"$each": [label] if len(label) >= 8 else []}}},
        upsert=True,
    )
    return ProductNames(db, node_id).inventory_row(item)
