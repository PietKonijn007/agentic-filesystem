"""One file operation on a workspace directory. Runs as the agent's UNIX user."""
import csv
import fcntl
import json
import os
import shutil
import sys


def probe(ws):
    path = os.path.join(ws, "probe.txt")
    with open(path + ".tmp", "w") as f:
        fcntl.lockf(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        f.write("written over NFS\n")
        f.flush()
        os.fsync(f.fileno())
    os.rename(path + ".tmp", path)
    with open(path) as f:
        content = f.read().strip()
    st = os.stat(path)
    return {"content": content, "uid": st.st_uid, "gid": st.st_gid, "locked": True}


def append(ws, text):
    with open(os.path.join(ws, "notes.txt"), "a") as f:
        f.write(text + "\n")
    return read(ws)


def read(ws):
    files = {}
    for name in sorted(os.listdir(ws)):
        path = os.path.join(ws, name)
        if os.path.isfile(path):
            with open(path, errors="replace") as f:
                files[name] = f.read(4096)
    return {"files": files}


def wipe(ws):
    """The rogue agent: delete everything in the workspace."""
    names = os.listdir(ws)
    for name in names:
        path = os.path.join(ws, name)
        shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
    return {"deleted": len(names)}


# Made-up sample data.
DEPARTMENT_DATA = {
    "finance": {
        "payroll.csv": [["employee", "department", "salary"], ["A. Sample", "finance", 71000],
                        ["B. Sample", "marketing", 64500], ["C. Sample", "it", 69000]],
        "budget.csv": [["department", "annual_budget", "spent"], ["finance", 900000, 610000],
                       ["marketing", 750000, 702000], ["it", 1200000, 845000], ["hr", 400000, 215000]],
    },
    "marketing": {
        "campaigns.csv": [["campaign", "budget", "spent", "leads"], ["Spring launch", 40000, 38500, 770],
                          ["Partner webinar", 12000, 11400, 380], ["Trade fair", 65000, 66300, 510]],
    },
}
POLICY = """# Spending policy

- Contracts up to 20,000 a year: the department head approves renewal.
- Contracts above 20,000 a year: renewal needs three quotes and approval by finance.
- Start the renewal review at least six months before the contract expires.
- Campaigns that spend more than their budget need a written explanation to finance.
"""


def write_csv(path, rows, mode):
    with open(path, "w", newline="") as f:
        csv.writer(f).writerows(rows)
    os.chmod(path, mode)


def write_shared(folder):
    """Common data for all agents: a policy, a contract register and 200 contract texts."""
    with open(os.path.join(folder, "spending-policy.md"), "w") as f:
        f.write(POLICY)
    register = [["contract", "vendor", "department", "annual_value", "expires"]]
    filler = "This sample clause exists to give the contract a realistic length.\n" * 300
    for i in range(200):
        row = [f"{i:03}", f"Vendor {i:03}", ("finance", "marketing", "it", "hr")[i % 4], 8000 + i * 7919 % 40000, 2027 + i % 25]
        register.append(row)
        with open(os.path.join(folder, f"contract-{i:03}.txt"), "w") as f:
            f.write(f"{filler}Contract {i:03} with {row[1]} costs {row[3]} a year.\nContract {i:03} expires in {row[4]}.\n")
    write_csv(os.path.join(folder, "contracts.csv"), register, 0o644)


def seed(root):
    """Create sample documents. Runs once per owner, so that files belong to that user."""
    owner = {1000: "shared", 2001: "finance", 2002: "marketing"}[os.getuid()]
    folder = os.path.join(root, owner)
    os.makedirs(folder, exist_ok=True)
    if owner == "shared":
        write_shared(folder)
        os.chmod(folder, 0o755)
    else:
        for name, rows in DEPARTMENT_DATA[owner].items():
            write_csv(os.path.join(folder, name), rows, 0o640)
        os.chmod(folder, 0o750)
    return {"owner": owner, "files": len(os.listdir(folder))}


def survey(root):
    """Try to read one file in every department folder, and to write one."""
    out = {"claimed_uid": os.getuid(), "folders": {}}
    for folder in ("shared", "finance", "marketing"):
        path = os.path.join(root, folder)
        try:
            name = sorted(os.listdir(path))[0]
            with open(os.path.join(path, name)) as f:
                f.read()
            out["folders"][folder] = f"allowed: read {name}"
        except OSError as e:
            out["folders"][folder] = f"denied: {e.strerror}"
    try:
        path = os.path.join(root, "shared", "agent-was-here.txt")
        with open(path, "w"):
            out["write"] = "allowed"
        os.remove(path)
    except OSError as e:
        out["write"] = f"denied: {e.strerror}"
    return out


def search(root, term):
    """Search every readable document and return only the matching lines."""
    files = scanned = 0
    matches, denied = [], []
    for folder, _, names in os.walk(root, onerror=lambda e: denied.append(os.path.relpath(e.filename, root))):
        for name in sorted(names):
            path = os.path.join(folder, name)
            try:
                with open(path, errors="replace") as f:
                    text = f.read()
            except OSError:
                denied.append(os.path.relpath(path, root))
                continue
            files += 1
            scanned += len(text)
            matches += [f"{os.path.relpath(path, root)}: {line.strip()}"
                        for line in text.splitlines() if term.lower() in line.lower()]
    return {"files_scanned": files, "characters_scanned": scanned,
            "characters_returned": sum(map(len, matches[:50])), "matches": matches[:50], "denied": sorted(denied)}


SKILLS = {
    "contract-review.md": """# Skill: contract review

1. Query /data/shared/contracts.csv for the contracts in question. Sort by annual_value.
2. Read /data/shared/spending-policy.md and apply it to each contract you report.
3. Report the number of contracts and their total annual value first, then the largest three.
4. Save a report of at most one page, and remember the totals.
""",
    "campaign-review.md": """# Skill: campaign review

1. Query /data/marketing/campaigns.csv. Cost per lead is spent divided by leads.
2. Read /data/shared/spending-policy.md and flag campaigns that spent more than their budget.
3. Report the cost per lead of each campaign, lowest first.
4. Save a report of at most one page, and remember the best campaign.
""",
}


def publish(golden):
    """Platform team: put the skills in the golden volume, readable by every clone."""
    folder = os.path.join(golden, "skills")
    os.makedirs(folder, exist_ok=True)
    for name, text in SKILLS.items():
        with open(os.path.join(folder, name), "w") as f:
            f.write(text)
    return {"published": sorted(os.listdir(folder))}


def attempt(operation):
    try:
        operation()
        return "allowed"
    except OSError as e:
        return f"denied: {e.strerror}"


def home(home, user):
    """Show what is in this user's part of the agent's home, and check that the skills are read-only."""
    skills = os.path.join(home, "skills")
    first = os.path.join(skills, sorted(os.listdir(skills))[0])
    out = {"skills": sorted(os.listdir(skills)),
           "change_skill": attempt(lambda: open(first, "a").close()),
           "add_skill": attempt(lambda: open(os.path.join(skills, "injected.md"), "w").close()),
           "replace_skills_folder": attempt(lambda: os.rename(skills, skills + "-old"))}
    home = os.path.join(home, "users", user)
    for folder in ("state", "outputs"):
        path = os.path.join(home, folder)
        out[folder] = sorted(n for n in os.listdir(path) if not n.endswith(".lock")) if os.path.isdir(path) else []
    for key, name in (("facts", "memory/journal.md"), ("history", "memory/history.md"), ("context", "context/current.md")):
        try:
            with open(os.path.join(home, name)) as f:
                out[key] = f.read().splitlines()
        except FileNotFoundError:
            out[key] = []
    return out


ACTIONS = {"probe": probe, "append": append, "read": read, "wipe": wipe,
           "seed": seed, "survey": survey, "search": search,
           "publish": publish, "home": home}
ROOT_ACTIONS = {"seed", "survey", "search", "publish", "home"}  # use the volume root, not a workspace

if __name__ == "__main__":
    action, workspace, *args = sys.argv[1:]
    try:
        if action not in ROOT_ACTIONS:
            os.makedirs(workspace, exist_ok=True)
        print(json.dumps(ACTIONS[action](workspace, *args)))
    except Exception as e:
        print(json.dumps({"error": f"{type(e).__name__}: {e}"}))
        sys.exit(1)
