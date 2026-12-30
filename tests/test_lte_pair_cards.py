"""Optional regressions with the two reference firmware directories (see docs/lte-pairs.md)."""
import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import res_audit
import res_cmn_synthesis as cmn
import res_endc as rf
import res_endc_replay as endc_replay
import res_subband as subband
import res_twca_routes as routes
from res_lte_pairs import Planner, Role
from res_lte_pairs_audit import holdout, remaining, stats

ROOT = Path(__file__).resolve().parents[1]


def card_path(source, name):
    return Path(os.environ[source]) / f"rf_config_{name}_0_0.mbn"


def planner(source, name, hide=True):
    c = routes.read_card(card_path(source, name))
    return Planner(c["raw"], routes.card_cmn(c), holdout=hide)


def run(script, *args):
    subprocess.run([sys.executable, ROOT / "tools" / script, *args], check=True, stdout=subprocess.DEVNULL)


def expanded(card, field):
    return [([(card.descriptors[d], i) for d, i in (card.mappings[n] for n in row[:-1])], row[-1])
            for row in card.rows[field]]


def unmatched(raw):
    matches = routes.match_targets(raw, routes.combo_keys(raw), ul_ca=True, tx_variants=True)
    return [(m["record"], m["status"]) for m in matches if m["donor_row"] is None]


