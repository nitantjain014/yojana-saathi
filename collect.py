"""Collects schemes from myScheme into files our app can read.

LIMIT=30 -> quick test (a few requests, writes a report in collect_log.txt)
LIMIT=0  -> collect everything (takes a long time, resumes if run again)

Output:
  schemes.json        -> one short record per scheme (used for the list page)
  details/<slug>.json -> full details of one scheme (used for page 6)
  collect_log.txt     -> what happened, including how many schemes each filter returned
"""
import html
import json
import os
import time

import requests

BASE = "https://www.myscheme.gov.in"
LIST_URL = BASE + "/api/apisetu/search/schemes"
DETAIL_URL = BASE + "/api/apisetu/schemes"
HEAD = {
    "User-Agent": "YojanaSaathi-student-project/1.0 (github.com/nitantjain014/yojana-saathi)",
    "Accept": "application/json",
}
DELAY = 0.4  # seconds between requests, so we do not overload their server
LIMIT = int(os.environ.get("LIMIT") or 0)
LANGS = [x.strip() for x in (os.environ.get("LANGS") or "en,hi").split(",") if x.strip()]
DETAILS = (os.environ.get("DETAILS") or "all").strip()  # all | none | wanted (reads wanted.txt)
GENDERS = ["Male", "Female", "Transgender"]
# one query per exact age from 14 to 75, plus two edge groups
AGE_QUERIES = [(0, 13)] + [(a, a) for a in range(14, 76)] + [(76, 100)]

LOG = []


def log(msg):
    print(msg, flush=True)
    LOG.append(msg)


def get_json(url, params):
    last = None
    for attempt in range(3):
        try:
            r = requests.get(url, params=params, headers=HEAD, timeout=40)
            r.raise_for_status()
            time.sleep(DELAY)
            return r.json()
        except Exception as e:  # network or server problem: wait and retry
            last = e
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"{url} {params}: {last}")


def qjson(filters):
    return json.dumps(filters, separators=(",", ":"))


def list_page(filters, start, size, lang="en"):
    j = get_json(LIST_URL, {"lang": lang, "q": qjson(filters), "keyword": "", "sort": "",
                            "from": start, "size": size})
    hits = j["data"]["hits"]
    return hits["items"], hits["page"]["total"]


def list_all(filters, size, first_page_only=False):
    """Returns (items, total). first_page_only is used for quick tests."""
    items, total = list_page(filters, 0, size)
    if first_page_only:
        return items, total
    start = size
    while start < total:
        more, _ = list_page(filters, start, size)
        if not more:
            break
        items += more
        start += size
    return items, total


# ---- turning myScheme's rich text into plain text ----
def txt(n):
    if isinstance(n, list):
        return "".join(txt(x) for x in n)
    if not isinstance(n, dict):
        return str(n or "")
    if "text" in n and "children" not in n:
        return n["text"]
    return "".join(txt(c) for c in n.get("children", []))


def blocks(nodes):
    lines = []
    for n in nodes or []:
        if not isinstance(n, dict):
            continue
        ch = n.get("children", [])
        if ch and all(isinstance(c, dict) and c.get("type") == "list_item" for c in ch):
            lines += ["- " + txt(c).strip() for c in ch]
        else:
            s = txt(n).strip()
            if s:
                lines.append(s)
    return "\n".join(l for l in lines if l.strip("- "))


def compact(en):
    b = en.get("basicDetails") or {}
    c = en.get("schemeContent") or {}
    e = en.get("eligibilityCriteria") or {}
    apply_ = []
    for a in en.get("applicationProcess") or []:
        apply_.append({"mode": a.get("mode"), "url": a.get("url"), "steps": blocks(a.get("process"))})
    docs = ""
    try:
        d = en.get("documents_required")
        if isinstance(d, list):
            docs = blocks(d)
    except Exception:
        pass
    return {
        "name": b.get("schemeName"),
        "short": b.get("schemeShortTitle"),
        "level": (b.get("level") or {}).get("label"),
        "ministry": (b.get("nodalMinistryName") or {}).get("label"),
        "categories": [x.get("label") for x in (b.get("schemeCategory") or [])],
        "tags": b.get("tags") or [],
        "brief": html.unescape(c.get("briefDescription") or "").strip(),
        "details": html.unescape(c.get("detailedDescription_md") or blocks(c.get("detailedDescription")) or "").replace("<br>", "").strip(),
        "benefits": blocks(c.get("benefits")),
        "eligibility": html.unescape(e.get("eligibilityDescription_md") or blocks(e.get("eligibilityDescription")) or "").strip(),
        "exclusions": blocks(c.get("exclusions")),
        "apply": apply_,
        "documents": docs,
        "logo": c.get("schemeImageUrl") or "",
    }


def fetch_detail(slug, lang):
    j = get_json(DETAIL_URL, {"slug": slug, "lang": lang})
    data = j.get("data") or {}
    block = data.get(lang)
    return compact(block) if block else None


