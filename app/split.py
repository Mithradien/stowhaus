"""Delning av gemensamma kostnader och "vem är skyldig vem". Räknar i öre så att inget försvinner i avrundning."""

def cents(amount: float) -> int:
    return round(amount * 100)

def shares(row, amount: float, members: list[str]) -> dict[str, int]:
    """Nyckel -> andel i öre. members: de vuxnas nycklar.

    percent och fixed gäller ägarens del, resten delas lika mellan övriga. Utan känd ägare delas lika.
    """
    total, owner = cents(amount), row["owner_id"]
    if row["visibility"] == "private":
        return {owner: total}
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

def balances(entries: list, members: list[str]) -> tuple[dict[str, int], int]:
    """(nyckel -> utlagt minus egen andel i öre, antal betalda poster utan känd betalare)."""
    net, unknown = dict.fromkeys(members, 0), 0
    for e in entries:
        if e["visibility"] != "shared" or e["status"] != "paid" or e["financed"]:
            continue
        if e["paid_by"] not in net:
            unknown += 1
            continue
        net[e["paid_by"]] += cents(e["amount"])
        for member, share in shares(e, e["amount"], members).items():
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
