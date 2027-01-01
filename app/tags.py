"""Husbudget: lösa taggar, Fasta kostnader och tagg-drilldown.

Taggarna är platta ord. Fasta kostnader är alla löpande poster i månaden oavsett tagg, och varje post
hamnar i exakt en hink, så att hinkarna alltid summerar till totalen.
"""
import re

from . import budget

BUCKETS = ("lan", "abonnemang", "grundfasta")  # högst vikt först
ALIASES = {"lån": "lan"}
RUNNING_KINDS = ("fixed", "subscription", "loan_credit")

def parse(value: str) -> list[str]:
    """Taggarna i gemener utan dubbletter. "/" skiljer också, så att det inte blir nivåer som bil/däck."""
    return list(dict.fromkeys(x.strip().casefold() for x in re.split(r"[,;/\n]", value or "") if x.strip()))

def clean(value: str) -> str:
    return ",".join(parse(value))

def explicit_bucket(found: list[str]) -> str | None:
    names = {ALIASES.get(x, x) for x in found}
    return next((b for b in BUCKETS if b in names), None)

def posts(data, month: str, view: str, people: list, me: str) -> list[dict]:
    """Månadens poster, en gång var. running: ingår i Fasta kostnader. bucket: hinken, bara för de löpande.

    En egen hinktagg går före det posttypen säger, och kostnadens eller lånets före räkningens egen.
    """
    costs, credits = ({x["id"]: x for x in rows} for rows in data[:2])
    covered: dict = {}
    for loan, bill in budget.covering(data, month).items():
        covered.setdefault(bill, []).append(credits[loan])
    mine, waiting = budget.counted(data, month, view, people, me)
    found = {}
    for item in [*waiting, *(e for e in mine if not e["financed"])]:
        entry = "status" in item
        cost = costs.get(item.get("recurring_id") or item.get("matched_cost"))
        credit = credits.get(item.get("credit_id"))
        parents = [x for x in (cost, credit) if x] + (covered.get(item["id"], []) if entry else [])
        if entry:
            parents = [x for x in parents if budget.scope(x) == budget.scope(item)]
            kind, key = "entry", item["id"]
        else:
            kind, key = ("credit", item["credit_id"]) if item.get("credit_id") else ("recurring", item["recurring_id"])
        inherited = list(dict.fromkeys(t for x in parents for t in parse(x["tags"])))
        own = parse(item.get("tags", "")) if entry else []
        running = not entry or item["kind"] == "recurring_instance" or bool(
            item.get("matched_cost") or item["id"] in covered
            or item["kind"] == "bill" and item["billing_kind"] in RUNNING_KINDS)
        if item.get("credit_id") or entry and (item["id"] in covered or item["billing_kind"] == "loan_credit"):
            default = "lan"
        elif (cost["kind"] if cost else item.get("billing_kind")) == "subscription":
            default = "abonnemang"
        else:
            default = "grundfasta"
        found[(kind, key)] = {
            "key": f"{kind}:{key}", "type": kind, "id": key, "title": item["title"],
            "amount": round(item["amount"], 2), "tags": list(dict.fromkeys([*inherited, *own])),
            "running": running,
            "bucket": (explicit_bucket(inherited) or explicit_bucket(own) or default) if running else None}
    return sorted(found.values(), key=lambda x: (x["title"].casefold(), x["key"]))

def total(rows: list[dict]) -> float:
    return sum(round(x["amount"] * 100) for x in rows) / 100  # i ören, så att delarna går jämnt ut

def counts(rows: list[dict], skip: set) -> list[dict]:
    """Övriga taggar bland posterna. En post med flera taggar syns under var och en."""
    found: dict = {}
    for row in rows:
        for tag in row["tags"]:
            if tag not in skip:
                found.setdefault(tag, []).append(row)
    return [{"tag": k, "count": len(v), "amount": total(v)}
            for k, v in sorted(found.items(), key=lambda x: (-total(x[1]), x[0]))]

def fixed(rows: list[dict]) -> dict:
    running = [x for x in rows if x["running"]]
    return {"total": total(running), "posts": running,
            "buckets": {b: total([x for x in running if x["bucket"] == b]) for b in BUCKETS}}

def drilldown(rows: list[dict], wanted: list[str]) -> dict:
    """Posterna som har alla valda taggar, och vilka andra taggar de har."""
    chosen = set(parse(",".join(wanted)))
    matching = [x for x in rows if chosen <= set(x["tags"])]
    return {"tags": sorted(chosen), "total": total(matching), "posts": matching, "related": counts(matching, chosen)}
