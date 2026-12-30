"""Source coverage, validation failures, ambiguous matches and format flags."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from build_answers import CACHE, audit, main, parse_exam_html
from solve_now import launch_url, view_id
from solver import (AnswerBank, MATCHING, MULTI, SINGLE, _rank_choices,
                    choice_sets, normalise, option_indices, validation_errors)


class BankTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bank = AnswerBank()
        cls.by_number = {q["number"]: q for q in cls.bank.questions}

    def test_release_counts(self):
        report = audit(self.bank.data)
        self.assertEqual(report["schema_errors"], 0)
        self.assertEqual(report["unique_ids"], 172)
        self.assertEqual(report["source_number_gaps"], [22, 137])
        self.assertEqual(report["stats"]["by_type"], {MATCHING: 8, MULTI: 31, SINGLE: 133})
        self.assertEqual(report["stats"]["by_answer_count"], {"0": 8, "1": 133, "2": 19, "3": 12})
        self.assertEqual(report["stats"]["unique_prompts"], 168)
        self.assertEqual(report["stats"]["image_or_exhibit"], 49)
        self.assertEqual(report["stats"]["exhibit_questions"], 40)
        self.assertEqual(report["stats"]["pt_activities"], 0)
        self.assertEqual(report["stats"]["auto_gradable_questions"], 172)
        self.assertEqual(report["stats"]["auto_choice_questions"], 164)
        self.assertEqual(report["stats"]["auto_image_or_exhibit"], 49)
        self.assertEqual(report["stats"]["auto_matching_questions"], 8)
        self.assertEqual(report["stats"]["matching_pairs"], 35)
        self.assertEqual(report["manual_review"], {})
        self.assertEqual(report["source_counts"]["marked_answers"], 226)
        self.assertEqual(report["source_counts"]["choices"], 760)
        self.assertEqual(report["source_counts"]["choice_lists"], 171)

    @unittest.skipUnless(CACHE.is_file(), "optional cached source is absent")
    def test_exact_cached_source_coverage(self):
        html = CACHE.read_bytes().decode("utf-8")
        self.assertEqual(parse_exam_html(html), self.bank.data)
        self.assertEqual(audit(self.bank.data, html)["unique_ids"], 172)

    def test_parser_keeps_images_with_their_own_question_and_nested_answer_markers(self):
        data = parse_exam_html("""
          <div class="thecontent"><h3>SRWE Course Final Exam</h3>
          <p>1. First question?</p><ul><li class="correct_answer">one</li><li>two</li></ul>
          <p>2. Second question? (Choose two.)<br><img src="/diagram.jpg"></p>
          <ul><li><span class="correct_answer">A</span></li><li class="correct_answer">B</li><li>C</li></ul>
          <p>3. Open the PT Activity to continue.</p>
          <p>4. Match the steps.</p><table><tr><td>Step 1</td><td>Begin</td></tr></table>
          </div>""")
        self.assertEqual(validation_errors(data), [])
        one, two, pt, matching = data["questions"]
        self.assertTrue(one["auto_gradable"])
        self.assertEqual(two["answers"], ["A", "B"])
        self.assertTrue(two["has_image"] and two["auto_gradable"])
        self.assertEqual(two["manual_reasons"], [])
        self.assertEqual(pt["manual_reasons"], ["pt_activity"])
        self.assertEqual(matching["matching_notes"], ["Step 1 | Begin"])
        self.assertNotIn("Step 1", matching["prompt"])

    def test_reject_partial_source_and_preserve_existing_output(self):
        with TemporaryDirectory() as directory:
            temp = Path(directory)
            source, out = temp / "empty.html", temp / "answers.json"
            out.write_text("saved", encoding="utf-8")
            source.write_text('<div class="thecontent"><h3>SRWE Final Exam</h3>'
                              '<p>1. What changed?</p><ul><li class="correct_answer">A</li>'
                              '<li>B</li></ul></div>', encoding="utf-8")
            from contextlib import redirect_stderr
            import io
            with redirect_stderr(io.StringIO()) as output:
                result = main(["--offline", "--source", str(source), "--out", str(out),
                               "--report", str(temp / "audit.json")])
            self.assertEqual(result, 1)
            self.assertIn("previously published", output.getvalue())
            self.assertEqual(out.read_text(), "saved")

    def test_schema_and_cross_field_errors(self):
        for field, value in (("id", "srwe_final-2"), ("type", "other"), ("has_image", False),
                             ("auto_gradable", False), ("choice_is_correct", []),
                             ("number_of_answers", 2), ("answers", ["unpublished answer"]),
                             ("manual_reasons", ["missing_key"]), ("prompt", "  ")):
            with self.subTest(field=field):
                data = deepcopy(self.bank.data)
                data["questions"][0][field] = value
                self.assertTrue(validation_errors(data))

    def test_disputed_cases_do_not_fall_back_to_primary_key(self):
        question = self.by_number[122]
        cases = list(choice_sets(question))
        self.assertEqual(len(cases), 7)
        self.assertNotIn("Case 7", question["prompt"])
        self.assertEqual(len(list(choice_sets(self.by_number[131]))), 2)
        for case in cases:
            choices = list(reversed(case["choices"]))
            decision = self.bank.decide(question["prompt"], choices)
            self.assertEqual(sorted(choices[i] for i in decision.indices), sorted(case["answers"]))
        choices[0] = "unpublished distractor"
        decision = self.bank.decide(question["prompt"], choices)
        self.assertIn("unresolved_choice_set", decision.review)
        self.assertFalse(decision.indices)

    def test_known_variant_choices_can_form_a_new_consistent_set(self):
        question = self.by_number[122]
        choices = ["adjusting the route metric", "assigning ports to VLANs", "modifying the default VLAN",
                   "creating SVI interfaces", "enabling IP routing", "installing a static route",
                   "implementing a routing protocol"]
        expected = {"assigning ports to VLANs", "creating SVI interfaces", "enabling IP routing"}
        result = self.bank.decide(question["prompt"], choices)
        self.assertFalse(result.review)
        self.assertEqual({choices[i] for i in result.indices}, expected)

        # Exact known labels, a consistent key and the requested count are all required.
        for changed in ([*choices, "creating VLANs"],
                        ["unpublished distractor", *choices[1:]],
                        [*choices[:4], "disabling IP routing", *choices[5:]]):
            with self.subTest(choices=changed):
                self.assertFalse(self.bank.decide(question["prompt"], changed).indices)
        conflict = deepcopy(question)
        conflict["choice_is_correct"][conflict["choices"].index("enabling IP routing")] = False
        self.assertFalse(_rank_choices([(conflict, 100)], question["prompt"], choices).indices)

    def test_all_published_choices_round_trip(self):
        for q in self.bank.questions:
            prompt = "\ufeff" + q["prompt"] + "\u200b 10 of 60"
            group, score = self.bank.candidates(prompt)
            self.assertIn(q["id"], [item["id"] for item in group])
            self.assertEqual(score, 100)
            if not q["auto_gradable"]:
                result = self.bank.decide(prompt, q["choices"])
                self.assertFalse(result.indices)
                self.assertEqual(set(q["manual_reasons"]), set(result.review))
                continue
            for case in choice_sets(q):
                choices = case["choices"][1:] + case["choices"][:1]
                options = [f"{item}\u200c {i+1} of {len(choices)}" for i, item in enumerate(choices)]
                decision = self.bank.decide(prompt, options)
                self.assertEqual(sorted(choices[i] for i in decision.indices), sorted(case["answers"]))

    def test_parser_edge_cases(self):
        self.assertIn("serial 0/1/1 What is the purpose", self.by_number[23]["prompt"])
        self.assertNotIn("Copy", self.by_number[23]["prompt"])
        self.assertEqual(len(self.by_number[82]["answers"]), 3)
        self.assertEqual(len(self.by_number[43]["matching_notes"]), 6)
        self.assertEqual(len(self.by_number[108]["matching_notes"]), 4)
        self.assertTrue(self.by_number[45]["has_image"])
        self.assertFalse(self.by_number[45]["has_exhibit"])
        self.assertEqual(len(self.by_number[173]["answers"]), 3)

    def test_missing_choice_is_not_a_partial_match(self):
        question = self.by_number[82]
        options = list(question["choices"])
        options[options.index(question["answers"][1])] = "None"
        result = self.bank.decide(question["prompt"], options)
        self.assertFalse(result.indices)
        self.assertTrue(result.review)
        self.assertEqual(option_indices(["Enabled", "Enabled"], ["Enabled"]), ())
        self.assertEqual(option_indices(["2001::1", "2001:1"], ["2001:1"]), (1,))
        self.assertEqual(option_indices(["192.0.2.40"], ["192.0.2.41"]), ())

    def test_fuzzy_matching_keeps_numeric_and_negative_distinctions(self):
        q = self.by_number[4]
        prompt = q["prompt"]
        self.assertTrue(self.bank.decide(prompt.replace("option", "opton"), q["choices"]).indices)
        self.assertFalse(self.bank.decide(prompt.replace("IPv4", "IPv6"), q["choices"]).indices)
        self.assertFalse(self.bank.decide(prompt.replace("shows", "does not show"), q["choices"]).indices)
        self.assertNotEqual(normalise("VLAN 2"), normalise("VLAN 20"))
        self.assertTrue(self.bank.decide("Unrelated short text", []).review)

    def test_images_are_metadata_while_missing_keys_and_controls_are_flagged(self):
        q = self.by_number[4]
        for flags in (["image"], ["exhibit"], ["image", "exhibit"]):
            self.assertTrue(self.bank.decide(q["prompt"], q["choices"], flags).indices)
        for text in ("Launch the PT-Activity.", "Open the Packet Tracer activity."):
            hit = self.bank.decide(text + " " + q["prompt"], q["choices"])
            self.assertIn("pt_activity", hit.review)
        self.assertTrue(self.bank.decide(self.by_number[10]["prompt"], []).review)
        self.assertFalse(self.bank.decide(self.by_number[1]["prompt"], [], ["image"]).indices)

    def test_all_exhibits_with_repeated_generic_caption(self):
        checked = set()
        for q in self.bank.questions:
            if q["has_image"] and q["choices"]:
                options = q["choices"][2:] + q["choices"][:2]
                decision = self.bank.decide("Refer to the exhibit.", options, ["image"])
                self.assertEqual(decision.ids, (q["id"],))
                self.assertEqual(sorted(options[i] for i in decision.indices), sorted(q["answers"]))
                checked.add(q["number"])
        self.assertEqual(len(checked), 41)
        mixed = self.by_number[1]["choices"][:2] + self.by_number[2]["choices"][2:]
        self.assertFalse(self.bank.decide("Refer to the exhibit.", mixed).indices)

    def test_prompt_tie_needs_choice_and_answer_overlap(self):
        a = self.by_number[1]
        b = self.by_number[5]
        # A slightly stronger prompt for A must lose to B's complete choice set.
        hit = _rank_choices([(a, 98.5), (b, 96.5)], "Refer to the exhibit.", b["choices"])
        self.assertEqual(hit.ids, (b["id"],))
        self.assertEqual([b["choices"][i] for i in hit.indices], b["answers"])
        # Both choices visible with equal evidence but different stored keys.
        conflict = {**a, "id": "other", "answers": [a["choices"][0]]}
        for pair in ([(a, 100), (conflict, 100)], [(conflict, 100), (a, 100)]):
            tied = _rank_choices(pair, a["prompt"], a["choices"])
            self.assertIn("ambiguous_choice_set", tied.review)
            self.assertEqual(tied.indices, ())

    def test_actual_duplicate_prompts_and_distractors(self):
        for a, b in ((39, 148), (48, 155), (77, 145), (117, 174)):
            q, different = self.by_number[a], self.by_number[b]
            self.assertEqual(normalise(q["prompt"]), normalise(different["prompt"]))
            decision = self.bank.decide(q["prompt"], list(reversed(different["choices"])))
            self.assertFalse(decision.review)
            if sorted(q["choices"]) == sorted(different["choices"]):
                self.assertEqual(set(decision.ids), {q["id"], different["id"]})
            else:
                self.assertEqual(decision.ids, (different["id"],))

    def test_exhibit_with_alt_text_and_omitted_prefix(self):
        q = self.by_number[64]
        hit = self.bank.decide("Refer to the exhibit. Which command will create a static route "
                               "on R2 in order to reach PC B?", q["choices"])
        self.assertEqual(hit.ids, (q["id"],))
        self.assertTrue(hit.indices)
        q = self.by_number[1]
        self.assertTrue(self.bank.decide(q["prompt"].split(". ", 1)[1], q["choices"]).indices)
        self.assertFalse(self.bank.decide(q["prompt"].replace("cafe:5", "cafe:6"), q["choices"]).indices)

    def test_real_matching_rows_in_both_orientations(self):
        for q in self.bank.questions:
            if q["type"] != MATCHING:
                continue
            for key in [q["matching_map"], *q["matching_variants"]]:
                rows = list(reversed(key))
                choices = list(dict.fromkeys(key.values())) + ["Unused"]
                hit = self.bank.decide_matching(q["prompt"], rows, [choices] * len(rows))
                self.assertEqual({rows[i]: choices[j] for i, j in hit.pairs}, key)
                if len(choices) == len(rows) + 1:
                    hit = self.bank.decide_matching(q["prompt"], choices, [rows], shared=True)
                    self.assertEqual({rows[j]: choices[i] for i, j in hit.pairs}, key)
                self.assertFalse(self.bank.decide_matching(q["prompt"], rows[:-1],
                                                           [choices] * (len(rows) - 1)).pairs)
                self.assertFalse(self.bank.decide_matching(q["prompt"], rows, [[]] * len(rows)).pairs)

    def test_inconsistent_dhcp_source_is_not_blindly_replayed(self):
        q = self.by_number[93]
        raw = dict(row.split(" | ", 1) for row in q["matching_notes"])
        self.assertIn("locate any available", q["matching_map"]["DHCPDISCOVER"])
        self.assertIn("explicit server", q["matching_map"]["DHCPREQUEST"])
        self.assertNotIn("DHCPNAK", q["matching_map"])
        hit = self.bank.decide_matching(q["prompt"], list(raw), [list(raw.values())], shared=True)
        self.assertFalse(hit.pairs)
        self.assertIn("unresolved_matching_rows", hit.review)

    def test_matching_schema_rejects_corrupt_or_missing_key(self):
        for key in ({}, {"One": "two"}, {"A": "1", "a": "2"}, {"A": " ", "B": "valid"}):
            bank = deepcopy(self.bank.data)
            q = next(q for q in bank["questions"] if q["number"] == 10)
            q["matching_map"] = key
            self.assertTrue(validation_errors(bank))

    def test_dynamic_launch_guard(self):
        base = "https://www.netacad.com/launch?"
        self.assertTrue(launch_url(base + "x=1&view=unknown"))
        self.assertEqual(view_id(base + "view=abc%2D01#hash"), "abc-01")
        self.assertIsNone(view_id(base + "view=a&view=b"))
        self.assertFalse(launch_url(base + "view="))
        self.assertFalse(launch_url("https://www.netacad.com.invalid/launch?view=1"))
        self.assertFalse(launch_url("http://netacad.com/launch?view=2"))
        self.assertFalse(launch_url("https://netacad.com/courses?view=2"))
