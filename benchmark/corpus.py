"""Made-up supplier contracts with known answers: 60 portfolios of 30 contracts each."""
import random
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PORTFOLIOS, PER_PORTFOLIO = 60, 30
FIRST = ("Alder Amber Aspen Birch Bramble Cedar Cinder Clover Cobalt Copper Coral Crest Dune Ember Fern Flint Garnet "
         "Granite Harbor Hazel Heron Indigo Juniper Kestrel Larch Linden Maple Marlow Meadow Onyx Orchard Osprey "
         "Pebble Quarry Raven Rowan Russet Saffron Slate Sorrel Sparrow Tamarack Thistle Willow Wren").split()
SECOND = ("Logistics Packaging Analytics Facilities Catering Security Translation Printing Couriers Staffing Software "
          "Networks Telecom Energy Fleet Cleaning Training Legal Design Media Insurance Archiving Hosting Labs Tooling "
          "Robotics Payments Travel Events Research Lighting Fixtures Waste Water Metals Plastics Textiles Glass Paper "
          "Chemicals").split()
CLAUSES = [
    "The supplier shall perform the services with reasonable skill and care and in line with the service description in Annex {a}.",
    "The customer shall give the supplier access to the premises, systems and information it reasonably needs under clause {b}.",
    "Each party shall keep the other party's confidential information secret for {b} years after the agreement ends.",
    "The supplier shall keep records of the services for {b} years and make them available for audit on request.",
    "Neither party is responsible for delay caused by events beyond its reasonable control, as described in Annex {a}.",
    "The supplier shall not use subcontractors for the work in Annex {a} without written consent from the customer.",
    "Personal data is processed only on documented instructions from the customer and under the terms of Annex {a}.",
    "The parties shall try to settle any dispute by escalation to senior management within {b} working days.",
    "Service credits are calculated each month from the measurements in Annex {a} and shown on the next invoice.",
    "Changes to the services follow the change procedure in Annex {a} and take effect only when both parties sign.",
    "The supplier shall hold professional insurance suited to the risks in Annex {a} and show proof on request.",
    "Title in goods passes on delivery to the location named in Annex {a}, subject to inspection within {b} working days.",
]


def contracts(portfolio):
    """The contracts of one portfolio. The same number always gives the same contracts."""
    rng = random.Random(7000 + portfolio)
    out = []
    due = set(rng.sample(range(PER_PORTFOLIO), 4))  # these renew in the first quarter of 2027
    for i in range(PER_PORTFOLIO):
        n = portfolio * PER_PORTFOLIO + i
        # n is below 45 * 40, so every pair of names is unique
        vendor = f"{FIRST[n % 45]} {SECOND[(n // 45 + n % 45) % 40]}"
        automatic = i in due or rng.random() < 0.6
        month = rng.randint(1, 3) if i in due or not automatic else rng.randint(4, 12)
        out.append({"id": f"C-{n:04}", "vendor": vendor, "due": i in due, "automatic": automatic,
                    "date": f"2027-{month:02}-{rng.randint(1, 28):02}", "fee": rng.randrange(8000, 95000, 500),
                    "notice": rng.choice([30, 60, 90, 120, 180]), "cap": rng.choice([100, 125, 150, 200, 250]),
                    "increase": rng.choice([2, 3, 4, 5, 7])})
    return out


def text(c):
    rng = random.Random(c["id"])

    def standard(count):
        return " ".join(rng.choice(CLAUSES).format(a=rng.randint(1, 9), b=rng.randint(2, 20)) for _ in range(count))
    renewal = (f"This agreement renews automatically on {c['date']} for a further 12 months unless cancelled in time."
               if c["automatic"] else f"This agreement ends on {c['date']} and does not renew.")
    body = [("Services", standard(12)), ("Fees", f"The annual fee is EUR {c['fee']:,}. {standard(6)}"),
            ("Price changes", f"The supplier may raise the annual fee by at most {c['increase']} percent a year."),
            ("Performance", standard(14)), ("Term and renewal", renewal),
            ("Cancellation", f"Either party may cancel by giving {c['notice']} days' written notice before the renewal or end date."),
            ("Data and confidentiality", standard(14)),
            ("Liability", f"Total liability in a contract year is limited to {c['cap']} percent of the annual fee. {standard(4)}"),
            ("Subcontracting and changes", standard(14)), ("General", standard(16))]
    lines = [f"SUPPLY AGREEMENT {c['id']}", f"Supplier: {c['vendor']}", ""]
    for i, (title, paragraph) in enumerate(body, 1):
        lines += [f"{i}. {title}"] + [s if s.endswith(".") else s + "." for s in paragraph.split(". ")] + [""]
    return "\n".join(lines)


def name(c):
    return f"{c['id']}-{c['vendor'].lower().replace(' ', '-')}.txt"


def seed(root):
    jobs = []
    for p in range(PORTFOLIOS):
        folder = Path(root, f"p{p:02}")
        folder.mkdir(exist_ok=True)
        jobs += [(folder / name(c), c) for c in contracts(p)]
    with ThreadPoolExecutor(32) as pool:
        sizes = list(pool.map(lambda job: job[0].write_text(text(job[1])), jobs))
    return {"files": len(sizes), "bytes": sum(sizes)}


def question(kind, portfolio, pick=0):
    """A question a contract manager would ask, with the answer it should give."""
    own = contracts(portfolio)
    if kind == "lookup":
        c = own[pick % PER_PORTFOLIO]
        return {"text": f"What is the notice period and the liability cap in our contract with {c['vendor']}? "
                        "End with one line in exactly this form: ANSWER: <notice days> | <liability cap percent>",
                "expect": {"notice": c["notice"], "cap": c["cap"]}}
    if kind == "analysis":
        up = [c for c in own if c["increase"] >= 5]
        return {"text": "In how many of my contracts may the supplier raise the annual fee by 5 percent a year or more, and what "
                        "is the total annual fee of those contracts? "
                        "End with one line in exactly this form: ANSWER: <number of contracts> | <total>",
                "expect": {"count": len(up), "total": sum(c["fee"] for c in up)}}
    due = [c for c in own if c["due"]]
    return {"text": "Which contracts in my portfolio renew automatically in the first quarter of 2027? Give the supplier, "
                    "renewal date and annual fee of each, and the total annual fee. "
                    "End with one line in exactly this form: ANSWER: <supplier>; <supplier>; ... | <total>",
            "expect": {"vendors": sorted(c["vendor"] for c in due), "total": sum(c["fee"] for c in due)}}


def correct(kind, answer, expect):
    """Compare the last line of an answer with the known result."""
    lines = [line for line in answer.splitlines() if "ANSWER:" in line]
    if not lines:
        return False
    left, _, right = lines[-1].split("ANSWER:")[-1].replace("*", "").replace("`", "").partition("|")

    def digits(value):
        return re.sub(r"\D", "", re.sub(r"[.,]00?(?=\D*$)", "", value))
    if kind == "lookup":
        return [digits(left), digits(right)] == [str(expect["notice"]), str(expect["cap"])]
    if kind == "analysis":
        return [digits(left), digits(right)] == [str(expect["count"]), str(expect["total"])]
    vendors = sorted(v.strip() for v in left.split(";") if v.strip())
    return vendors == expect["vendors"] and digits(right) == str(expect["total"])
