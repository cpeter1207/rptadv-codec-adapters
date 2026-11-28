"""Keep reconstructed G.722 peaks intact until the float playout boundary."""

import ctypes as c
import math
from itertools import pairwise

from test_g711 import Encoded
from test_native_profiles import ProviderHarness


class G722Headroom(ProviderHarness):
    def test_full_level_tone_does_not_wrap_or_flatten_in_the_decoder(self):
        frames = 320
        _, api, (encoder, decoder) = self.api("spandsp", 13, frames)
        decoded = []
        for block in range(32):
            pcm = (c.c_float * frames)(
                *(
                    0.999 * math.sin(math.tau * 997 * (block * frames + i) / 16000)
                    for i in range(frames)
                )
            )
            packet = (c.c_uint8 * 160)()
            encoded = Encoded(struct_size=c.sizeof(Encoded))
            self.assertEqual(
                api.encode(
                    encoder, pcm, frames, packet, len(packet), 0, c.byref(encoded)
                ),
                0,
            )
            self.assertEqual(encoded.encoded_bytes, len(packet))
            output = (c.c_float * frames)()
            count = c.c_size_t()
            self.assertEqual(
                api.decode(
                    decoder, packet, len(packet), output, frames, c.byref(count)
                ),
                0,
            )
            self.assertEqual(count.value, frames)
            decoded.extend(output)
        steady = decoded[2 * frames :]
        # The buggy decoder crosses almost the entire signed PCM range in one
        # sample. The tone's expected sample step is about 0.39 FS.
        self.assertLess(max(abs(b - a) for a, b in pairwise(steady)), 0.55)
        self.assertLess(min(steady), -1.0)
        self.assertGreater(max(steady), 1.0)
