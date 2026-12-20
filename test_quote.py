import unittest
from fastapi.testclient import TestClient
from coupon.replay import _app

class QuoteTests(unittest.TestCase):
    def setUp(self): self.client = TestClient(_app())
    def test_omitted_coupon(self):
        response = self.client.post("/quote", json={"amount": 10000})
        self.assertEqual((response.status_code, response.json()), (200, {"amount": 10000}))
    def test_save10(self):
        response = self.client.post("/quote", json={"amount": 10000, "coupon": "SAVE10"})
        self.assertEqual((response.status_code, response.json()), (200, {"amount": 9000}))
