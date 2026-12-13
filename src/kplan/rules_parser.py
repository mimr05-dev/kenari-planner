"""Rule-based message reader. Runs on every message: it is the fallback when the AI is down and a second
opinion when the AI is up (disagreements go to a human). English with some Malay."""
import re
import time

from kplan.facts import Fact, ParseResult
from kplan.guard import clean_text, injection_hits

STATION_WORDS = [
    ("S1", r"\bS1\b|pick[- ]and[- ]place|print(er)? and place|\bSMT\b|stencil|solder paste print"),
    ("S2", r"\bS2\b|reflow|\bAOI\b|oven"),
    ("S3", r"\bS3\b|manual insertion|insertion line"),
    ("S4", r"\bS4\b|wave solder|wave"),
    ("S5", r"\bS5\b|\bFCT\b|\bICT\b|tester|test station|test fixture|\btest\b"),
    ("S6", r"\bS6\b|final assembly|packing|pack line|\bpack\b"),
]
SUPPLIERS = [("PACIFIC-ASIA", r"pacific[- ]asia|PACIFIC-ASIA"), ("KLTRADE", r"kl ?trade|KLTRADE")]
WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "half a": 0.5, "satu": 1, "dua": 2, "tiga": 3, "empat": 4, "lima": 5}
MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
VAGUE = r"\babout\b|\baround\b|\bmaybe\b|\bthinks?\b|\bestimate|\broughly\b|lebih kurang|\bkot\b|\bprobably\b|\bmight\b|longer|\?|not sure|will update"


