"""Which campus each entity is on, and which entities one server covers (sheet mode).

The CCTV sheet says where an entity is: its Campus cell in the Email Config tab holds a code from the Campuses tab
(Code | Name). config.toml says which codes this server covers ([campus] serves). Several servers read the same sheet,
so an entity must belong to exactly one code: two servers must never check or email about the same entity, and an
entity that no server checks is always reported. Nothing here reads a file, the sheet or the network."""
from .config import CAMPUS_CODE

CAMPUSES_TAB = "Campuses"


def parse_campuses(rows):
    """({code: name}, problems) from the Campuses tab's rows. Codes are upper-cased; no Name means the code itself."""
    names, problems, c_code, c_name = {}, [], None, None

    def problem(row, issue, text=""):
        problems.append({"tab": CAMPUSES_TAB, "row": row, "issue": issue, "text": str(text)[:120]})

    for i, r in enumerate(rows or [], start=1):
        cells = [str(c).strip() if c is not None else "" for c in r]
        if not any(cells):
            continue
        if c_code is None:
            heads = [c.lower() for c in cells]
            if "code" not in heads:
                break
            c_code, c_name = heads.index("code"), heads.index("name") if "name" in heads else None
            continue
        cell = lambda c: cells[c] if c is not None and c < len(cells) else ""
        code, name = cell(c_code).upper(), cell(c_name)
        if not code:
            problem(i, "this campus has no Code, so no entity can use it", name)
        elif not CAMPUS_CODE.fullmatch(code):
            problem(i, "not a campus code (2 to 12 letters, digits or -), so no server can check its entities", code)
        elif code in names:
            problem(i, f"{code} is listed twice; only the first row is used", name)
        else:
            names[code] = name or code
    if c_code is None:
        problem(None, 'no header row with a "Code" column')
    return names, problems


def assign(email_cfg, names):
    """({entity: code}, problems): the entities with a listed code, and one problem for each entity marked
    Monitor = Yes that has none, because no server checks it."""
    assigned, problems = {}, []
    for entity, code in email_cfg["campus"].items():
        if code in names:
            assigned[entity] = code
        elif entity in email_cfg["monitor"]:
            why = "a Campus that is not in the Campuses tab" if code else "no Campus"
            problems.append({"tab": email_cfg["tab"], "row": email_cfg["entityRows"][entity],
                             "issue": f"{entity} has {why}, so no server checks it", "text": code[:120]})
    return assigned, problems


def limit(email_cfg, assigned, serves):
    """A copy of email_cfg with only the entities on a campus in serves. Problems about no entity are kept.
    monitorInUse: some entity in the whole tab, on any campus, is marked Monitor = Yes."""
    mine = {e for e, code in assigned.items() if code in serves}
    out = dict(email_cfg)
    for key in ("sites", "modes", "recordingHours", "campus", "entityRows"):
        out[key] = {e: v for e, v in email_cfg[key].items() if e in mine}
    out["monitor"] = [e for e in email_cfg["monitor"] if e in mine]
    out["monitorInUse"] = bool(email_cfg["monitor"])
    out["problems"] = [p for p in email_cfg["problems"] if "entity" not in p or p["entity"] in mine]
    return out
