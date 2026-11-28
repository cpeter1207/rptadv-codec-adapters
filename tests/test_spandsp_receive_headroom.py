"""Verify signed peaks at the public float decode boundary using fixed wire packets."""

import ctypes as c

from test_native_profiles import ProviderHarness


class SpanDspReceiveHeadroom(ProviderHarness):
    def check_waveform(self, profile, packet, frames, counts, expected, tolerance):
        _, api, (_, decoder) = self.api("spandsp", profile, frames)
        encoded = (c.c_uint8 * len(packet)).from_buffer_copy(packet)
        for run in range(2):
            if run:
                self.assertEqual(api.reset(decoder), 0)
            waveform = []
            for _ in range(counts):
                output = (c.c_float * frames)()
                got = c.c_size_t()
                self.assertEqual(
                    api.decode(
                        decoder,
                        encoded,
                        len(packet),
                        output,
                        frames,
                        c.byref(got),
                    ),
                    0,
                )
                self.assertEqual(got.value, frames)
                waveform.extend(output)
            for index, sample in expected.items():
                self.assertAlmostEqual(
                    waveform[index], sample, delta=tolerance, msg=f"sample {index}"
                )

    def test_g726_packing_preserves_reconstructed_linear_peaks(self):
        # The fixed SpanDSP 32k linear reconstruction yields these signed samples
        # before its legacy S16 cast. Nibble order changes the predictor history.
        packet = bytes.fromhex("1234567876543210") * 10
        for profile, linear in [
            (5, {10: 1676, 24: 41008, 75: -41984, 162: 19640}),
            (12, {10: 1388, 24: 34964, 58: -36920, 162: 22472}),
        ]:
            with self.subTest(profile=profile):
                expected = {i: value / 32768 for i, value in linear.items()}
                self.check_waveform(profile, packet, 160, 2, expected, 0.0)

    def test_lpc10_preserves_positive_and_negative_synthesized_peaks(self):
        # Valid 54-bit codewords from a released encoder. Goldens are from
        # SpanDSP's float synthesis before integer conversion; tolerate normal
        # floating arithmetic and S16-compatible rounding for in-range samples.
        for wire, expected in [
            ("09ce3968cac114", {193: 0.214011, 194: 1.120691, 195: -0.318060}),
            ("014e3968ca8314", {418: -0.356456, 419: -1.133661, 420: -0.425489}),
        ]:
            with self.subTest(wire=wire):
                self.check_waveform(8, bytes.fromhex(wire), 180, 3, expected, 2 / 32768)
