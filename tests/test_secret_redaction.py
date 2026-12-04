import os
import unittest
from unittest.mock import patch

from parcel_pipeline import _redact_secret_text


class LinzSecretRedactionTests(unittest.TestCase):
    def test_redacts_raw_and_url_encoded_key_and_echoed_service_url(self):
        key = "sample/key+with=chars"
        with patch.dict(os.environ, {"LINZ_API_KEY": key}):
            message = _redact_secret_text(
                f"provider echoed https://data.linz.govt.nz/services;key={key}/wfs"
            )

        self.assertNotIn(key, message)
        self.assertNotIn("sample%2Fkey%2Bwith%3Dchars", message)
        self.assertIn("/services;key=[REDACTED]/wfs", message)

    def test_redacts_key_path_even_without_environment_value(self):
        with patch.dict(os.environ, {"LINZ_API_KEY": ""}):
            message = _redact_secret_text(
                "https://data.linz.govt.nz/services;key=credential123/wfs"
            )

        self.assertNotIn("credential123", message)
        self.assertIn("/services;key=[REDACTED]/wfs", message)


if __name__ == "__main__":
    unittest.main()
