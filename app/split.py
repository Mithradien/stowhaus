"""Delning av gemensamma kostnader och "vem är skyldig vem". Räknar i öre så att inget försvinner i avrundning."""
import json


def cents(amount: float) -> int:
    return round(amount * 100)

def participants(row, members: list[str]) -> list[str]:
    """Vilka som delar på posten. Gemensam ekonomi (shared_with): bara ägaren och den andra personen."""
    partner = dict(row).get("shared_with")
    if not partner:
        return members
    return [m for m in members if m in (row["owner_id"], partner)] or members

def weights(row, members: list[str], salaries: dict | None = None) -> dict:
    """Nyckel -> lön för en post som delas efter lön. Tomt om någon lön saknas, då delas det lika."""
    split_by = dict(row).get("salary_split")
    if not split_by:
        return {}
    if split_by != "current":  # fryst när posten sparades, så att en ny lön inte ändrar gamla skulder
        try:
            frozen = {k: cents(v) for k, v in json.loads(split_by).items() if k in members and v > 0}
        except (ValueError, TypeError, AttributeError):
            frozen = {}
        if frozen:
            return frozen
    out = {m: cents((salaries or {}).get(m) or 0) for m in participants(row, members)}
    return out if out and all(v > 0 for v in out.values()) else {}

def proportional(total: int, parts: dict) -> dict[str, int]:
    whole = sum(parts.values())
    out = {k: total * v // whole for k, v in parts.items()}
    by_remainder = sorted(parts, key=lambda k: -(total * parts[k] % whole))
    for k in by_remainder[:total - sum(out.values())]:
        out[k] += 1
    return out

def shares(row, amount: float, members: list[str], salaries: dict | None = None) -> dict[str, int]:
    """Nyckel -> andel i öre. members: de vuxnas nycklar.

    percent och fixed gäller ägarens del, resten delas lika mellan övriga. Utan känd ägare delas lika.
    Gemensamt betalda (pooled) delas inte upp: ingen har en andel.
    """
    if dict(row).get("pooled"):
        return {}
    total, owner = cents(amount), row["owner_id"]
    if row["visibility"] == "private":
        return {owner: total}
    by_salary = weights(row, members, salaries)
    if by_salary:
        return proportional(total, by_salary)
    members = participants(row, members)
    out, others, rest = {}, members, total
    if row["split_mode"] != "equal" and owner in members:
        value = row["split_value"] or 0
        part = round(total * value / 100) if row["split_mode"] == "percent" else min(cents(value), total)
        others = [m for m in members if m != owner]
        if not others:
            return {owner: total}
        out, rest = {owner: part}, total - part
    if others:
        each, left = divmod(rest, len(others))
        out.update({m: each + (i < left) for i, m in enumerate(others)})
    return out

def balances(entries: list, members: list[str], salaries: dict | None = None) -> tuple[dict[str, int], int]:
    """(nyckel -> utlagt minus egen andel i öre, antal betalda poster utan känd betalare)."""
    net, unknown = dict.fromkeys(members, 0), 0
    for e in entries:
        # gemensamt betalda (pooled) ger ingen skuld åt något håll
        if e["visibility"] != "shared" or e["status"] != "paid" or e["financed"] or dict(e).get("pooled"):
            continue
        if e["paid_by"] not in net:
            unknown += 1
            continue
        net[e["paid_by"]] += cents(e["amount"])
        for member, share in shares(e, e["amount"], members, salaries).items():
            net[member] -= share
    return net, unknown

def settle(net: dict[str, int]) -> list[tuple[str, str, float]]:
    """(den som ligger ute, den som är skyldig, kronor). Så få överföringar som en girig matchning ger."""
    plus = sorted(([k, v] for k, v in net.items() if v > 0), key=lambda x: -x[1])
    minus = sorted(([k, -v] for k, v in net.items() if v < 0), key=lambda x: -x[1])
    out = []
    while plus and minus:
        amount = min(plus[0][1], minus[0][1])
        out.append((plus[0][0], minus[0][0], amount / 100))
        for side in (plus, minus):
            side[0][1] -= amount
            if not side[0][1]:
                side.pop(0)
    return out
