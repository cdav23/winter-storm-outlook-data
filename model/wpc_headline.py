"""The WPC SAYS page: one headline from WPC's heavy snow discussion."""
import re

DAY = r"Days?\s+\d(?:\s*(?:[-,&/]|and)\s*\d)*"
WX = r"snow|storm|blizzard|\bic(?:e|ing|y)\b|winter|freez|sleet|wind|squall|impact|confidence|atmospheric|cold|hazard|precip"
LINE_PX, LINES = 187, 3            # what the app's page holds in its 4x5 font
WIDE = {'.': 2, ':': 2, ' ': 3, ',': 3, '(': 3, ')': 3, 'I': 4, 'T': 4, '1': 4, '/': 4, '-': 4, '%': 4, 'M': 6, 'W': 6}   # letters are 5 px with the gap, except these


def wrapped(s):
    """Lines the app's page needs for `s` (same word wrap as the app)."""
    px = lambda x: sum(WIDE.get(ch, 5) for ch in x) - 1
    n, cur = 1, ""
    for w in s.split(" "):
        if cur and px(cur + " " + w) > LINE_PX:
            n, cur = n + 1, w
        else:
            cur = (cur + " " + w).strip()
    return n


def fits(s):
    return wrapped(s) <= LINES


def shorten(s):
    """A headline that fits the page: light abbreviation, then whole clauses, then words."""
    s = re.sub(r"^(?:A|AN|THE) ", "", s)
    if not fits(s):
        s = s.replace(" AND ", " & ")
    cut = s
    while not fits(cut):
        m = list(re.finditer(r",? & |, | (?=(?:IN|OVER|LEADING|ACROSS|ALONG|FROM|INTO|THROUGH|WITH|FOR|BEGINNING|IS UNDERWAY) )", cut))
        if not m or m[-1].start() < 45:
            break
        cut = cut[:m[-1].start()]
    while not fits(cut):
        cut = cut.rsplit(" ", 1)[0]
        if fits(cut + "..."):
            cut += "..."
    return cut if cut == s else re.sub(r",? (?:& (?:WILL )?CONTINU\w+|&|IN|THE|IN THE|LEADING UP)$", "", cut)


def headline(t):
    """Lines set off with dots are area titles (a "Days 1-3" line follows) or
    headlines. The first headline wins; with none, the areas and their days."""
    areas, heads = [], []
    for m in re.finditer(r"^[ \t]*\.{3}[ \t]*(\S(?:(?!\n[ \t]*\n).)*?)[ \t]*\.{2,}[ \t]*$", t, re.M | re.S):
        s = " ".join(m.group(1).split()).strip(" .").upper()
        s = re.sub(r"(\w)- (?=\w)", r"\1-", s)
        if "KEY MESSAGE" in s or not re.search("[A-Z]", s):
            continue
        d = re.match(r"\s*(" + DAY + ")", t[m.end():])
        if d:
            n = sorted(set(re.findall(r"\d", d.group(1))))
            sep = "-" if "-" in d.group(1) else " & "
            areas.append(s + (" DAY " if len(n) == 1 else " DAYS ") + sep.join(n))
        elif re.search(WX, s, re.I) and not re.search(DAY + "$", s, re.I):
            heads.append(s)
        else:
            areas.append(s)
    if heads:
        return shorten(heads[0])
    out = ""
    for a in areas:                # whole areas only, as many as fit
        if out and not fits(out + ". " + a):
            break
        out = out + ". " + a if out else a
    return shorten(out)