class CardTests(unittest.TestCase):
    @unittest.skipUnless(os.getenv("RF13") and os.getenv("RF15"), "set RF13 and RF15")
    def test_reference_corpus(self):
        with tempfile.TemporaryDirectory() as out:
            path = Path(out) / "holdout.tsv"
            run("res_lte_pairs_audit.py", os.environ["RF13"], os.environ["RF15"], "--tsv", path)
            with path.open() as stream:
                rows = list(csv.DictReader(stream, delimiter="\t"))
        self.assertEqual(len({(r["source"], r["card"], r["row"]) for r in rows}), 7326)
        controls = [r for r in rows if r["group"] == "controls"]
        self.assertEqual((len(controls), sum(r["guarded_rank"] == "1" for r in controls)), (33, 32))
        additional = [r for r in rows if r["group"] == "additional"]
        for row in additional:
            for key in ("old_rank", "new_rank", "context_rank", "guarded_proto", "guarded_rank"):
                row[key] = int(row[key])
            row["shared"] = row["shared"] == "True"
        totals = stats(additional)
        self.assertEqual([totals[k] for k in ("cards", "rows", "covered", "old", "prototype")],
                         [101, 7144, 6871, 3439, 5344])
        self.assertEqual([totals[k] for k in ("context", "gained", "lost", "recovered")], [5632, 298, 10, 40])
        self.assertEqual([totals[k] for k in ("guarded_covered", "guarded_proto", "guarded_top", "shared")],
                         [5996, 4716, 4992, 58])
        gained = [r for r in additional if r["guarded_rank"] != 1 and r["revised_rank"] == "1"]
        self.assertEqual(sorted(r["bands"] for r in gained), ["(3, 5)"] * 6 + ["(71, 2)"] * 4)
        self.assertFalse(any(r["guarded_rank"] == 1 and r["revised_rank"] != "1" for r in additional))
        self.assertEqual(sum(r["study_rank"] != "0" for r in additional), 6482)
        self.assertEqual(sum(r["study_rank"] == "1" for r in additional), 5331)
        self.assertTrue(all(r["revised_best"] == r["study_best"] for r in additional if r["guarded_best"] != "[]"))
        print(f"holdout {totals}", flush=True)

    @unittest.skipUnless(os.getenv("RF13") and os.getenv("RF15"), "set RF13 and RF15")
    def test_cmn_reconstruction(self):
        text = subprocess.check_output([sys.executable, ROOT / "tools/res_cmn_synthesis.py", "--validate",
                                        os.environ["RF13"], os.environ["RF15"]], text=True)
        counts = json.loads(text)
        self.assertEqual(counts["cards"], 104)
        self.assertEqual((counts["rx_rows"], counts["alias_rows"]), (135377, 27769))
        self.assertEqual((counts["devices"], counts["linked"], counts["resources"]), (24039, 20790, 24041))
        self.assertEqual(counts["distinct_slots"], counts["resources"])
        self.assertEqual(counts["roundtrip"], counts["encodable"])
        self.assertEqual((counts["hidden"], counts["paths"], counts["prefix"], counts["exact"], counts["alias_only"]),
                         (3960, 2804, 2602, 2545, 34))

    @unittest.skipUnless(os.getenv("RF13") and os.getenv("RF15"), "set RF13 and RF15")
    def test_requested_pair_only(self):
        for src, name, donor in (("RF13", "0542", "0850"), ("RF15", "0305", "0310")):
            with tempfile.TemporaryDirectory() as out:
                cmd = [sys.executable, ROOT / "tools/res_twca_routes.py", card_path(src, name),
                       card_path(src, donor), "--targets", "38A-3A", "--output-dir", out]
                before = subprocess.run(cmd, capture_output=True, text=True)
                self.assertIn("nothing to build", before.stderr)
                after = subprocess.run(cmd + ["--experimental-lte-pairs"], capture_output=True, text=True)
                if src == "RF13":
                    self.assertEqual(after.returncode, 0, after.stderr)
                    result = json.loads(after.stdout)
                    self.assertEqual((list(result["targets"]), result["lte_added"]), (["38A-3A"], 2))
                else:
                    self.assertNotEqual(after.returncode, 0)
                    self.assertIn("lacks joint switch evidence for rx 52/19", after.stderr)
                    self.assertFalse(list(Path(out).iterdir()))

    @unittest.skipUnless(os.getenv("RF15"), "set RF15")
    def test_0305_switch(self):
        p = planner("RF15", "0305", hide=False)
        self.assertEqual([p.paths[i][0] for i in (228, 306)], [2, 1])
        options = p.candidates((Role(3, 4, True), Role(38, 4, False)))
        self.assertFalse(any(c.accepted for c in options))
        blocked = [c for c in options if not c.issues]
        self.assertEqual({c.ids for c in blocked}, {(24, 62), (32, 62), (105, 62)})
        for c in blocked:
            self.assertEqual(c.unknown, {("rx", (52, 19), bytes(8), bytes([2]) + bytes(7))})
            self.assertEqual([p.resources[i].chains for i in c.ids], [(22, 9, 15, 2), (21, 8, 14, 1)])

    @unittest.skipUnless(os.getenv("RF13"), "set RF13")
    def test_0542_ranking(self):
        p = planner("RF13", "0542")
        report = list(holdout(p, "0542", 1))
        totals = stats(report)
        self.assertEqual([totals[k] for k in ("rows", "old", "prototype", "context", "lost")], [43, 24, 30, 33, 0])
        self.assertEqual([r["bands"] for r in report if r["new_rank"] > 1 and r["guarded_rank"] == 1
                          and r["context_rank"] == 1], [(5, 1), (5, 3), (8, 1)])
        # The two examples can predict each other's TX branch, never their own. Neither enables a build.
        tx = {r["row"]: r for r in report if r["tx_analogue"]}
        self.assertEqual({ix: r["tx_analogue"] for ix, r in tx.items()},
                         {4: (3, 18, (68, 61)), 18: (1, 4, (60, 61))})
        for r in tx.values():
            self.assertEqual(r["tx_choices"], [r["gold"]])
            self.assertEqual(r["study_best"], [])
        for a, b in ((20, 28), (28, 20)):
            self.assertFalse(any(c.accepted for c in p.candidates((Role(a, 2, True), Role(b, 2, False)))))

    @unittest.skipUnless(os.getenv("RF15") and os.getenv("RF13"), "set RF13 and RF15")
    def test_shared_secondary_evidence(self):
        for src, name, expected in (("RF15", "0310", True), ("RF15", "0427", True), ("RF13", "0850", False)):
            p = planner(src, name)
            rows = [(keys, gold) for _, keys, gold in p.examples if {k.band for k in keys} == {20, 28}]
            self.assertEqual(len(rows), 2)
            for keys, gold in rows:
                c = next(c for c in p.candidates(keys) if c.ids == gold)
                self.assertEqual((c.accepted, c.shared), (expected, expected))
            p.witnesses.clear()
            for keys, gold in rows:
                self.assertFalse(next(c for c in p.candidates(keys) if c.ids == gold).accepted)

    def compare(self, src, name, n, baseline_hash, counts, extra_count, donor_ids=None):
        base = card_path(src, name)
        donors = sorted(p for p in base.parent.glob("rf_config_*_0_0.mbn") if p != base)
        self.assertEqual(len(donors), n)
        if donor_ids:
            donors = [card_path(src, x) for x in donor_ids]
        stock = routes.read_card(base)["raw"]
        with tempfile.TemporaryDirectory() as temp:
            def build(trial):
                out = Path(temp) / ("new" if trial else "old")
                args = [base, *donors, "--output-dir", out, "--targets", "all", "--ul-ca", "--lower-mimo",
                        "--endc", "--nrca"]
                if src == "RF13":
                    args.extend(["--endc-nrca-donor", ROOT / "data/myron-5g.txt"])
                if trial:
                    args.append("--experimental-lte-pairs")
                run("res_twca_routes.py", *args)
                raw = next(out.glob("*-res.protobuf")).read_bytes()
                self.assertEqual(res_audit.load_raw(next(out.glob("*-res.dat"))), raw)
                own = res_audit.audit(stock)
                for key, failures in res_audit.audit(raw, res_audit.receivers_of(stock)).items():
                    self.assertFalse(failures - own.get(key, set()))
                self.assertEqual(unmatched(raw), unmatched(stock))
                return out, raw, json.loads((out / "summary.json").read_text())

            _, before, baseline = build(False)
            out, after, trial = build(True)
            self.assertNotIn("experimental_lte_pairs", baseline)
            self.assertEqual(routes.sha(before), baseline_hash)
            self.assertEqual((len(routes.rrc_records(before)), rf.endc_count(before), routes.nrca_count(before)), counts)
            extras = trial["experimental_lte_pairs"]
            self.assertEqual(len(extras), extra_count)
            study = remaining([base, *donors], out)
            self.assertEqual((study["checked"], study["unchecked"], study["changed"]), (extra_count, [], {}))
            self.assertNotIn("study-only", study["reasons"])
            self.assertEqual(study["targets"]["B38A[3]+B3A[3];A[1]"], "switch")
            self.assertEqual(study["missing"], 202 if name == "0305" else 162 if donor_ids else 165)
            files_before = set(out.iterdir())
            simulated, result = cmn.experiment([base, *donors], out)
            self.assertEqual(set(out.iterdir()), files_before)
            self.assertEqual(after, next(out.glob("*-res.protobuf")).read_bytes())
            expected = 12 if name == "0305" else 6 if donor_ids else 7
            self.assertEqual(result["replayed"], expected)
            self.assertEqual(result["lte"], [counts[0] + extra_count, counts[0] + extra_count + expected])
            self.assertEqual(result["resources"][2] - result["resources"][1], 2 if name == "0305" else expected)
            self.assertEqual(result["targets"]["B38A[3]+B3A[3];A[1]"], "switch")
            forced = result["forced_switches"]["B38A[3]+B3A[3];A[1]"]
            self.assertEqual({x["port"] for x in forced}, {(62, 19), (63, 24)} if src == "RF13" else {(52, 19)})
            self.assertEqual(unmatched(simulated), unmatched(after))
            self.assertEqual(rf.endc_count(simulated), counts[1])
            self.assertEqual(routes.nrca_count(simulated), counts[2])
            self.assertEqual(routes.rrc_records(simulated)[:-expected], routes.rrc_records(after))
            if src == "RF13":
                self.assertEqual(set(result["unresolved_flags"].values()), {0, 1})
                self.assertEqual(result["missing_band_inventory"][7]["full_plls"], [])
                new_paths = {q for row in result["alternate_probe"] for part in row["parts"] for q in part["new_rx_paths"]}
                self.assertTrue({156, 170} <= new_paths)
                if donor_ids:
                    self.assertEqual(result["from_catalog"], {"no_anchor": 85, "catalog": 47, "overlap": 2,
                                                              "candidate": 4, "switch": 1, "route-flags": 1})
                    self.assertEqual({p["origin"] for row in result["proposals"] for p in row["parts"]},
                                     {"stock", "new"})
                    both = {row["expression"]: len(row["donor_allocations"]["both"])
                            for row in result["proposals"] if row["donor_allocations"]["both"]}
                    self.assertEqual(both, {"B48A[3]+B4A[2];A[1]": 4, "B66A[2];A[1]+B48A[3]": 3})
                    comparison = endc_replay.experiment(base.parent, out, ROOT / "data/myron-5g.txt",
                                                        ("stock", "new", "reused", "lab2", "all-before",
                                                         "all-after", "combined"))
                    runs = comparison["runs"]
                    self.assertEqual([x["after"] for x in runs.values()], [530, 530, 535, 547, 580, 580, 630])
                    self.assertEqual(runs["stock"]["digest"], result["sha256"])
                    self.assertEqual(runs["new"]["digest"], runs["stock"]["digest"])
                    self.assertEqual(runs["all-before"]["digest"], runs["all-after"]["digest"])
                    focus = runs["reused"]
                    self.assertEqual((focus["names"], focus["endc_precedent"]), (4, 5))
                    self.assertEqual({tuple(v) for row in focus["details"] for v in row["roles"]},
                                     {("B38", 8), ("B38", 14)})
                    self.assertTrue(all(r["controls"] == {"62/3": "4+13"} for r in focus["details"]))
                    self.assertEqual(runs["all-after"]["flags"]["041d-device-profile"], 6)
                    self.assertEqual(runs["combined"]["flags"]["041d-device-profile"], 29)
                    self.assertEqual((comparison["lte"], comparison["nr_ca"]), ([779, 785], 1998))
                    self.assertEqual(set(out.iterdir()), files_before)
            else:
                self.assertEqual(len(result["missing_band_inventory"][7]["inputs"]), 2)
            print(f"{name} CMN {result['lte']} resources {result['resources']} replay {result['replayed']}", flush=True)
            self.assertEqual(routes.rrc_records(after)[:counts[0]], routes.rrc_records(before))
            self.assertEqual([routes.lte_expression(r) for r in routes.rrc_records(after)[counts[0]:]],
                             [x["expression"] for x in extras])
            old, new = rf.Card(before), rf.Card(after)
            for key in ("r31", "r61", "r65", "r66"):
                self.assertEqual(getattr(old, key), getattr(new, key))
            self.assertEqual(old.rows.keys(), new.rows.keys())
            added = {x["row"] for x in extras}
            self.assertEqual(len(added), extra_count)
            for field, table in new.rows.items():
                kept = [row for i, row in enumerate(expanded(new, field)) if field != 38 or i not in added]
                self.assertEqual(expanded(old, field), kept)
                if field in rf.LTE_FIELDS:
                    for i in range(len(table)):
                        self.assertTrue(routes.reachable(table, i, new.descriptors, new.mappings))

            def other_rrc_fields(raw):
                rrc = routes.field(routes.protobuf_fields(raw), 7)[6]
                return [(f[0], f[6]) for f in routes.protobuf_fields(rrc) if f[0] not in (3, 7)]

            self.assertEqual(other_rrc_fields(before), other_rrc_fields(after))
            self.assertEqual(other_rrc_fields(after), other_rrc_fields(simulated))
            _, ms, tables, idx = routes.route_index(after)
            for extra, r in zip(extras, routes.rrc_records(after)[counts[0]:]):
                sig = tuple(sorted(map(routes.component_signature, routes.components(r))))
                self.assertEqual(idx[38, sig], [extra["row"]])
                ids = [ms[x][1] for x in tables[38][extra["row"]][:-1]]
                self.assertEqual(ids, extra["resources"])
                self.assertTrue(all(i < baseline["lte_resources_before"] for i in ids))
            if src == "RF13":
                pair_ids = {x["expression"]: x["resources"] for x in extras}
                self.assertEqual(pair_ids["B38A[3]+B3A[2];A[1]"], [69, 8])
                self.assertEqual(pair_ids["B38A[2]+B3A[3];A[1]"], [23, 14])
                split = out / "split"
                run("res_subband.py", base, card_path(src, "0543"), "--res", next(out.glob("*-res.dat")),
                    "--output-dir", split, "--keep-28a", "--28a-port")
                split_raw = res_audit.load_raw(next(split.glob("*-res.dat")))
                self.assertEqual(routes.rrc_records(split_raw), routes.rrc_records(after))
                self.assertEqual(rf.Card(split_raw).rows, new.rows)
                self.assertEqual(res_audit.audit(split_raw), res_audit.audit(after))
                donor = routes.read_card(card_path(src, "0543"))
                front = routes.card_cmn(routes.read_card(base))
                other = routes.card_cmn(donor)
                changed, bands, twins, report = subband.add_cmn_sub_bands(front, other)
                adapted, _ = subband.add_res_twins(simulated, donor["raw"], set(bands), twins,
                                                    subband.Cmn(other).twins(), all(t["same_chain"] for t in report))
                subband.check(front, changed, simulated, adapted, other, twins, set(bands))
                subband.adapt(changed, twins, True, False, True)
                self.assertEqual(routes.rrc_records(simulated), routes.rrc_records(adapted))
                self.assertEqual(rf.Card(simulated).rows, rf.Card(adapted).rows)
            print(f"{name} LTE {counts[0]} -> {len(routes.rrc_records(after))}, "
                  f"EN-DC {rf.endc_count(after)}, NR-CA {routes.nrca_count(after)}, "
                  f"replay {extra_count}/{extra_count}, pre-existing unmatched {len(unmatched(stock))}", flush=True)

    @unittest.skipUnless(os.getenv("RF13"), "set RF13")
    def test_0542_build(self):
        self.compare("RF13", "0542", 42, "6ea119c6bbde65f752d45b7ce4d8965f05cea0fef32c23688090d287da03613a",
                     (767, 528, 2001), 12)

    @unittest.skipUnless(os.getenv("RF13"), "set RF13")
    def test_0542_ranked_donors(self):
        # Freeze the order from the individual builds (RfCardDonor.rank without a device scan).
        donors = ("0850 0851 0852 0550 0551 0552 0680 0681 0682 0561 0563 0565 0840 0841 0842 0843 "
                  "0860 0861 0862 0541 0651 0652 0661 0662 0950 0951 0560 0562 0564 0566 0650 0800 "
                  "0801 0802 0700 0701 0702").split()
        self.compare("RF13", "0542", 42, "2f976cf420fb81632d3afc9101bafadb2e1ca2f9988473ab77132f1b3b107209",
                     (767, 530, 1998), 12, donors)

    @unittest.skipUnless(os.getenv("RF15"), "set RF15")
    def test_0305_build(self):
        self.compare("RF15", "0305", 60, "77cbb882325156233a590ea87391b9270463b06b474951eb895f33745de39616",
                     (1196, 625, 1513), 10)
