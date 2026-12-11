"""Verify the public records, screening workbook and validation statistics offline."""
import csv
import inspect
import json
import re
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path

from openpyxl import load_workbook


def script_dir(file=None):
    return Path(file).resolve().parent if file else Path.cwd()


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def check(ok, label):
    if not ok:
        raise ValueError(label)


def index(records, key):
    result = {r[key]: r for r in records}
    check(len(result) == len(records) and "" not in result, f"Duplicate or missing {key}")
    return result


def screening(folder):
    records = rows(folder / "rss_scores_qa_summary.csv")
    book = load_workbook(folder / "rss_scores_qa_summary.xlsx", read_only=True, data_only=True)
    aliases = {"extraction_reviews(10pct)": "extraction_reviews_10pct",
               **{f"{t}_qa_type": f"qa_type_{t}" for t in ("diagnosis", "treatment", "prognosis")}}
    try:
        it = iter(book.active.values)
        fields = [aliases.get(k, k) for k in next(it)]
        check(fields == list(records[0]), "Workbook headers")
        def display(v):
            return "" if v is None else str(v).lower() if isinstance(v, bool) else str(v)
        check([[display(v) for v in r] for r in it] == [list(r.values()) for r in records],
              "Screening workbook and CSV differ")
    finally:
        book.close()
    papers = index(records, "pdf_name")
    bibliography = index(rows(folder / "rss＞=6文献列表.csv"), "pdf_name")
    check(len(index(records, "raw_paper_id")) == 741, "Single-case cohort")
    check(len(bibliography) == 689 and set(bibliography) ==
          {r["pdf_name"] for r in records if int(r["rss"]) >= 6}, "RSS bibliography")
    check(all(papers[k]["raw_paper_id"] == v["raw_paper_id"] for k, v in bibliography.items()),
          "Bibliography identifiers")
    for col, n, total in (("qa_items_number", 458, 1258),
                          ("qa_items_manual_reviewed_number", 456, 1210)):
        counts = [int(r[col]) for r in records]
        check((sum(v > 0 for v in counts), sum(counts)) == (n, total), col)
    return papers


def public_records(folder, papers):
    sources = index(read(folder / "source_records.json"), "case_id")
    licences = index(read(folder / "source_licences.json"), "case_id")
    check(len(sources) == 232 and sources.keys() == licences.keys(), "Public source inventory")
    for name in ("cases", "qa"):
        check({p.stem for p in (folder / name).glob("*.json")} == sources.keys(), name)
    found, categories = set(), Counter()
    started = time.monotonic()
    for i, (cid, source) in enumerate(sources.items(), 1):
        case = read(folder / "cases" / f"{cid}.json")
        qa = read(folder / "qa" / f"{cid}.json")
        name = source["pdf_name"]
        check(re.fullmatch(r"[0-9]{3}", cid) and cid == case["case_id"] == qa["case_id"], cid)
        check(licences[cid]["source_pdf"] == name and name in papers, name)
        allowed = {key.partition("-")[2] for key in papers[name]["qa_items_manual_reviewed"].split(";")}
        check(len(qa["qa_pairs"]) == source["qa_count"], cid)
        for q in qa["qa_pairs"]:
            key = q["qa_id"]
            check(q["case_id"] == cid and key.startswith(cid + "-") and
                  key.partition("-")[2] in allowed and key not in found, key)
            found.add(key)
            categories[q["category"]] += 1
        if i % 50 == 0 or i == len(sources):
            print(f"Public cases {i}/{len(sources)}; ETA {(time.monotonic()-started)*(len(sources)-i)/i:.1f}s")
    check(categories == {"diagnosis": 204, "treatment_decision": 214, "prognosis": 214},
          "Public question categories")


def validation(data, papers):
    scores = rows(data / "validation_scores.csv")
    confirmed = {k for r in papers.values() for k in r["qa_items_manual_reviewed"].split(";") if k}
    reference = index(rows(data / "evaluation_stats.csv"), "model")
    groups = defaultdict(list)
    for r in scores:
        check(r["qa_id"] in confirmed and r["case_id"] == r["qa_id"].partition("-")[0], r["qa_id"])
        groups[r["model"]].append(r)
    check(len({r["case_id"] for r in scores}) == 40 and len({r["qa_id"] for r in scores}) == 104
          and len(groups) == 4 and groups.keys() == reference.keys(), "Validation population")
    for model, records in groups.items():
        check(len(index(records, "qa_id")) == int(reference[model]["n"]) == 104, model)
        for key in (k for k in records[0] if k.endswith("_score")):
            values = [float(r[key]) for r in records]
            check(all(1 <= v <= 5 for v in values), key)
            prefix = key.removesuffix("_score")
            for stat, fn in (("mean", statistics.mean), ("std", statistics.stdev)):
                check(abs(fn(values) - float(reference[model][f"{prefix}_{stat}"])) <= 0.00005001,
                      f"{model}: {key} {stat}")


def main(root=None):
    base = Path(root) if root else script_dir(inspect.getsourcefile(main)).parent
    data = base / "data"
    papers = screening(data / "screening")
    public_records(data / "sample_cases", papers)
    validation(data, papers)
    print("Verified: 741 scored reports; 689 RSS passes; 232 public cases; "
          "632 public questions; 416 validation scores.")


if __name__ == "__main__":
    main()
