import unittest
from brs import families, study_context


class BRSTest(unittest.TestCase):
    def test_planned_only_and_future_results(self):
        record = {"protocolSection": {"identificationModule": {"nctId":"NCT00000000"},
                  "statusModule":{"resultsFirstPostDateStruct":{"date":"2025-04-10"}},
                  "outcomesModule":{"primaryOutcomes":[{"measure":"PSA50 response"}]}},
                  "resultsSection":{"outcomeMeasuresModule":{"outcomeMeasures":[{"title":"Overall Survival"}]}}}
        ctx = study_context(record,["Group"],"2025-04-09")
        self.assertEqual(ctx["results"],[])
        self.assertEqual(ctx["plans"][0]["keys"],["PSA"])
        self.assertEqual(families("Median duration of response"),["DOR"])
        self.assertEqual(families("Time to PSA progression"),[])
        self.assertEqual(families("Symptomatic skeletal events"),[])