class RulesParser:
    def __init__(self, master):
        self.master = master
        self.calendar = master.get("calendar", {})
        self.products = set(master["products"])
        self.materials = sorted(master["materials"], key=len, reverse=True)
        # "24 Dec" -> day number
        self.date_to_day = {}
        for d, txt in self.calendar.items():
            parts = txt.split()
            if len(parts) >= 3:
                self.date_to_day[f"{int(parts[1])} {parts[2]}".lower()] = int(d)

    # ---------------------------------------------------------------- helpers
    def days_in(self, t):
        """All day numbers mentioned: 'Day 14', 'Day 6-10', 'Thu 24 Dec'."""
        out = []
        for m in re.finditer(r"\bday\s*(\d{1,2})(?:\s*[-–to]+\s*(?:day\s*)?(\d{1,2}))?", t, re.I):
            out.append(int(m.group(1)))
            if m.group(2):
                out.append(int(m.group(2)))
        for m in re.finditer(r"\b(\d{1,2})\s+(" + MONTHS + r")\b", t, re.I):
            d = self.date_to_day.get(f"{int(m.group(1))} {m.group(2)[:3].title()}".lower())
            if d:
                out.append(d)
        return out

    def window(self, t, today):
        """(from, to) day window for supplier delays."""
        m = re.search(r"day\s*(\d{1,2})\s*(?:\([^)]*\))?\s*(?:-|–|to|until|hingga|and)\s*(?:day\s*)?(\d{1,2})", t, re.I)
        if m:
            return int(m.group(1)), int(m.group(2))
        dates = [int(self.date_to_day[k]) for k in self._dates(t)]
        if len(dates) >= 2:
            return min(dates), max(dates)
        m = re.search(r"(?:from|after|starting)\s+day\s*(\d{1,2})", t, re.I)
        if m:
            return int(m.group(1)), 10 ** 3
        days = self.days_in(t)
        if len(days) == 1:
            return days[0], days[0]
        return today, 10 ** 3

    def _dates(self, t):
        out = []
        for m in re.finditer(r"\b(\d{1,2})\s+(" + MONTHS + r")\b", t, re.I):
            k = f"{int(m.group(1))} {m.group(2)[:3].title()}".lower()
            if k in self.date_to_day:
                out.append(k)
        return out

    def station(self, t):
        for s, rx in STATION_WORDS:
            if re.search(rx, t, re.I):
                return s
        return None

    def number(self, rx, t, default=None):
        m = re.search(rx, t, re.I)
        if not m:
            return default
        g = m.group(1).lower()
        if g in WORD_NUM:
            return WORD_NUM[g]
        try:
            return float(g)
        except ValueError:
            return default

    def mats(self, t):
        found, rest = [], t
        for m in self.materials:
            for mm in re.finditer(re.escape(m) + r"(?![A-Z0-9])", rest):
                found.append((mm.start(), m))
            rest = rest.replace(m, " " * len(m))
        return [m for _, m in sorted(found)]

    # ---------------------------------------------------------------- main
    def parse(self, msg, today):
        t0 = time.perf_counter()
        text = clean_text(msg.get("text", ""))
        mid = msg["id"]
        res = ParseResult(msg_id=mid, parser="rules")
        hits = injection_hits(text)
        if hits:
            res.injection = True
            res.needs_human = True
            res.reason = "possible prompt injection: " + ", ".join(hits[:3])
            res.facts = [Fact(kind="suspicious", msg_id=mid, announce_day=today, note=text[:160])]
            res.latency_ms = round(1000 * (time.perf_counter() - t0), 2)
            return res
        low = text.lower()
        facts = []
        vague = bool(re.search(VAGUE, text, re.I))

        orders = re.findall(r"\bO\d{4}\b", text)
        prod = next((p for p in re.findall(r"\b[A-Z]{2}\d{3}\b", text) if p in self.products), None)
        mats = self.mats(text)

        if re.search(r"\bECN\b|engineering change|bom change", text, re.I):
            facts += self._ecn(text, mid, today, prod, mats)
        elif re.search(r"quarantin|failed inspection|\breject|qa hold|quality hold|tahan", text, re.I) and mats:
            q = self.number(r"(\d[\d,]*)\s*(?:pcs|pieces|units|unit|nos)", text.replace(",", ""))
            if q:
                facts.append(Fact(kind="quality_hold", msg_id=mid, announce_day=today, material=mats[0], qty=q, day=today, confidence=0.9))
        elif re.search(r"yield|scrap", text, re.I):
            facts += self._yield(text, mid, today, prod)
        elif any(re.search(rx, text, re.I) for _, rx in SUPPLIERS) and re.search(r"delay|slip|push|late|lewat|hold|congestion|omission|\+\s*\d", text, re.I):
            facts += self._delay(text, mid, today, vague)
        elif orders and re.search(r"cancel|reduce|cut|push|change|increase|move|agreed", low):
            for o in orders[:3]:
                f = Fact(kind="order_change", msg_id=mid, announce_day=today, order_id=o, confidence=0.8)
                if "cancel" in low:
                    f.cancel = True
                m = re.search(r"(?:to|->|→)\s*(\d{2,5})\s*pcs", text)
                if m:
                    f.new_qty = int(m.group(1))
                if re.search(r"push|move|due", low):
                    days = self.days_in(text)
                    if days:
                        f.new_due = days[-1]
                facts.append(f)
        elif orders and re.search(r"urgent|rush|squeeze|priority|line down|asap|must ship", low):
            facts.append(Fact(kind="new_order", msg_id=mid, announce_day=today, order_id=orders[0], rush=True, confidence=0.9))
        elif self.station(text) and re.search(r"down|fault|broke|rosak|offline|stop|weak|half|separuh|lost|failed|trip|repair|breakdown|not working", text, re.I):
            facts += self._breakdown(text, mid, today, vague)
        if not facts:
            facts.append(Fact(kind="info", msg_id=mid, announce_day=today, note=text[:160], confidence=0.5))
        res.facts = facts
        res.needs_human = any(f.confidence < 0.6 for f in facts if f.kind != "info")
        if facts[0].kind == "info" and self.looks_operational(text):
            res.needs_human = True
            res.reason = "rules reader could not read this operational message; a planner should check it"
        res.latency_ms = round(1000 * (time.perf_counter() - t0), 2)
        return res

    def looks_operational(self, t):
        """Mentions a station, supplier, material, product, order or a time span: probably matters to the plan."""
        if self.station(t) or any(re.search(rx, t, re.I) for _, rx in SUPPLIERS) or self.mats(t) or re.search(r"\bO\d{4}\b|\b[A-Z]{2}\d{3}\b", t):
            return True
        return bool(re.search(r"\b(line|machine|mesin|oven|pump|conveyor|delivery|shipment|lorry|vessel|QA|IQC|ECN|BOM|yield|scrap|reject)\b", t, re.I))

    # ---------------------------------------------------------------- kinds
    def _breakdown(self, t, mid, today, vague):
        s = self.station(t)
        f = Fact(kind="breakdown", msg_id=mid, announce_day=today, station=s, start_day=today, vague=vague)
        if re.search(r"yesterday|semalam", t, re.I) and re.search(r"fixed|back|ok now|already", t, re.I):
            hrs = self.number(r"(\d+(?:\.\d+)?)\s*(?:hours|hrs|hour|jam)", t)
            f.start_day = today - 1
            f.loss_minutes = int((hrs or 4) * 60)
            f.est_days = None
            f.confidence = 0.9
            f.note = "past loss, no effect on the plan"
            return [f]
        frac = 1.0
        if re.search(r"half|separuh|50 ?%", t, re.I):
            frac = 0.5
        else:
            pct = self.number(r"(\d{1,3})\s*%\s*(?:capacity|speed|kapasiti)", t)
            if pct is not None:
                frac = max(0.0, min(1.0, 1 - pct / 100))
        days = self.number(r"(\d+(?:\.\d+)?|one|two|three|four|five|half a|satu|dua|tiga|empat|lima)\s*(?:working\s*)?(?:days?|hari)", t)
        if days is None:
            if re.search(r"back tomorrow|until tomorrow|esok|by tomorrow", t, re.I):
                days = 1
            elif re.search(r"rest of (the )?day|today only|this afternoon", t, re.I):
                days = 0.5
            else:
                hrs = self.number(r"(\d+(?:\.\d+)?)\s*(?:hours|hrs|jam)", t)
                days = round(hrs / 8, 2) if hrs else None
        if days is None:
            days, f.vague, f.confidence = 1.0, True, 0.5
            f.note = "no repair estimate in the message; assumed 1 day"
        else:
            f.confidence = 0.75 if vague else 0.9
        nd = self.number(r"next\s+(\d+)\s+days", t)
        if nd:
            days = nd
        f.est_days = float(days)
        f.loss_fraction = frac
        if s is None:
            f.confidence = 0.3
        return [f]

    def _delay(self, t, mid, today, vague):
        sup = next((s for s, rx in SUPPLIERS if re.search(rx, t, re.I)), None)
        dl = self.number(r"(?:by|delayed|pushed|slip\w*|lewat|expect)\s*(?:about|around|roughly|lebih kurang)?\s*\+?\s*(\d+)\s*(?:working\s*)?(?:days?|hari)", t)
        if dl is None:
            dl = self.number(r"\+\s*(\d+)\s*(?:days?|hari)", t)
        if dl is None:
            dl = self.number(r"\((\d+)\s*working days?\)", t)
        if dl is None and re.search(r"a week|seminggu|one week", t, re.I):
            dl = 5
        if dl is None and re.search(r"two weeks|2 weeks", t, re.I):
            dl = 10
        lo, hi = self.window(t, today)
        conf = 0.9 if dl else 0.4
        if dl is None:
            dl = 3
        return [Fact(kind="supplier_delay", msg_id=mid, announce_day=today, supplier=sup, arr_from=lo, arr_to=hi, delay_days=int(round(dl)), vague=vague, confidence=conf)]

    def _ecn(self, t, mid, today, prod, mats):
        m = re.search(r"ECN[- ]?(\d+)", t, re.I)
        ecn_id = f"ECN-{m.group(1)}" if m else None
        days = self.days_in(t)
        eff = days[-1] if days else None
        f = Fact(kind="ecn", msg_id=mid, announce_day=today, ecn_id=ecn_id, product=prod, effective_day=eff, confidence=0.9)
        bom = {l["material"]: l for l in self.master["products"].get(prod, {}).get("bom", [])} if prod else {}
        # quantity change of one material: "3 x IC-PWR per unit (was 2)", "from 4 to 5 x RELAY-12V", "3 x CONN-A per unit instead of 2"
        qm = re.search(r"(\d+(?:\.\d+)?)\s*x\s*([A-Z][A-Z0-9]*-[A-Z0-9]+)", t)
        qm2 = re.search(r"from\s+(\d+)\s+to\s+(\d+)\s*x?\s*([A-Z][A-Z0-9]*-[A-Z0-9]+)", t)
        if qm2:
            mat = qm2.group(3)
            f.remove_material, f.add_material, f.add_qty = mat, mat, float(qm2.group(2))
        elif qm and len(set(mats)) == 1:
            mat = qm.group(2)
            f.remove_material, f.add_material, f.add_qty = mat, mat, float(qm.group(1))
        elif len(mats) >= 2:
            # "replace A with B", "change A to B", "switch from A to B"
            rep = re.search(r"replace\s+([A-Z][A-Z0-9]*-[A-Z0-9]+)\s+with\s+([A-Z][A-Z0-9]*-[A-Z0-9]+)", t, re.I)
            if rep:
                f.remove_material, f.add_material = rep.group(1).upper(), rep.group(2).upper()
            else:
                old = [x for x in mats if x in bom]
                new = [x for x in mats if x not in bom]
                f.remove_material = old[0] if old else mats[0]
                f.add_material = new[0] if new else mats[1]
            f.add_qty = float(qm.group(1)) if qm else float(bom.get(f.remove_material, {}).get("qty", 1))
        elif len(mats) == 1 and prod:
            # "switch to ENCL-M enclosure": replaces the same-family material in the BOM
            new = mats[0]
            fam = new.split("-")[0]
            old = [x for x in bom if x.split("-")[0] == fam and x != new]
            if old:
                f.remove_material, f.add_material, f.add_qty = old[0], new, float(bom[old[0]]["qty"])
            else:
                f.remove_material, f.add_material, f.add_qty = new, new, float(qm.group(1)) if qm else 1.0
                f.confidence = 0.5
        if f.remove_material in bom:
            f.add_station = bom[f.remove_material]["station"]
        if not (prod and f.remove_material and f.add_material and eff):
            f.confidence = 0.4
            f.note = "ECN details incomplete; check the engineering notice"
        return [f]

    def _yield(self, t, mid, today, prod):
        s = self.station(t)
        if re.search(r"reflow|AOI", t, re.I) and not re.search(r"\bS[1-6]\b", t):
            s = "S2"
        sc = None
        m = re.search(r"yield.{0,50}?(\d{1,3}(?:\.\d+)?)\s*%", t, re.I)
        if m:
            sc = max(0.0, 1 - float(m.group(1)) / 100)
        m = re.search(r"scrap.{0,50}?(\d{1,2}(?:\.\d+)?)\s*%", t, re.I)
        if m:
            sc = float(m.group(1)) / 100
        days = []
        m = re.search(r"day\s*(\d{1,2})\s*(?:-|–|to|hingga)\s*(?:day\s*)?(\d{1,2})", t, re.I)
        if m:
            days = list(range(int(m.group(1)), int(m.group(2)) + 1))
        else:
            n = self.number(r"(\d+|one|two|three|four|five)\s*(?:working\s*)?(?:days?|hari)", t)
            if n:
                days = list(range(today, today + int(n)))
        if not days:
            days = [today, today + 1]
        conf = 0.9 if (s and sc is not None) else 0.4
        if re.search(r"all boards|all products|semua", t, re.I):
            prod = None
        return [Fact(kind="yield_drop", msg_id=mid, announce_day=today, station=s, product=prod, scrap=sc if sc is not None else 0.05, days=days, confidence=conf)]
