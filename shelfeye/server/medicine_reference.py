"""Look up evidence for a recognized medicine name without making substitutions."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import time
from urllib.parse import urlencode

import requests

from inventory_names import name_key

DAILYMED = "https://dailymed.nlm.nih.gov/dailymed"
# DailyMed covers U.S. labeling. This UK product information confirms the Epilim brand.
EPILIM_REFERENCE = "https://www.medicines.org.uk/emc/product/3987/smpc"


@lru_cache(maxsize=512)
def _reference(key, day):
    if key in ("epilim", "epilim chrono"):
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
