"""Exercita o SciPy realmente carregado, inclusive suas bibliotecas nativas."""

import unittest
import numpy as np
from voz_local.audio import to_16k


class AudioRuntimeTests(unittest.TestCase):
    def test_microphone_resampling_loads_native_dependencies(self):
        for rate in (44100, 48000):
            with self.subTest(rate=rate):
                t = np.arange(rate, dtype=np.float32) / rate
                audio = np.sin(2 * np.pi * 1000 * t)
                result = to_16k(audio, rate)
                self.assertEqual(result.shape, (16000,))
                self.assertEqual(result.dtype, np.float32)
                self.assertTrue(np.isfinite(result).all())
                expected = np.sin(2 * np.pi * 1000 * np.arange(16000) / 16000)
                self.assertLess(float(np.max(np.abs(result[100:-100] - expected[100:-100]))), 0.01)

    def test_resampling_filters_frequencies_above_output_nyquist(self):
        rate = 48000
        audio = np.sin(2 * np.pi * 12000 * np.arange(rate) / rate)
        result = to_16k(audio, rate)
        self.assertLess(float(np.sqrt(np.mean(result[100:-100] ** 2))), 0.01)


if __name__ == '__main__':
    unittest.main()