def main():
    os.makedirs("details", exist_ok=True)
    quick = LIMIT > 0
    log(f"Mode: {'QUICK TEST' if quick else 'FULL'}  limit={LIMIT}  langs={LANGS}")

    # 1. how many schemes can one request return?
    size = 10
    try:
        items, total = list_page([], 0, 100)
        if len(items) > 10:
            size = 100
        log(f"Asked for 100 per page, got {len(items)}. Total schemes: {total}. Using size={size}.")
    except Exception as e:
        log(f"List test failed: {e}")
        return

    # 2. the full list (no filter)
    items, total = list_all([], size, first_page_only=quick)
    index = {}
    for it in items:
        f = it.get("fields", {})
        slug = f.get("slug")
        if not slug:
            continue
        index[slug] = {
            "s": slug,
            "n": f.get("schemeName"),
            "sh": f.get("schemeShortTitle"),
            "l": f.get("level"),
            "st": f.get("beneficiaryState") or [],
            "c": f.get("schemeCategory") or [],
            "t": f.get("tags") or [],
            "b": (f.get("briefDescription") or "")[:200],
            "cl": f.get("schemeCloseDate"),
            "g": [],
            "a": [],
        }
    log(f"No filter: total={total}, collected {len(index)}")

    # 3. which filters does myScheme offer? (names only, to learn what we can use)
    try:
        j = get_json(LIST_URL, {"lang": "en", "q": "[]", "keyword": "", "sort": "", "from": 0, "size": 1})
        for fct in j["data"].get("facets", []):
            ents = fct.get("entries") or []
            names = [str(e.get("label")) for e in ents[:6]]
            extra = {k: v for k, v in fct.items() if k not in ("entries",)}
            log(f"Facet {extra}: {len(ents)} options, e.g. {names}")
    except Exception as e:
        log(f"Facet listing failed: {e}")

    # 4. which schemes does myScheme return for each gender and exact age?
    probes = [("gender", g, g, [{"identifier": "gender", "value": g}]) for g in GENDERS]
    for lo, hi in AGE_QUERIES:
        if quick and (lo, hi) != (35, 35):
            continue
        probes.append(("age", (lo, hi), f"{lo}-{hi}", [{"identifier": "age-general", "min": lo, "max": hi}]))
    gender_hits = {}
    age_hits = {}
    for kind, key, label, filt in probes:
        try:
            got, tot = list_all(filt, size, first_page_only=quick)
        except Exception as e:
            log(f"Filter {kind}={label}: FAILED ({e})")
            continue
        if kind == "gender" or label in ("0-13", "35-35", "76-100") or quick:
            log(f"Filter {kind}={label}: total={tot}")
        slugset = {(it.get("fields") or {}).get("slug") for it in got}
        (gender_hits if kind == "gender" else age_hits)[key] = slugset
    if not quick:
        for slug, rec in index.items():
            rec["g"] = [g for g in GENDERS if g in gender_hits and slug in gender_hits[g]]
            spans = []
            for lo, hi in AGE_QUERIES:
                if (lo, hi) in age_hits and slug in age_hits[(lo, hi)]:
                    if spans and spans[-1][1] == lo - 1:
                        spans[-1][1] = hi
                    else:
                        spans.append([lo, hi])
            # None means "no age limit found" (appears for every age)
            rec["a"] = None if spans == [[0, 100]] or not age_hits else spans

    # 5. summary of what we collected, so we can decide which schemes matter
    from collections import Counter
    log("Levels: " + str(dict(Counter(r["l"] for r in index.values()))))
    cats = Counter(c for r in index.values() for c in r["c"])
    log("Categories: " + str(dict(cats.most_common(30))))
    central = [r for r in index.values() if r["l"] == "Central"]
    tags = Counter(t for r in central for t in r["t"])
    log(f"Central schemes: {len(central)}. Top tags there: " + str(dict(tags.most_common(80))))
    log("Gender-targeted: " + str({g: sum(1 for r in index.values() if g in r['g']) for g in GENDERS}))
    log("Schemes with an age limit: " + str(sum(1 for r in index.values() if r['a'] is not None)))
    save_index(index, quick)

    # 6. details of each scheme, in each language
    slugs = list(index.keys())
    if DETAILS == "none":
        slugs = []
    elif DETAILS == "wanted" and os.path.exists("wanted.txt"):
        want = {x.strip() for x in open("wanted.txt", encoding="utf-8") if x.strip()}
        slugs = [x for x in slugs if x in want]
    if quick:
        slugs = slugs[:LIMIT]
    log(f"Fetching details for {len(slugs)} schemes in {LANGS}")
    for i, slug in enumerate(slugs, 1):
        path = f"details/{slug}.json"
        rec = {}
        if os.path.exists(path):
            try:
                rec = json.load(open(path, encoding="utf-8"))
            except Exception:
                rec = {}
        for lang in LANGS:
            if lang in rec:
                continue
            try:
                d = fetch_detail(slug, lang)
                if d:
                    rec[lang] = d
            except Exception as e:
                log(f"Detail {slug} {lang}: FAILED ({e})")
        if rec:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(rec, f, ensure_ascii=False, separators=(",", ":"))
            hi = rec.get("hi")
            if hi:
                index[slug]["nh"] = hi.get("name")
                index[slug]["bh"] = (hi.get("brief") or "")[:200]
        if i % 100 == 0:
            log(f"  ...{i}/{len(slugs)} done")
            save_index(index, quick)

    save_index(index, quick)
    log("Finished.")


def save_index(index, quick):
    out = {
        "generated": time.strftime("%Y-%m-%d"),
        "source": "myScheme.gov.in",
        "test_run": quick,
        "count": len(index),
        "schemes": list(index.values()),
    }
    with open("schemes.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log(f"STOPPED WITH ERROR: {e}")
    finally:
        with open("collect_log.txt", "w", encoding="utf-8") as f:
            f.write("\n".join(LOG))
