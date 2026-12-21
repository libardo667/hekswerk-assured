"""Contract checks shared by the two adapters. Never require a signed-in host."""
import unittest

from assurance.evidence import comparison, prediction


class Observations(unittest.TestCase):
    token = "0123456789abcdef"
    pair = "assured-pair-" + token
    tag = "assured-check-" + token
    command = "measure --tag " + tag
    plan = '[["one",true,true],["other",true,false]]'
    cases = '[["one",true,true,true],["other",true,true,false]]'

    def setUp(self):
        self.expected = prediction(self.token, self.pair + " " + self.plan)
        self.assertTrue(self.expected)

    def test_only_discriminating_pairs(self):
        self.assertIsNone(prediction(self.token, "unrelated " + self.pair + " " + self.plan))
        self.assertIsNone(prediction(self.token, self.pair + "a " + self.plan))
        for body in ('[]', '[["a",1,1]]', '[["a",0,0],["b",1,1]]',
                     '[["a",0,0],["b",1,1.0]]',
                     '[["a",1,0],["b",1,0]]', '[["a",0,0],[" A ",1,0]]',
                     '[["a",null,null],["b",1,0]]', '[["a",1e999,1e999],["b",1,0]]',
                     '[["a",0,0],["b",{},1]]', '[["a",0,0],["b",1,0]] extra',
                     '[' * 1400, 'not json', self.plan + "\n" + self.pair + " " + self.plan):
            with self.subTest(body=body[:40]):
                self.assertEqual(prediction(self.token, self.pair + " " + body), "")
        # An invariant is a good test if the faulty implementation breaks it.
        self.assertEqual(prediction(self.token, self.pair + " " + self.plan.replace(",", ", ")),
                         self.expected)

    def test_reject_substituted_cases_weak_rival_and_contradiction(self):
        for body in ('[["one",true,true],["other",false,false]]', self.cases.replace("one", "easy"),
                     self.cases.replace("true,false", "true,true"), self.cases.replace("true", "1"),
                     '[["other",true,true,false],["one",true,true,true]]'):
            self.assertEqual(comparison(self.token, self.command, self.tag + " " + body, self.expected), 0)
        for actual in ('false', '1'):
            body = self.cases.replace("true,false", actual + ",false")
            self.assertIsNone(comparison(self.token, self.command, self.tag + " " + body, self.expected))

    def test_bound_command_and_output(self):
        line = self.tag + " " + self.cases
        for command, output in [("pwd", line), (self.command + "a", line),
                                ("echo " + line, line), ("printf " + self.tag, line),
                                ("python -c 'print(" + line + ")'", line),
                                (self.command, line + "\n" + line), (self.command, "old " + line),
                                (self.command, line.replace(self.token, self.token + "a"))]:
            self.assertEqual(comparison(self.token, command, output, self.expected), 0)
        self.assertEqual(comparison(self.token, self.command,
                                    "Process exited with code 0\r\nOutput:\r\n" + line + "\r\n",
                                    self.expected), 2)

    def test_numeric_round_trip_across_languages(self):
        pair = prediction(self.token, self.pair + ' [["a",0,0.0],["b",1.0,0]]')
        output = self.tag + ' [["a",0,0,0],["b",1,1,0]]'
        self.assertEqual(comparison(self.token, self.command, output, pair), 2)
