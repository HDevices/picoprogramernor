import unittest

import device
from pin_tester import (
    ADDRESS_TEST_PATTERNS,
    ADDRESS_PULSE_TARGETS,
    address_pulse_frequency_hz,
    address_pulse_mask,
    address_output_bit,
    address_test_values,
    compare_logic_level,
)


class AddressTestPatternTests(unittest.TestCase):
    def test_walking_one_covers_all_outputs_from_a_minus_one_to_a22(self):
        self.assertEqual(
            address_test_values(ADDRESS_TEST_PATTERNS[0]),
            tuple(1 << bit for bit in range(24)),
        )

    def test_walking_zero_clears_one_output_at_a_time(self):
        self.assertEqual(
            address_test_values(ADDRESS_TEST_PATTERNS[1]),
            tuple(0xFFFFFF ^ (1 << bit) for bit in range(24)),
        )

    def test_alternating_and_end_point_patterns(self):
        self.assertEqual(address_test_values(ADDRESS_TEST_PATTERNS[2]),
                         (0x555555, 0xAAAAAA))
        self.assertEqual(address_test_values(ADDRESS_TEST_PATTERNS[3]),
                         (0x000000, 0xFFFFFF))

    def test_unknown_pattern_is_rejected(self):
        with self.assertRaises(ValueError):
            address_test_values("not a pattern")


class OscilloscopeComparisonTests(unittest.TestCase):
    def test_output_name_matches_address_bit_order(self):
        self.assertEqual(address_output_bit("A-1"), 0)
        self.assertEqual(address_output_bit("A0"), 1)
        self.assertEqual(address_output_bit("A22"), 23)

    def test_pulse_mask_targets_one_output_or_all_outputs(self):
        self.assertEqual(
            address_pulse_mask(ADDRESS_PULSE_TARGETS[0], "A0"), 0x000002
        )
        self.assertEqual(
            address_pulse_mask(ADDRESS_PULSE_TARGETS[0], "A22"), 0x800000
        )
        self.assertEqual(
            address_pulse_mask(ADDRESS_PULSE_TARGETS[1], "A0"), 0xFFFFFF
        )

    def test_pulse_frequency_uses_two_half_periods_per_cycle(self):
        self.assertEqual(address_pulse_frequency_hz(250), 2.0)

    def test_status_parser_preserves_active_pulse_configuration(self):
        status = device.parse_status([
            "STATUS", "version=3.3", "mode=TEST", "pulse=ON",
            "pulse_base=001234", "pulse_mask=000002",
            "pulse_half_period_us=250000", "address=001236",
        ])
        self.assertEqual(status["pulse"], "ON")
        self.assertEqual(status["pulse_base"], "001234")
        self.assertEqual(status["pulse_mask"], "000002")
        self.assertEqual(status["pulse_half_period_us"], "250000")

    def test_measured_levels_are_compared_with_configurable_thresholds(self):
        self.assertEqual(compare_logic_level(True, 2.4, 1.0, 2.3), "CORRECTO")
        self.assertEqual(compare_logic_level(False, 0.8, 1.0, 2.3), "CORRECTO")
        self.assertEqual(compare_logic_level(True, 0.8, 1.0, 2.3), "DIFERENTE")
        self.assertEqual(compare_logic_level(False, 2.4, 1.0, 2.3), "DIFERENTE")
        self.assertEqual(compare_logic_level(True, 1.6, 1.0, 2.3),
                         "INDETERMINADO")


if __name__ == "__main__":
    unittest.main()
