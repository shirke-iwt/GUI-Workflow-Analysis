"""
eLabFTW link graph
------------------
Flow:
  1) pick a team
  2) pick experiment categories (or all)
  3) pick resource categories (or all)
  4) get an interactive network graph (HTML) of experiment <-> resource links

Install:  pip install requests python-dotenv pyvis
Run:      python elab_link_graph.py
          python elab_link_graph.py --debug      (print raw link fields)
          python elab_link_graph.py --exp-links  (also draw experiment<->experiment links)
"""
import argparse
import json
import os
import webbrowser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
from dotenv import load_dotenv
from pyvis.network import Network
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

PALETTE = ["#e8341c", "#1f77b4", "#2ca02c", "#ff9f1c", "#9467bd", "#17becf",
           "#e377c2", "#8c564b", "#bcbd22", "#7f7f7f", "#d62728", "#00a8a8"]

# link fields exposed by the eLabFTW API v2 on an experiment
ITEM_LINK_KEYS = ("items_links", "related_items_links")
EXP_LINK_KEYS = ("experiments_links", "related_experiments_links")


# --------------------------------------------------------------------------- API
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


def cat_of(entity):
    return str(entity.get("category_title") or "Uncategorized")


def parse_links(value):
    """Return a list of link objects, even if the API sent a JSON string or null."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return value if isinstance(value, list) else []


def link_id(link):
    if not isinstance(link, dict):
        return int(link) if str(link).isdigit() else None
    for k in ("itemid", "link_id", "item_id", "id"):
        v = link.get(k)
        if v is not None and str(v).isdigit():
            return int(v)
    return None


def fetch_links(session, exp_id, debug=False):
    """Return (item_ids, experiment_ids, counts) linked to/from one experiment."""
    exp = session.get(f"{base_url}/experiments/{exp_id}").json()
    counts = Counter()
    items, exps = set(), set()

    def collect(target, raw_links, source):
        for l in parse_links(raw_links):
            i = link_id(l)
            if i:
                target.add(i)
                counts[source] += 1

    for key in ITEM_LINK_KEYS:
        collect(items, exp.get(key), key)
    for key in EXP_LINK_KEYS:
        collect(exps, exp.get(key), key)

    # fall back to the sub-endpoints if the entity itself gave us nothing
    if not items:
        r = session.get(f"{base_url}/experiments/{exp_id}/items_links")
        if r.ok:
            collect(items, r.json(), "endpoint /items_links")
        else:
            counts[f"endpoint /items_links HTTP {r.status_code}"] += 1
    if not exps:
        r = session.get(f"{base_url}/experiments/{exp_id}/experiments_links")
        if r.ok:
            collect(exps, r.json(), "endpoint /experiments_links")
        else:
            counts[f"endpoint /experiments_links HTTP {r.status_code}"] += 1

    if debug:
        keys = [k for k in exp if "link" in k.lower() or "related" in k.lower()]
        print(f"DEBUG exp {exp_id}: link-like keys {keys}; found {dict(counts)}")
        for key in ITEM_LINK_KEYS + EXP_LINK_KEYS:
            sample = parse_links(exp.get(key))
            if sample:
                print(f"DEBUG raw {key}[0]:", json.dumps(sample[0], indent=2))
    return items, exps, counts


# --------------------------------------------------------------------------- CLI pickers
def pick_one(title, labels):
    print(f"\n{title}")
    for i, lab in enumerate(labels, 1):
        print(f"  {i}. {lab}")
    while True:
        s = input("Choose a number: ").strip()
        if s.isdigit() and 1 <= int(s) <= len(labels):
            return int(s) - 1
        print("  invalid choice")


def pick_many(title, counter):
    cats = sorted(counter)
    print(f"\n{title}")
    for i, c in enumerate(cats, 1):
        print(f"  {i}. {c}  ({counter[c]})")
    s = input("Numbers separated by commas (Enter = all): ").strip()
    if not s:
        return set(cats)
    chosen = {cats[int(x) - 1] for x in s.replace(" ", "").split(",")
              if x.isdigit() and 1 <= int(x) <= len(cats)}
    return chosen or set(cats)


# --------------------------------------------------------------------------- graph
def build_graph(team_name, experiments, resources, links, exp_links, show_exp_links, out):
    exp_cats = sorted({cat_of(e) for e in experiments})
    res_cats = sorted({cat_of(r) for r in resources.values()})
    colour = {("E", c): PALETTE[i % len(PALETTE)] for i, c in enumerate(exp_cats)}
    colour.update({("R", c): PALETTE[(i + len(exp_cats)) % len(PALETTE)]
                   for i, c in enumerate(res_cats)})

    degree = Counter()
    edges = []
    for exp_id, item_ids in links.items():
        for rid in item_ids:
            if rid in resources:
                edges.append((f"e{exp_id}", f"r{rid}", False))
                degree[f"e{exp_id}"] += 1
                degree[f"r{rid}"] += 1
    if show_exp_links:
        ids = {e["id"] for e in experiments}
        seen = set()
        for exp_id, targets in exp_links.items():
            for t in targets:
                pair = tuple(sorted((exp_id, t)))
                if t in ids and t != exp_id and pair not in seen:
                    seen.add(pair)
                    edges.append((f"e{exp_id}", f"e{t}", True))
                    degree[f"e{exp_id}"] += 1
                    degree[f"e{t}"] += 1

    used = {n for a, b, _ in edges for n in (a, b)}
    top = sorted(degree.values(), reverse=True)
    label_threshold = top[min(len(top) - 1, 14)] if top else 0   # label the ~15 biggest hubs

    net = Network(height="100vh", width="100%", bgcolor="#ffffff",
                  font_color="#222222", cdn_resources="in_line")

    for e in experiments:
        nid = f"e{e['id']}"
        if nid not in used:
            continue
        d = degree[nid]
        net.add_node(nid, label=e.get("title", nid) if d >= label_threshold else " ",
                     title=f"<b>Experiment #{e['id']}</b><br>{e.get('title','')}"
                           f"<br>Category: {cat_of(e)}<br>Links: {d}",
                     shape="dot", size=8 + d * 2.5, color=colour[("E", cat_of(e))],
                     borderWidth=2, font={"size": 12 + min(d, 12)})
    for rid, r in resources.items():
        nid = f"r{rid}"
        if nid not in used:
            continue
        d = degree[nid]
        net.add_node(nid, label=r.get("title", nid) if d >= label_threshold else " ",
                     title=f"<b>Resource #{rid}</b><br>{r.get('title','')}"
                           f"<br>Category: {cat_of(r)}<br>Used by: {d}",
                     shape="square", size=8 + d * 2.5, color=colour[("R", cat_of(r))],
                     borderWidth=2, font={"size": 12 + min(d, 12)})
    for a, b, dashed in edges:
        net.add_edge(a, b, color={"color": "#999999", "opacity": 0.55},
                     width=1.4, dashes=dashed)

    net.set_options(json.dumps({
        "physics": {"solver": "forceAtlas2Based",
                    "forceAtlas2Based": {"gravitationalConstant": -70, "springLength": 110,
                                         "springConstant": 0.05, "avoidOverlap": 0.6},
                    "stabilization": {"iterations": 250}},
        "interaction": {"hover": True, "tooltipDelay": 80, "navigationButtons": True,
                        "hideEdgesOnDrag": True},
        "edges": {"smooth": False},
    }))
    net.write_html(out, notebook=False, open_browser=False)

    # legend + header injected into the generated file
    legend = "".join(
        f'<div><span style="display:inline-block;width:12px;height:12px;'
        f'background:{colour[(k, c)]};border-radius:{"50%" if k == "E" else "2px"};'
        f'margin-right:6px"></span>{kind}: {c}</div>'
        for k, kind, cats in (("E", "Experiment", exp_cats), ("R", "Resource", res_cats))
        for c in cats)
    panel = (f'<div style="position:fixed;top:12px;left:12px;z-index:10;background:#fffd;'
             f'padding:10px 14px;border:1px solid #ddd;border-radius:8px;'
             f'font:13px sans-serif;max-width:260px">'
             f'<b>{team_name}</b><br>{len(used)} nodes · {len(edges)} links'
             f'<hr style="border:0;border-top:1px solid #eee">{legend}'
             f'<div style="margin-top:6px;color:#777">● experiment &nbsp; ■ resource<br>'
             f'Size = number of links. Hover for details.</div></div>')
    html = Path(out).read_text(encoding="utf-8").replace("</body>", panel + "</body>")
    Path(out).write_text(html, encoding="utf-8")
    return len(used), len(edges)


# --------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exp-links", action="store_true", help="also draw experiment<->experiment links")
    ap.add_argument("--debug", action="store_true")
    args = ap.parse_args()

    # 1) team
    teams = {}
    for tid, key in team_keys.items():
        s = requests.Session()
        s.headers.update({"Authorization": key})
        s.verify = False
        teams[tid] = (s, s.get(f"{base_url}/teams/current").json()["name"])
    ids = list(teams)
    idx = pick_one("Select a team:", [f"{teams[i][1]} (id {i})" for i in ids])
    session, team_name = teams[ids[idx]]

    print("\nLoading experiments and resources ...")
    experiments_all = get_all(session, f"{base_url}/experiments")
    resources_all = get_all(session, f"{base_url}/items")

    # 2) experiment categories, 3) resource categories
    exp_sel = pick_many("Experiment categories:", Counter(cat_of(e) for e in experiments_all))
    res_sel = pick_many("Resource categories:", Counter(cat_of(r) for r in resources_all))

    experiments = [e for e in experiments_all if cat_of(e) in exp_sel]
    resources = {r["id"]: r for r in resources_all if cat_of(r) in res_sel}

    # fetch links for each selected experiment (parallel)
    print(f"Fetching links for {len(experiments)} experiments ...")
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda e: fetch_links(session, e["id"], args.debug), experiments))
    links = {e["id"]: r[0] for e, r in zip(experiments, results)}
    exp_links = {e["id"]: r[1] for e, r in zip(experiments, results)}
    source_counts = Counter()
    for r in results:
        source_counts.update(r[2])

    # diagnostics: where do links come from / get lost?
    all_res_ids = {r["id"] for r in resources_all}
    raw = sum(len(v) for v in links.values())
    kept = sum(1 for v in links.values() for i in v if i in resources)
    other_cat = sum(1 for v in links.values() for i in v if i in all_res_ids and i not in resources)
    unknown = raw - kept - other_cat
    exp_raw = sum(len(v) for v in exp_links.values())

    print(f"\nExperiments with >=1 resource link: {sum(1 for v in links.values() if v)}/{len(experiments)}")
    print(f"Raw resource links: {raw}  |  experiment<->experiment links: {exp_raw}")
    print(f"  kept (in selected resource categories): {kept}")
    print(f"  dropped (resource in a category you did not select): {other_cat}")
    print(f"  dropped (id not found in /items list): {unknown}")
    print("Where links were found:", dict(source_counts) or "nowhere")
    if raw and not kept:
        print("  -> Links exist but none match. Re-run and select ALL resource categories.")
    if raw == 0 and exp_raw == 0:
        print("  -> The API returned no links for these experiments. Re-run with --debug and check "
              "the link-like keys / HTTP codes it prints.")

    # if there are no resource links but there are experiment links, show those instead
    show_exp = args.exp_links or (raw == 0 and exp_raw > 0)
    if show_exp and not args.exp_links:
        print("  -> No resource links, but experiment<->experiment links exist: drawing those.")

    # 4) draw
    out = str(Path(__file__).parent / f"link_graph_{team_name.replace(' ', '_')}.html")
    n, m = build_graph(team_name, experiments, resources, links, exp_links, show_exp, out)
    print(f"\nDone: {n} nodes, {m} links -> {out}")
    if n == 0:
        print("Nothing to draw for this selection.")
    else:
        webbrowser.open(Path(out).as_uri())


if __name__ == "__main__":
    main()