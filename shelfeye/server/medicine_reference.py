"""Look up evidence for a recognized medicine name without making substitutions."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import time
import re
from urllib.parse import urlencode

import requests

from inventory_names import name_key

DAILYMED = "https://dailymed.nlm.nih.gov/dailymed"
# DailyMed covers U.S. labeling. Use the UK product family or the exact observed strength for Epilim Chrono.
EMC = "https://www.medicines.org.uk/emc"
EPILIM_REFERENCE = f"{EMC}/search?q=epilim"
CHRONO_REFERENCE = f"{EMC}/search?q=epilim%20chrono"
CHRONO_PRODUCTS = {"200": "3979", "300": "3987", "500": "1444"}


def chrono_label_reference(name, label, confirmed):
    if name_key(name) != "epilim chrono":
        return None
    strength = re.search(r"(?:^| )(200|300|500)(?:\s*mg)?$", label.strip(), re.IGNORECASE) if confirmed else None
    return f"{EMC}/product/{CHRONO_PRODUCTS[strength[1]]}/smpc" if strength else CHRONO_REFERENCE


@lru_cache(maxsize=512)
def _reference(key, day):
    if key == "epilim chrono":
        return CHRONO_REFERENCE
    if key == "epilim":
        return EPILIM_REFERENCE
    try:
        response = requests.get(
            f"{DAILYMED}/services/v2/drugnames.json",
            params={"drug_name": key, "pagesize": 20},
            timeout=(1.5, 2.5),
            allow_redirects=False,
        )
        if response.status_code == 200 and any(
            name_key(row.get("drug_name", "")) == key for row in response.json()["data"]
        ):
            return f"{DAILYMED}/search.cfm?{urlencode({'query': key})}"
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
        return None
    return None


def medicine_references(names):
    day = int(time.time() // 86400)
    candidates = [name for name in names if 2 <= len(name_key(name)) <= 160][:12]
    with ThreadPoolExecutor(max_workers=4) as pool:
        links = pool.map(lambda name: _reference(name_key(name), day), candidates)
        return {name: url for name, url in zip(candidates, links) if url}
