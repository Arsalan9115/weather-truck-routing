from django.test import SimpleTestCase

from .services import classify_checkpoint_weather as classify


class RiskRuleTests(SimpleTestCase):
    def level(self, wind=0, rain=0, snow=0, load=20000):
        return classify(wind, wind, rain, snow, load)["risk_level"]

    def test_load_rules(self):
        self.assertEqual(self.level(wind=45, load=30000), "Severe")
        self.assertEqual(self.level(wind=45, load=30001), "No Travel")
        self.assertEqual(self.level(wind=35, load=40000), "High")
        self.assertEqual(self.level(wind=35, load=40001), "Severe")
        self.assertEqual(self.level(wind=55, load=0), "No Travel")

    def test_precipitation(self):
        self.assertEqual(self.level(rain=0.25), "High")
        self.assertEqual(self.level(snow=3.0), "Severe")
        self.assertEqual(self.level(snow=3.1), "No Travel")
