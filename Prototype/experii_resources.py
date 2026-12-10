import os
from pathlib import Path
from collections import Counter
from textwrap import fill
from dotenv import load_dotenv
import requests
from tabulate import tabulate
from urllib3.exceptions import InsecureRequestWarning
requests.packages.urllib3.disable_warnings(InsecureRequestWarning)


load_dotenv(Path(__file__).parent / "new.env")
web_url = os.environ["ELABFTW_SERVER"].rstrip("/")
base_url = web_url + "/api/v2"


team_keys = {
    1: os.environ["VT_RST_TEAM"],
    2: os.environ["WT_WB_TEAM"],
    3: os.environ["WT_SM_TEAM"],
    4: os.environ["DEFAULT_TEAM"],
}


def get_all(session, endpoint):
    results, offset, limit = [], 0, 100
    while True:
        r = session.get(endpoint, params={"limit": limit, "offset": offset})
        r.raise_for_status()
        batch = r.json()
        if not batch:
            break
        results.extend(batch)
        if len(batch) < limit:
            break
        offset += limit
    return results


def wrap(text, width=40):
    return fill(text, width=width)


rows = []
for team_id, key in team_keys.items():
    session = requests.Session()
    session.headers.update({"Authorization": key})
    session.verify = False


    team = session.get(f"{base_url}/teams/current").json()
    experiments = get_all(session, f"{base_url}/experiments")
    resources   = get_all(session, f"{base_url}/items")


    cat_counts = Counter(
        str(r.get("category_title") or "Uncategorized") for r in resources
    )
    per_category = ", ".join(f"{cat}: {n}" for cat, n in sorted(cat_counts.items()))


    exp_cat_counts = Counter(
        str(r.get("category_title") or "Uncategorized") for r in experiments
    )
    exp_per_category = ", ".join(f"{cat}: {n}" for cat, n in sorted(exp_cat_counts.items()))


    rows.append([team["id"], team["name"], len(experiments), wrap(exp_per_category),
                 len(resources), wrap(per_category)])


print(tabulate(rows,
               headers=["Team ID", "Team Name", "Experiments", "Experiments per Category",
                        "Resources", "Resources per Category"],
               tablefmt="grid"))