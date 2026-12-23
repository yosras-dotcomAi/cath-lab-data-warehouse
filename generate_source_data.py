"""Builds a synthetic operational ("source") database for a cardiac cath lab.

EVERYTHING HERE IS SYNTHETIC: no real patient, staff or hospital data. Names are placeholders such as
"Operator 01". Unit costs are invented in SAR. The point is the warehouse built on top of it.

The generator also INJECTS known data problems (duplicates, impossible times, orphan keys, ...) and records
exactly how many of each it injected in data/injected_issues.json. The tests then check that the warehouse's
data-quality rules find exactly those numbers.

Usage:  python generate_source_data.py        (writes data/source.db and data/injected_issues.json)
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

SEED = 2026
YEAR_START, YEAR_END = date(2025, 1, 1), date(2025, 12, 31)
FMT = "%Y-%m-%d %H:%M:%S"

LABS = [(1, "Cath Lab 1", "Standard"), (2, "Cath Lab 2", "Standard"), (3, "Cath Lab 3", "Hybrid")]
PROC_TYPES = [("DIAG", "Diagnostic coronary angiography", "Diagnostic"),
              ("PCI_ELEC", "Elective PCI", "Intervention"),
              ("PCI_STEMI", "Primary PCI (STEMI)", "Intervention"),
              ("OTHER", "Other cardiac procedure", "Other")]
# planned and typical durations in minutes (mean of a log-normal draw)
MEAN_DURATION = {"DIAG": 22, "PCI_ELEC": 58, "PCI_STEMI": 46, "OTHER": 40}
MEAN_CONTRAST = {"DIAG": 70, "PCI_ELEC": 150, "PCI_STEMI": 165, "OTHER": 50}
SUPPLY_ITEMS = [("SHEATH", "Introducer sheath", "Access", 45.0), ("GUIDEWIRE", "Guidewire", "Wires", 180.0),
                ("DIAG_CATH", "Diagnostic catheter", "Catheters", 220.0), ("GUIDE_CATH", "Guiding catheter", "Catheters", 350.0),
                ("BALLOON", "Angioplasty balloon", "Balloons", 900.0), ("DES_STENT", "Drug-eluting stent", "Stents", 3800.0),
                ("INFL_DEVICE", "Inflation device", "Accessories", 250.0), ("CONTRAST", "Contrast medium (per 100 ml)", "Contrast", 60.0),
                ("TR_BAND", "Radial compression band", "Closure", 120.0), ("CLOSURE_DEV", "Femoral closure device", "Closure", 700.0)]
# operators: id, role at the start of the year; OP06 and OP07 become attendings on 1 July; OP05 leaves on 1 October
OPERATORS = [("OP01", "Attending"), ("OP02", "Attending"), ("OP03", "Attending"), ("OP04", "Attending"),
             ("OP05", "Attending"), ("OP06", "Fellow"), ("OP07", "Fellow"), ("OP08", "Fellow")]

# how many problems of each kind to inject (kept disjoint from each other)
INJECT = dict(patient_duplicate_rows=40, birth_date_missing=18, birth_date_future=12, sex_noncanonical=300, sex_unknown=20,
              proc_end_before_start=25, proc_missing_start=20, proc_orphan_patient=15, proc_orphan_operator=10,
              contrast_out_of_range=12, d2b_negative=10, proc_duplicate_rows=25, infection_orphan=8)


def ts(dt: datetime | None) -> str | None:
    return None if dt is None else dt.strftime(FMT)


def build(seed: int = SEED) -> dict:
    rng = np.random.default_rng(seed)
    days = [YEAR_START + timedelta(d) for d in range((YEAR_END - YEAR_START).days + 1)]

    # ------------------------------------------------------------ patients
    n_patients = 3900
    pat = pd.DataFrame({
        "patient_id": [f"PT{i:06d}" for i in range(1, n_patients + 1)],
        "sex": rng.choice(["M", "F"], n_patients, p=[0.68, 0.32]),
        "birth_date": [(date(1940, 1, 1) + timedelta(int(d))).isoformat() for d in rng.integers(0, 52 * 365, n_patients)],
        "src_updated_ts": "2025-01-01 00:00:00"})

    # ------------------------------------------------------------ the day-by-day activity (global event simulation)
    events = []  # (ready_time, order, kind, payload)
    order = 0
    for day in days:
        working = day.weekday() in (6, 0, 1, 2, 3)  # Sunday to Thursday
        if working:
            for lab_id, mean_cases in ((1, 7.0), (2, 7.0), (3, 4.0)):
                n = int(np.clip(rng.poisson(mean_cases), 3 if lab_id < 3 else 1, 10))
                sched = datetime.combine(day, datetime.min.time()) + timedelta(hours=7, minutes=30)
                for k in range(n):
                    code = rng.choice(["DIAG", "PCI_ELEC", "OTHER"], p=[0.50, 0.36, 0.14])
                    prep_plan = int(rng.integers(10, 26))
                    cancelled = bool(rng.random() < 0.03)
                    events.append((sched - timedelta(minutes=prep_plan), order, "sched",
                                   dict(lab=lab_id, code=code, sched=sched, prep_plan=prep_plan, first=(k == 0), cancelled=cancelled)))
                    order += 1
                    sched += timedelta(minutes=int(MEAN_DURATION[code] + 32 + rng.integers(-4, 8)))
        for _ in range(int(rng.poisson(1.25))):
            w = np.array([2] * 6 + [3] * 6 + [4] * 6 + [3] * 6, dtype=float)
            hour = rng.choice(24, p=w / w.sum())
            arrival = datetime.combine(day, datetime.min.time()) + timedelta(hours=int(hour), minutes=int(rng.integers(0, 60)))
            door_to_lab = int(np.clip(rng.lognormal(np.log(34), 0.28), 18, 80))
            events.append((arrival + timedelta(minutes=door_to_lab), order, "stemi", dict(arrival=arrival)))
            order += 1
    events.sort(key=lambda e: (e[0], e[1]))

    # operators active on a date
    def attendings(d: date):
        out = [o for o, _ in OPERATORS[:5] if not (o == "OP05" and d >= date(2025, 10, 1))]
        out += [o for o in ("OP06", "OP07") if d >= date(2025, 7, 1)]
        return out

    def fellows(d: date):
        return ["OP08"] + ([] if d >= date(2025, 7, 1) else ["OP06", "OP07"])

    free_at = {1: datetime(2000, 1, 1), 2: datetime(2000, 1, 1), 3: datetime(2000, 1, 1)}
    procs, encs, usage = [], [], []
    pid = 0
    for ready, _, kind, p in events:
        pid += 1
        proc_id, enc_id = f"PR{pid:06d}", f"EN{pid:06d}"
        patient = pat["patient_id"].iloc[int(rng.integers(0, n_patients))]
        if kind == "stemi":
            code = "PCI_STEMI"
            lab = min(free_at, key=lambda l: (free_at[l], l))
            turnover = int(np.clip(rng.normal(18, 5), 8, 35))
            in_room = max(ready, free_at[lab] + timedelta(minutes=turnover))
            prep = int(rng.integers(6, 13))
            op_pool = attendings(ready.date())
            sched = None
            arrival = p["arrival"]
        else:
            code, lab, sched = p["code"], p["lab"], p["sched"]
            arrival = None
            op_pool = attendings(sched.date()) if code != "DIAG" else attendings(sched.date()) + fellows(sched.date())
            if p["cancelled"]:
                procs.append(dict(procedure_id=proc_id, encounter_id=enc_id, patient_id=patient, proc_type_code=code, lab_id=lab,
                                  operator_id=str(rng.choice(op_pool)), status="Cancelled", scheduled_start_ts=ts(sched),
                                  ed_arrival_ts=None, in_room_ts=None, start_ts=None, first_device_ts=None, end_ts=None,
                                  out_room_ts=None, access_site=None, contrast_ml=None, src_updated_ts=ts(sched)))
                encs.append(dict(encounter_id=enc_id, patient_id=patient, admit_ts=ts(sched - timedelta(hours=2)), discharge_ts=None,
                                 admission_source="Elective"))
                continue
            turnover = int(np.clip(rng.normal(22, 6), 10, 45))
            planned_in = ready + (timedelta(minutes=int(rng.integers(0, 31))) if p["first"] and rng.random() < 0.55 else timedelta(0))
            in_room = max(planned_in, free_at[lab] + timedelta(minutes=turnover))
            prep = p["prep_plan"]
        start = in_room + timedelta(minutes=prep)
        dur = max(8, int(rng.lognormal(np.log(MEAN_DURATION[code]), 0.35)))
        end = start + timedelta(minutes=dur)
        out_room = end + timedelta(minutes=int(rng.integers(5, 13)))
        free_at[lab] = out_room
        device = start + timedelta(minutes=int(rng.integers(8, 21))) if code == "PCI_STEMI" else None
        radial = rng.random() < (0.65 if code == "PCI_STEMI" else 0.80)
        contrast = int(np.clip(rng.normal(MEAN_CONTRAST[code], MEAN_CONTRAST[code] * 0.3), 20, 450))
        operator = str(rng.choice(op_pool))
        procs.append(dict(procedure_id=proc_id, encounter_id=enc_id, patient_id=patient, proc_type_code=code, lab_id=lab,
                          operator_id=operator, status="Completed", scheduled_start_ts=ts(sched), ed_arrival_ts=ts(arrival),
                          in_room_ts=ts(in_room), start_ts=ts(start), first_device_ts=ts(device), end_ts=ts(end),
                          out_room_ts=ts(out_room), access_site="Radial" if radial else "Femoral", contrast_ml=contrast,
                          src_updated_ts=ts(out_room)))
        admit = arrival if arrival else in_room - timedelta(hours=int(rng.integers(1, 4)))
        stay = timedelta(days=float(rng.uniform(2, 5))) if code == "PCI_STEMI" else timedelta(hours=float(rng.uniform(3, 30)))
        encs.append(dict(encounter_id=enc_id, patient_id=patient, admit_ts=ts(admit), discharge_ts=ts(out_room + stay),
                         admission_source="Emergency" if code == "PCI_STEMI" else "Elective"))
        # supplies
        def add(item, qty):
            usage.append(dict(usage_id=f"US{len(usage) + 1:07d}", procedure_id=proc_id, item_code=item, quantity=float(qty)))
        add("SHEATH", 1); add("GUIDEWIRE", int(rng.integers(1, 3)))
        if code in ("DIAG", "OTHER"):
            add("DIAG_CATH", int(rng.integers(1, 3)))
        else:
            add("GUIDE_CATH", 1); add("BALLOON", int(rng.integers(1, 3))); add("INFL_DEVICE", 1)
            add("DES_STENT", int(rng.integers(1, 3)) if code == "PCI_STEMI" else int(rng.choice([1, 2, 3], p=[0.55, 0.35, 0.10])))
        add("CONTRAST", round(contrast / 100, 1))
        add("TR_BAND" if radial else "CLOSURE_DEV", 1)

    proc = pd.DataFrame(procs)
    enc = pd.DataFrame(encs)
    use = pd.DataFrame(usage)

    # ------------------------------------------------------------ infection events
    ev = []
    done = proc[proc["status"] == "Completed"]
    p_inf = np.where(done["proc_type_code"] == "PCI_STEMI", 0.025, np.where(done["access_site"] == "Femoral", 0.014, 0.008))
    for (_, r), p_i in zip(done.iterrows(), p_inf):
        if rng.random() < p_i:
            when = datetime.strptime(r["end_ts"], FMT) + timedelta(days=int(rng.integers(1, 15)))
            ev.append(dict(event_id=f"IN{len(ev) + 1:06d}", procedure_id=r["procedure_id"], event_ts=ts(when),
                           event_type="Confirmed" if rng.random() < 0.3 else "Suspected"))
    events_df = pd.DataFrame(ev)

    # ------------------------------------------------------------ providers (history rows, for a slowly changing dimension)
    prov = [dict(provider_id=o, provider_name=f"Operator {o[2:]}", role=r, is_active=1, effective_from="2025-01-01") for o, r in OPERATORS]
    prov += [dict(provider_id="OP06", provider_name="Operator 06", role="Attending", is_active=1, effective_from="2025-07-01"),
             dict(provider_id="OP07", provider_name="Operator 07", role="Attending", is_active=1, effective_from="2025-07-01"),
             dict(provider_id="OP05", provider_name="Operator 05", role="Attending", is_active=0, effective_from="2025-10-01")]
    provider = pd.DataFrame(prov)

    # ------------------------------------------------------------ inject known problems (disjoint sets)
    manifest = dict(INJECT)
    completed_idx = list(proc.index[proc["status"] == "Completed"])
    stemi_idx = [i for i in completed_idx if proc.at[i, "proc_type_code"] == "PCI_STEMI"]
    taken: set = set()

    def pick(pool, k):
        pool = [i for i in pool if i not in taken]
        chosen = [int(i) for i in rng.choice(pool, k, replace=False)]
        taken.update(chosen)
        return chosen

    for i in pick(completed_idx, INJECT["proc_end_before_start"]):
        proc.at[i, "end_ts"] = ts(datetime.strptime(proc.at[i, "start_ts"], FMT) - timedelta(minutes=int(rng.integers(5, 41))))
    for i in pick(completed_idx, INJECT["proc_missing_start"]):
        proc.at[i, "start_ts"] = None
    for k, i in enumerate(pick(completed_idx, INJECT["proc_orphan_patient"])):
        proc.at[i, "patient_id"] = f"PT9{k:05d}"
        enc.loc[enc["encounter_id"] == proc.at[i, "encounter_id"], "patient_id"] = f"PT9{k:05d}"
    for i in pick(completed_idx, INJECT["proc_orphan_operator"]):
        proc.at[i, "operator_id"] = "OP99"
    for k, i in enumerate(pick(completed_idx, INJECT["contrast_out_of_range"])):
        proc.at[i, "contrast_ml"] = 9999 if k % 2 == 0 else -50
    for i in pick(stemi_idx, INJECT["d2b_negative"]):
        proc.at[i, "first_device_ts"] = ts(datetime.strptime(proc.at[i, "ed_arrival_ts"], FMT) - timedelta(minutes=10))
    dup_rows = proc.loc[pick(completed_idx, INJECT["proc_duplicate_rows"])].copy()
    dup_rows["src_updated_ts"] = [ts(datetime.strptime(t, FMT) + timedelta(hours=1)) for t in dup_rows["src_updated_ts"]]
    proc = pd.concat([proc, dup_rows], ignore_index=True)

    # infection events pointing at procedures that do not exist
    orphans = pd.DataFrame([dict(event_id=f"IN9{k:05d}", procedure_id=f"PR9{k:05d}", event_ts="2025-06-15 10:00:00",
                                 event_type="Suspected") for k in range(INJECT["infection_orphan"])])
    events_df = pd.concat([events_df, orphans], ignore_index=True)

    # patient problems, each on its own patients
    ppool = list(range(len(pat)))
    used_p: set = set()

    def pick_p(k):
        pool = [i for i in ppool if i not in used_p]
        chosen = [int(i) for i in rng.choice(pool, k, replace=False)]
        used_p.update(chosen)
        return chosen

    for i in pick_p(INJECT["birth_date_missing"]):
        pat.at[i, "birth_date"] = None
    for i in pick_p(INJECT["birth_date_future"]):
        pat.at[i, "birth_date"] = "2031-01-01"
    for i in pick_p(INJECT["sex_noncanonical"]):
        pat.at[i, "sex"] = {"M": rng.choice(["Male", "male", "m"]), "F": rng.choice(["Female", "female", "f"])}[pat.at[i, "sex"]]
    for k, i in enumerate(pick_p(INJECT["sex_unknown"])):
        pat.at[i, "sex"] = "U" if k % 2 == 0 else ""
    older = pat.loc[pick_p(INJECT["patient_duplicate_rows"])].copy()  # an older version of the same patient
    older["birth_date"] = [(date.fromisoformat(b) + timedelta(days=365)).isoformat() for b in older["birth_date"]]
    older["src_updated_ts"] = "2024-06-01 00:00:00"
    pat = pd.concat([pat, older], ignore_index=True)

    # code variants for access site (mappable spellings)
    manifest["access_site_noncanonical"] = 0
    for i in pick([i for i in completed_idx if proc.at[i, "access_site"] in ("Radial", "Femoral")], 150):
        proc.at[i, "access_site"] = {"Radial": rng.choice(["RADIAL", "radial", "Rad"]), "Femoral": rng.choice(["FEMORAL", "femoral", "Fem"])}[proc.at[i, "access_site"]]
        manifest["access_site_noncanonical"] += 1

    # ------------------------------------------------------------ reference tables
    labs = pd.DataFrame(LABS, columns=["lab_id", "lab_name", "room_type"])
    ptypes = pd.DataFrame(PROC_TYPES, columns=["code", "description", "category"])
    items = pd.DataFrame(SUPPLY_ITEMS, columns=["item_code", "item_name", "category", "unit_cost_sar"])

    unique_proc = proc["procedure_id"].nunique()
    manifest.update(dict(
        seed=seed, procedure_rows_in_source=int(len(proc)), unique_procedures=int(unique_proc),
        completed_unique=int((proc.drop_duplicates("procedure_id")["status"] == "Completed").sum()),
        cancelled_unique=int((proc.drop_duplicates("procedure_id")["status"] == "Cancelled").sum()),
        quarantined_expected=INJECT["proc_end_before_start"] + INJECT["proc_missing_start"] + INJECT["proc_orphan_patient"],
        patient_rows_in_source=int(len(pat)), unique_patients=int(pat["patient_id"].nunique()),
        infection_events_in_source=int(len(events_df)), supply_usage_rows=int(len(use))))
    return dict(patient=pat, provider=provider, lab=labs, procedure_type=ptypes, encounter=enc, procedure=proc,
                infection_event=events_df, supply_item=items, supply_usage=use, manifest=manifest)


def write(path: str = "data/source.db", manifest_path: str = "data/injected_issues.json", seed: int = SEED) -> dict:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tables = build(seed)
    manifest = tables.pop("manifest")
    if os.path.exists(path):
        os.remove(path)
    con = sqlite3.connect(path)
    for name, df in tables.items():
        df.to_sql(f"src_{name}", con, index=False)
    con.commit()
    con.close()
    json.dump(manifest, open(manifest_path, "w"), indent=2)
    return manifest


if __name__ == "__main__":
    m = write()
    print(json.dumps(m, indent=1))
