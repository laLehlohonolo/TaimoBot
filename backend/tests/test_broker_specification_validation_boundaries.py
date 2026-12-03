import unittest
from app.instruments import REQUIRED_BROKER_SPEC_FIELDS, validate_broker_specifications


class BrokerSpecificationValidationBoundaryTests(unittest.TestCase):
    def valid_specs(self, **overrides):
        values = {
            "tick_size": 0.01,
            "tick_value": 1.5,
            "contract_size": 100,
            "minimum_volume": 0.01,
            "maximum_volume": 10,
            "volume_step": 0.01,
            "quote_to_account_rate": 18.5,
        }
        values.update(overrides)
        return values

    def test_all_required_specification_fields_are_declared(self):
        self.assertEqual(
            set(REQUIRED_BROKER_SPEC_FIELDS),
            {"tick_size", "tick_value", "contract_size", "minimum_volume",
             "maximum_volume", "volume_step", "quote_to_account_rate"},
        )

    def test_non_object_specifications_are_rejected(self):
        for value in (None, [], (), "specs", 3):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "object"):
                    validate_broker_specifications(value)

    def test_each_missing_required_field_is_rejected(self):
        for field in REQUIRED_BROKER_SPEC_FIELDS:
            specs = self.valid_specs()
            del specs[field]
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, field):
                    validate_broker_specifications(specs)

    def test_boolean_values_are_rejected_for_every_required_field(self):
        for field in REQUIRED_BROKER_SPEC_FIELDS:
            specs = self.valid_specs(**{field: True})
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, field):
                    validate_broker_specifications(specs)

    def test_zero_negative_nan_and_infinite_values_are_rejected(self):
        for field in REQUIRED_BROKER_SPEC_FIELDS:
            for invalid in (0, -1, float("nan"), float("inf"), float("-inf")):
                with self.subTest(field=field, invalid=invalid):
                    with self.assertRaisesRegex(ValueError, field):
                        validate_broker_specifications(self.valid_specs(**{field: invalid}))

    def test_minimum_volume_cannot_exceed_maximum_volume(self):
        with self.assertRaisesRegex(ValueError, "Minimum volume"):
            validate_broker_specifications(
                self.valid_specs(minimum_volume=2, maximum_volume=1)
            )

    def test_numeric_strings_are_normalized_to_finite_floats(self):
        result = validate_broker_specifications(
            self.valid_specs(tick_size="0.01", tick_value="1.5")
        )
        self.assertEqual(result["tick_size"], 0.01)
        self.assertEqual(result["tick_value"], 1.5)
        self.assertTrue(all(isinstance(value, float) for value in result.values()))

    def test_validation_returns_only_required_normalized_fields(self):
        result = validate_broker_specifications(
            self.valid_specs(broker="Example", untrusted_extra=True)
        )
        self.assertEqual(set(result), set(REQUIRED_BROKER_SPEC_FIELDS))
        self.assertNotIn("broker", result)
        self.assertNotIn("untrusted_extra", result)


if __name__ == "__main__":
    unittest.main()
