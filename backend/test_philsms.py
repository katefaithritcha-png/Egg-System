import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ['AUTH_TESTING'] = '1'

import philsms  # noqa: E402


class PhilSmsTests(unittest.TestCase):
    def test_normalize_ph_mobile(self) -> None:
        self.assertEqual(philsms.normalize_ph_mobile('09171234567'), '639171234567')
        self.assertEqual(philsms.normalize_ph_mobile('+63 917 123 4567'), '639171234567')
        self.assertEqual(philsms.normalize_ph_mobile('9171234567'), '639171234567')
        self.assertIsNone(philsms.normalize_ph_mobile('021234567'))
        self.assertIsNone(philsms.normalize_ph_mobile('user@gmail.com'))

    def test_mask_ph_mobile(self) -> None:
        self.assertEqual(philsms.mask_ph_mobile('09171234567'), '+6391***4567')

    def test_send_otp_testing_mode(self) -> None:
        ok, detail = philsms.send_otp('09171234567', '123456', purpose='login')
        self.assertTrue(ok)
        self.assertEqual(detail, 'testing')


if __name__ == '__main__':
    unittest.main()
