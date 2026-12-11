import unittest
from unittest.mock import Mock, patch

import record_test as engine


class ModelFallbackTests(unittest.TestCase):
    def test_broken_cuda_reaches_cpu(self):
        model = Mock()
        with patch.object(engine, "pick_compute_and_device", return_value=("cuda", "int8")), \
             patch.object(engine, "WhisperModel", side_effect=[RuntimeError("CUDA failed"),
                                                              RuntimeError("CUDA failed"), model]) as load:
            actual, device = engine.load_model()
            self.assertIs(actual, model)
            self.assertEqual(device, "cpu")
            self.assertEqual(load.call_args.kwargs["compute_type"], "int8")


if __name__ == "__main__":
    unittest.main()
