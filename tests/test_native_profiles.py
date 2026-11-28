"""Real library comparisons plus pinned ASL wire fixtures, without hardware."""

import ctypes as c
import json
import math
import os
import unittest
from itertools import pairwise
from pathlib import Path

from test_g711 import Config, Descriptor, Encoded, Packet, ProfileInfo

DIRECTORY = Path(
    os.environ.get(
        "RPTADV_CODEC_DIR", Path(__file__).resolve().parents[1] / "target/debug"
    )
)

PROFILES = [
    ("g711", 1, 160, 1, 0, 0),
    ("g711", 2, 160, 1, 0, 0),
    ("gsm", 3, 160, 160, 0, 0),
    ("ffmpeg", 4, 240, 240, 6300, 60),
    ("spandsp", 5, 160, 2, 0, 0),
    ("dialogic", 6, 160, 2, 0, 0),
    ("pcm", 7, 160, 1, 0, 0),
    ("spandsp", 8, 180, 180, 0, 540),
    ("bcg729", 9, 80, 80, 0, 40),
    ("speex", 10, 160, 160, 0, 40),
    ("ilbc", 11, 240, 240, 30, 0),
    ("ilbc", 11, 160, 160, 20, 0),
    ("spandsp", 12, 160, 2, 0, 0),
    ("spandsp", 13, 320, 2, 0, 0),
    ("pcm", 14, 320, 1, 0, 0),
    ("speex", 15, 320, 320, 0, 143),
    ("opus", 16, 960, 960, 0, 312),
]


class ProviderHarness(unittest.TestCase):
    def api(self, backend, profile, frames, mode=0):
        library = c.CDLL(str(DIRECTORY / f"librptadv_codec_{backend}.so"))
        library.rptadv_codec_descriptor_v1.restype = c.POINTER(Descriptor)
        api = library.rptadv_codec_descriptor_v1().contents
        handles = []
        config = Config(c.sizeof(Config), profile, mode, frames, 65503)
        for open_context in (api.open_encoder, api.open_decoder):
            handle = c.c_void_p()
            self.assertEqual(open_context(c.byref(config), c.byref(handle)), 0)
            self.addCleanup(api.destroy, handle)
            handles.append(handle)
        return library, api, handles


class NativeProfiles(ProviderHarness):
    def test_integer_encoder_pcm_saturates_without_wrapping(self):
        extremes = (-1.4, -1.01, -1.0, -0.3, 0.0, 0.3, 1.0, 1.01, 1.4)
        for backend, profile, frames, _, mode, _ in PROFILES:
            if backend == "opus":
                continue  # Opus accepts float PCM directly.
            with self.subTest(profile=profile, mode=mode):
                _, api, (raw_encoder, _) = self.api(backend, profile, frames, mode)
                _, _, (bounded_encoder, _) = self.api(backend, profile, frames, mode)
                samples = [extremes[i % len(extremes)] for i in range(frames)]
                encoded = []
                for encoder, pcm in (
                    (raw_encoder, samples),
                    (bounded_encoder, [min(1.0, max(-1.0, x)) for x in samples]),
                ):
                    packet = (c.c_uint8 * 4096)()
                    result = Encoded(struct_size=c.sizeof(Encoded))
                    self.assertEqual(
                        api.encode(
                            encoder,
                            (c.c_float * frames)(*pcm),
                            frames,
                            packet,
                            len(packet),
                            0,
                            c.byref(result),
                        ),
                        0,
                    )
                    self.assertEqual(result.consumed_frames, frames)
                    self.assertGreater(result.encoded_bytes, 0)
                    encoded.append(bytes(packet[: result.encoded_bytes]))
                self.assertEqual(*encoded)

    def test_loud_decoded_tones_keep_their_polarity_across_packets(self):
        for backend, profile, frames, _, mode, _ in PROFILES:
            rate = {13: 16000, 14: 16000, 15: 16000, 16: 48000}.get(profile, 8000)
            for hz in (431, 941):
                with self.subTest(profile=profile, mode=mode, tone_hz=hz):
                    _, api, (encoder, decoder) = self.api(
                        backend, profile, frames, mode
                    )
                    phase_step = math.tau * hz / rate
                    decoded = []
                    for block in range(80):
                        pcm = (c.c_float * frames)(
                            *(
                                0.999 * math.sin(phase_step * (block * frames + i))
                                for i in range(frames)
                            )
                        )
                        packet = (c.c_uint8 * 4096)()
                        encoded = Encoded(struct_size=c.sizeof(Encoded))
                        self.assertEqual(
                            api.encode(
                                encoder,
                                pcm,
                                frames,
                                packet,
                                len(packet),
                                0,
                                c.byref(encoded),
                            ),
                            0,
                        )
                        self.assertGreater(encoded.encoded_bytes, 0)
                        out = (c.c_float * frames)()
                        count = c.c_size_t()
                        self.assertEqual(
                            api.decode(
                                decoder,
                                packet,
                                encoded.encoded_bytes,
                                out,
                                frames,
                                c.byref(count),
                            ),
                            0,
                        )
                        self.assertEqual(count.value, frames)
                        decoded.extend(out)
                    steady = decoded[2 * frames :]
                    self.assertTrue(all(math.isfinite(value) for value in steady))
                    self.assertGreater(max(steady), 0.1)
                    self.assertLess(min(steady), -0.1)
                    # A signed-wrap impulse crosses most of full scale in one
                    # sample, incompatible with these continuous test tones.
                    self.assertLess(max(abs(b - a) for a, b in pairwise(steady)), 1.65)

    def test_profile_tables_and_invalid_configuration(self):
        """Every advertised profile describes a real, resettable directional pair."""
        found = set()
        for backend, profile, frames, _, mode, delay in PROFILES:
            with self.subTest(profile=profile, mode=mode):
                _, api, handles = self.api(backend, profile, frames, mode)
                entries = []
                for index in range(api.profile_count()):
                    info = ProfileInfo(struct_size=c.sizeof(ProfileInfo))
                    self.assertEqual(api.profile_at(index, c.byref(info)), 0)
                    self.assertEqual((info.channels, info.directions), (1, 3))
                    self.assertIn(info.sample_rate_hz, (8000, 16000, 48000))
                    self.assertGreater(info.mode_count, 0)
                    self.assertTrue(info.modes)
                    entries.append(info.id)
                    found.add(info.id)
                    if info.id == profile:
                        self.assertEqual(info.lookahead_frames, delay)
                        self.assertIn(
                            mode, [info.modes[i].id for i in range(info.mode_count)]
                        )
                self.assertIn(profile, entries)
                info = ProfileInfo(struct_size=c.sizeof(ProfileInfo))
                self.assertEqual(api.profile_at(api.profile_count(), c.byref(info)), 4)
                info.struct_size = 4
                self.assertEqual(api.profile_at(0, c.byref(info)), 3)
                self.assertEqual(api.profile_at(0, None), 3)
                for handle in handles:
                    self.assertEqual(api.reset(handle), 0)
                for open_context in (api.open_encoder, api.open_decoder):
                    for wrong_profile, wrong_mode in [(999, mode), (profile, 999)]:
                        config = Config(
                            c.sizeof(Config), wrong_profile, wrong_mode, frames, 65503
                        )
                        handle = c.c_void_p(123)
                        self.assertEqual(
                            open_context(c.byref(config), c.byref(handle)), 4
                        )
                        self.assertFalse(handle.value)
        self.assertEqual(found, set(range(1, 17)))

    def test_finite_profiles_cover_real_source_and_drain_legal_tail_packets(self):
        for backend, profile, frames, unit, mode, delay in PROFILES:
            for length in {1, max(1, unit - 1), unit, frames + 1}:
                with self.subTest(profile=profile, mode=mode, length=length):
                    _, api, (encoder, decoder) = self.api(
                        backend, profile, frames, mode
                    )
                    samples = (c.c_float * length)(
                        *(0.2 * math.sin(i * 0.13) for i in range(length))
                    )
                    consumed = covered = wire = 0
                    for _ in range(32):
                        remaining = length - consumed
                        result = Encoded(struct_size=c.sizeof(Encoded))
                        packet = (c.c_uint8 * 65503)()
                        status = api.encode(
                            encoder,
                            c.cast(
                                c.byref(samples, consumed * c.sizeof(c.c_float)),
                                c.POINTER(c.c_float),
                            ),
                            remaining,
                            packet,
                            len(packet),
                            int(remaining == 0),
                            c.byref(result),
                        )
                        self.assertIn(status, (0, 1))
                        consumed += result.consumed_frames
                        if result.encoded_bytes == 0:
                            if status == 0:
                                break
                            continue
                        self.assertEqual(result.source_start_frames, covered)
                        covered += result.source_frames
                        wire += result.packet_frames
                        info = Packet(struct_size=c.sizeof(Packet))
                        self.assertEqual(
                            api.inspect(
                                decoder, packet, result.encoded_bytes, c.byref(info)
                            ),
                            0,
                        )
                        self.assertEqual(info.frames, result.packet_frames)
                        pcm = (c.c_float * info.frames)()
                        count = c.c_size_t()
                        self.assertEqual(
                            api.decode(
                                decoder,
                                packet,
                                result.encoded_bytes,
                                pcm,
                                len(pcm),
                                c.byref(count),
                            ),
                            0,
                        )
                        self.assertEqual(count.value, info.frames)
                    else:
                        self.fail("finite encoder did not finish")
                    self.assertEqual((consumed, covered), (length, length))
                    self.assertEqual(wire, math.ceil((length + delay) / unit) * unit)

    def test_malformed_opus_is_input_error_not_provider_failure(self):
        _, api, (_, decoder) = self.api("opus", 16, 960)
        # Valid duration header, truncated VBR size field: libopus rejects the
        # packet body instead of concealing it implicitly.
        packet = (c.c_uint8 * 2)(0x02, 0xFF)
        info = Packet(struct_size=c.sizeof(Packet))
        self.assertEqual(api.inspect(decoder, packet, 2, c.byref(info)), 0)
        self.assertEqual(info.frames, 960)
        pcm = (c.c_float * 960)()
        count = c.c_size_t()
        self.assertEqual(api.decode(decoder, packet, 2, pcm, 960, c.byref(count)), 3)
        self.assertEqual(count.value, 0)
        self.assertEqual(api.conceal(decoder, 960, pcm, 960, c.byref(count)), 0)
        self.assertEqual(count.value, 960)

    def test_native_plc_precedes_shared_ring_fallback(self):
        for backend, profile, frames, mode in [
            ("opus", 16, 960, 0),
            ("speex", 10, 160, 0),
            ("speex", 15, 320, 0),
            ("ilbc", 11, 160, 20),
            ("ilbc", 11, 240, 30),
            ("bcg729", 9, 80, 0),
            ("g711", 1, 160, 0),
        ]:
            with self.subTest(backend=backend, profile=profile, mode=mode):
                _, api, (encoder, decoder) = self.api(backend, profile, frames, mode)
                self.assertGreaterEqual(api.struct_size, c.sizeof(Descriptor))
                pcm = (c.c_float * frames)(
                    *(0.2 * math.sin(i * 0.13) for i in range(frames))
                )
                packet = (c.c_uint8 * 4000)()
                result = Encoded(struct_size=c.sizeof(Encoded))
                count = c.c_size_t()
                output = (c.c_float * frames)()
                for _ in range(4):
                    self.assertEqual(
                        api.encode(
                            encoder,
                            pcm,
                            frames,
                            packet,
                            len(packet),
                            0,
                            c.byref(result),
                        ),
                        0,
                    )
                    self.assertEqual(
                        api.decode(
                            decoder,
                            packet,
                            result.encoded_bytes,
                            output,
                            frames,
                            c.byref(count),
                        ),
                        0,
                    )
                output[:] = [0.75] * frames
                self.assertEqual(
                    api.conceal(decoder, frames, output, frames - 1, c.byref(count)), 2
                )
                self.assertEqual(count.value, frames)
                self.assertEqual(list(output), [0.75] * frames)
                status = api.conceal(decoder, frames, output, frames, c.byref(count))
                if backend == "g711":
                    self.assertEqual((status, count.value), (4, 0))
                    self.assertEqual(list(output), [0.75] * frames)
                else:
                    self.assertEqual((status, count.value), (0, frames))
                    self.assertTrue(all(-1.0 <= x <= 1.0 for x in output))
                    self.assertNotEqual(list(output), [0.75] * frames)
                    self.assertGreater(max(abs(x) for x in output), 0.00001)

    def test_profile_released_peer_fixtures(self):
        fixtures = json.loads(
            (Path(__file__).parent / "fixtures/asl_frames.json").read_text()
        )
        for fixture in fixtures:
            if fixture["backend"] == "gsm":
                continue
            with self.subTest(profile=fixture["profile"]):
                library, api, (encoder, decoder) = self.api(
                    fixture["backend"], fixture["profile"], fixture["frames"]
                )
                packet = bytes.fromhex(fixture["encoded_hex"])
                encoded = (c.c_uint8 * len(packet)).from_buffer_copy(packet)
                info = Packet(struct_size=c.sizeof(Packet))
                self.assertEqual(
                    api.inspect(decoder, encoded, len(packet), c.byref(info)), 0
                )
                self.assertEqual(info.frames, fixture["frames"])
                self.assertTrue(library)
                decoded = (c.c_float * fixture["frames"])()
                count = c.c_size_t()
                self.assertEqual(
                    api.decode(
                        decoder,
                        encoded,
                        len(packet),
                        decoded,
                        len(decoded),
                        c.byref(count),
                    ),
                    0,
                )
                output = (c.c_uint8 * 4096)()
                result = Encoded(struct_size=c.sizeof(Encoded))
                self.assertEqual(
                    api.encode(
                        encoder,
                        decoded,
                        len(decoded),
                        output,
                        len(output),
                        0,
                        c.byref(result),
                    ),
                    0,
                )
                self.assertEqual(result.packet_frames, fixture["frames"])
                self.assertGreater(result.encoded_bytes, 0)
                self.assertEqual(
                    api.inspect(decoder, output, result.encoded_bytes, c.byref(info)), 0
                )
                self.assertEqual(info.frames, fixture["frames"])

    def test_profile_dialogic_exact_asterisk_arithmetic(self):
        library, api, (encoder, decoder) = self.api("dialogic", 6, 2)
        packet = (c.c_uint8 * 1)(0x42)
        pcm = (c.c_float * 2)()
        count = c.c_size_t()
        self.assertEqual(api.decode(decoder, packet, 1, pcm, 2, c.byref(count)), 0)
        self.assertEqual(list(pcm), [288 / 32768, 480 / 32768])
        output = (c.c_uint8 * 1)()
        result = Encoded(struct_size=c.sizeof(Encoded))
        self.assertEqual(api.encode(encoder, pcm, 2, output, 1, 0, c.byref(result)), 0)
        self.assertEqual(bytes(output), b"\x42")
        self.assertTrue(library)

    def test_profile_g729_units_and_sid(self):
        library, api, (encoder, decoder) = self.api("bcg729", 9, 80)
        pcm = (c.c_float * 80)()
        packet = (c.c_uint8 * 10)()
        result = Encoded(struct_size=c.sizeof(Encoded))
        self.assertEqual(
            api.encode(encoder, pcm, 80, packet, 10, 0, c.byref(result)), 0
        )
        self.assertEqual((result.encoded_bytes, result.packet_frames), (10, 80))
        info = Packet(struct_size=c.sizeof(Packet))
        for length, expected in [(10, 80), (2, 80), (0, 0)]:
            self.assertEqual(api.inspect(decoder, packet, length, c.byref(info)), 0)
            self.assertEqual(info.frames, expected)
        self.assertEqual(api.inspect(decoder, packet, 9, c.byref(info)), 3)
        count = c.c_size_t()
        for length in [2, 10, 12]:
            payload = (c.c_uint8 * length)()
            frames = math.ceil(length / 10) * 80
            decoded = (c.c_float * frames)()
            self.assertEqual(
                api.decode(decoder, payload, length, decoded, frames, c.byref(count)),
                0,
            )
            self.assertEqual(count.value, frames)
            self.assertTrue(all(math.isfinite(sample) for sample in decoded))
        self.assertTrue(library)

    def test_profile_ilbc_explicit_modes(self):
        for mode, frames, size in [(20, 160, 38), (30, 240, 50)]:
            with self.subTest(mode=mode):
                library, api, (encoder, decoder) = self.api("ilbc", 11, frames, mode)
                pcm = (c.c_float * frames)()
                packet = (c.c_uint8 * size)()
                result = Encoded(struct_size=c.sizeof(Encoded))
                self.assertEqual(
                    api.encode(encoder, pcm, frames, packet, size, 0, c.byref(result)),
                    0,
                )
                self.assertEqual(
                    (result.encoded_bytes, result.packet_frames), (size, frames)
                )
                info = Packet(struct_size=c.sizeof(Packet))
                self.assertEqual(
                    api.inspect(decoder, packet, size - 1, c.byref(info)), 3
                )
                self.assertEqual(api.inspect(decoder, packet, size, c.byref(info)), 0)
                self.assertEqual((info.frames, info.mode), (frames, mode))
                count = c.c_size_t()
                self.assertEqual(
                    api.decode(decoder, packet, size, pcm, frames, c.byref(count)), 0
                )
                self.assertTrue(library)

    def test_ilbc_native_concealment_remains_enabled(self):
        for mode, frames, size, index, shift, mask, invalid in [
            (20, 160, 38, 2, 2, 3, [0]),
            (30, 240, 50, 5, 5, 7, [0, 6, 7]),
        ]:
            with self.subTest(mode=mode):
                _, api, (encoder, decoder) = self.api("ilbc", 11, frames, mode)
                pcm = (c.c_float * frames)()
                packet = (c.c_uint8 * size)()
                result = Encoded(struct_size=c.sizeof(Encoded))
                self.assertEqual(
                    api.encode(encoder, pcm, frames, packet, size, 0, c.byref(result)),
                    0,
                )
                bad_frames = []
                for start in invalid:
                    damaged = bytearray(packet)
                    damaged[index] = (damaged[index] & ~(mask << shift)) | (
                        start << shift
                    )
                    bad_frames.append(damaged)
                damaged = bytearray(packet)
                damaged[-1] |= 1
                bad_frames.append(damaged)
                for damaged in bad_frames:
                    for payload in (damaged, bytes(packet) + damaged):
                        encoded = (c.c_uint8 * len(payload)).from_buffer_copy(payload)
                        info = Packet(struct_size=c.sizeof(Packet))
                        self.assertEqual(
                            api.inspect(decoder, encoded, len(payload), c.byref(info)),
                            0,
                        )
                        self.assertEqual(info.frames, len(payload) // size * frames)
                        output = (c.c_float * (frames * 2))(*([0.75] * (frames * 2)))
                        count = c.c_size_t(999)
                        self.assertEqual(
                            api.decode(
                                decoder,
                                encoded,
                                len(payload),
                                output,
                                len(output),
                                c.byref(count),
                            ),
                            0,
                        )
                        self.assertEqual(count.value, len(payload) // size * frames)
                        self.assertTrue(
                            all(-1.0 <= x <= 1.0 for x in output[: count.value])
                        )

    def test_profile_gsm_peer_fixture(self):
        # Asterisk 20.21.0 codecs/ex_gsm.h (GPL-2.0, Digium 2008), not WAV49.
        fixture = bytes.fromhex(
            "daa6ac2da3500049249249245040492492372452004924924724508046e36db8dc"
        )
        library, api, (encoder, decoder) = self.api("gsm", 3, 160)
        encoded = (c.c_uint8 * len(fixture)).from_buffer_copy(fixture)
        info = Packet(struct_size=c.sizeof(Packet))
        self.assertEqual(api.inspect(decoder, encoded, 33, c.byref(info)), 0)
        self.assertEqual(info.frames, 160)
        self.assertEqual(api.inspect(decoder, encoded, 32, c.byref(info)), 3)
        reference = c.CDLL("libgsm.so.1")
        reference.gsm_create.restype = c.c_void_p
        reference.gsm_decode.argtypes = [c.c_void_p, c.c_void_p, c.c_void_p]
        reference.gsm_destroy.argtypes = [c.c_void_p]
        state = reference.gsm_create()
        self.addCleanup(reference.gsm_destroy, state)
        expected = (c.c_int16 * 160)()
        self.assertEqual(reference.gsm_decode(state, encoded, expected), 0)
        decoded = (c.c_float * 160)()
        count = c.c_size_t()
        self.assertEqual(
            api.decode(decoder, encoded, 33, decoded, 160, c.byref(count)), 0
        )
        self.assertEqual(list(decoded), [sample / 32768 for sample in expected])
        output = (c.c_uint8 * 33)()
        result = Encoded(struct_size=c.sizeof(Encoded))
        self.assertEqual(
            api.encode(encoder, decoded, 160, output, 33, 0, c.byref(result)), 0
        )
        self.assertEqual((result.encoded_bytes, result.packet_frames), (33, 160))
        self.assertEqual(output[0] >> 4, 0xD)
        self.assertTrue(library)

    def test_profile_opus_received_duration(self):
        library, api, (_, decoder) = self.api("opus", 16, 960)
        reference = c.CDLL("libopus.so.0")
        reference.opus_encoder_create.restype = c.c_void_p
        reference.opus_encode_float.argtypes = [
            c.c_void_p,
            c.c_void_p,
            c.c_int,
            c.c_void_p,
            c.c_int32,
        ]
        reference.opus_encoder_destroy.argtypes = [c.c_void_p]
        error = c.c_int()
        encoder = reference.opus_encoder_create(48000, 1, 2048, c.byref(error))
        self.assertEqual(error.value, 0)
        self.addCleanup(reference.opus_encoder_destroy, encoder)
        pcm = (c.c_float * 2880)()
        packet = (c.c_uint8 * 4000)()
        length = reference.opus_encode_float(encoder, pcm, 2880, packet, 4000)
        self.assertGreater(length, 0)
        info = Packet(struct_size=c.sizeof(Packet))
        self.assertEqual(api.inspect(decoder, packet, length, c.byref(info)), 0)
        self.assertEqual(info.frames, 2880)
        decoded = (c.c_float * 2880)()
        count = c.c_size_t()
        self.assertEqual(
            api.decode(decoder, packet, length, decoded, 2879, c.byref(count)), 2
        )
        self.assertEqual(count.value, 2880)
        self.assertEqual(
            api.decode(decoder, packet, length, decoded, 2880, c.byref(count)), 0
        )
        self.assertEqual(count.value, 2880)
        self.assertTrue(library)


class DecodeSpan(c.Structure):
    """Caller-owned codec-unit origin, independent of sample amplitude."""

    _fields_ = [
        ("offset_frames", c.c_uint32),
        ("frame_count", c.c_uint32),
        ("origin", c.c_uint32),
    ]


class DecodeResult(c.Structure):
    """Sized, bounded result with independent PCM and metadata requirements."""

    _fields_ = [
        ("struct_size", c.c_uint32),
        ("reserved", c.c_uint32),
        ("frames", c.c_size_t),
        ("span_count", c.c_size_t),
        ("required_pcm_capacity", c.c_size_t),
        ("required_span_capacity", c.c_size_t),
    ]


Provenance = c.CFUNCTYPE(
    c.c_int32,
    c.c_void_p,
    c.c_void_p,
    c.c_size_t,
    c.c_void_p,
    c.c_size_t,
    c.c_void_p,
    c.c_size_t,
    c.POINTER(DecodeResult),
)


class ProvenanceDescriptor(c.Structure):
    """Append-only extension; the existing Descriptor remains an old consumer."""

    _fields_ = Descriptor._fields_ + [("decode_with_provenance", Provenance)]


class NativeProvenance(ProviderHarness):
    def provenance_api(self, backend, profile, frames, mode=0):
        library, old, handles = self.api(backend, profile, frames, mode)
        self.assertGreaterEqual(old.struct_size, c.sizeof(ProvenanceDescriptor))
        library.rptadv_codec_descriptor_v1.restype = c.POINTER(ProvenanceDescriptor)
        api = library.rptadv_codec_descriptor_v1().contents
        self.assertTrue(api.decode_with_provenance)
        return library, api, handles

    def test_provenance_support_probe_is_explicit_for_each_profile(self):
        supported = {1, 2, 3, 5, 7, 11, 12, 13, 14, 16}
        for backend, profile, frames, _, mode, _ in PROFILES:
            with self.subTest(profile=profile, mode=mode):
                _, api, (_, decoder) = self.provenance_api(
                    backend, profile, frames, mode
                )
                result = DecodeResult(struct_size=c.sizeof(DecodeResult))
                self.assertEqual(
                    api.decode_with_provenance(
                        decoder, None, 0, None, 0, None, 0, c.byref(result)
                    ),
                    0 if profile in supported else 4,
                )
                self.assertEqual(
                    (
                        result.frames,
                        result.span_count,
                        result.required_pcm_capacity,
                        result.required_span_capacity,
                        result.reserved,
                    ),
                    (0, 0, 0, 0, 0),
                )

    def test_audited_single_span_providers_publish_packet_decoded_pcm(self):
        for backend, profile, frames, _, mode, _ in PROFILES:
            if profile not in {1, 2, 3, 5, 7, 12, 13, 14}:
                continue
            with self.subTest(profile=profile):
                _, provenance, (encoder, decoder) = self.provenance_api(
                    backend, profile, frames, mode
                )
                _, api, (_, ordinary_decoder) = self.api(backend, profile, frames, mode)
                packet = (c.c_uint8 * 4096)()
                source = (c.c_float * frames)(
                    *(0.6 * math.sin(i * 0.071) for i in range(frames))
                )
                encoded = Encoded(struct_size=c.sizeof(Encoded))
                self.assertEqual(
                    api.encode(
                        encoder,
                        source,
                        frames,
                        packet,
                        len(packet),
                        0,
                        c.byref(encoded),
                    ),
                    0,
                )
                self.assertGreater(encoded.encoded_bytes, 0)
                actual = (c.c_float * frames)()
                expected = (c.c_float * frames)()
                spans = (DecodeSpan * 1)()
                result = DecodeResult(struct_size=c.sizeof(DecodeResult))
                self.assertEqual(
                    provenance.decode_with_provenance(
                        decoder,
                        packet,
                        encoded.encoded_bytes,
                        actual,
                        frames,
                        spans,
                        1,
                        c.byref(result),
                    ),
                    0,
                )
                self.assertEqual((result.frames, result.span_count), (frames, 1))
                span = spans[0]
                self.assertEqual(
                    (span.offset_frames, span.frame_count, span.origin), (0, frames, 0)
                )
                count = c.c_size_t()
                self.assertEqual(
                    api.decode(
                        ordinary_decoder,
                        packet,
                        encoded.encoded_bytes,
                        expected,
                        frames,
                        c.byref(count),
                    ),
                    0,
                )
                self.assertEqual(count.value, frames)
                self.assertEqual(list(actual), list(expected))

    def test_opus_provenance_matches_whole_native_decode(self):
        # dependencies/codecs.json pins Xiph.Org Opus 1.5.2. Require that
        # backend for this characterization, including the short-unit behavior.
        native = c.CDLL("libopus.so.0")
        native.opus_get_version_string.restype = c.c_char_p
        self.assertEqual(native.opus_get_version_string(), b"libopus 1.5.2")
        pointer, integer = c.c_void_p, c.c_int
        native.opus_encoder_create.argtypes = [integer, integer, integer, pointer]
        native.opus_encoder_create.restype = pointer
        native.opus_decoder_create.argtypes = [integer, integer, pointer]
        native.opus_decoder_create.restype = pointer
        native.opus_encoder_destroy.argtypes = [pointer]
        native.opus_decoder_destroy.argtypes = [pointer]
        native.opus_encoder_ctl.argtypes = [pointer, integer]
        native.opus_encode_float.argtypes = [
            pointer,
            pointer,
            integer,
            pointer,
            integer,
        ]
        native.opus_decode_float.argtypes = [
            pointer,
            pointer,
            integer,
            pointer,
            integer,
            integer,
        ]
        frames = 960
        for channels, application, bandwidth, bitrate, configs in [
            (1, 2051, 1105, 48000, range(16, 32)),
            (1, 2048, 1103, 20000, range(12)),
            (1, 2048, 1105, 36000, range(12, 16)),
            (2, 2051, 1105, 64000, range(16, 32)),
        ]:
            with self.subTest(channels=channels, configs=configs):
                _, api, (_, decoder) = self.provenance_api("opus", 16, frames)
                err = integer()
                encoder = native.opus_encoder_create(
                    48000, channels, application, c.byref(err)
                )
                self.assertEqual(err.value, 0)
                self.addCleanup(native.opus_encoder_destroy, encoder)
                reference = native.opus_decoder_create(48000, 1, c.byref(err))
                self.assertEqual(err.value, 0)
                self.addCleanup(native.opus_decoder_destroy, reference)
                for request, value in [(4008, bandwidth), (4002, bitrate), (4016, 0)]:
                    self.assertEqual(
                        native.opus_encoder_ctl(encoder, request, value), 0
                    )
                wire = (c.c_uint8 * 1276)()
                for block in range(7):
                    samples = (c.c_float * (frames * channels))(
                        *(
                            0.1 * math.sin((block * frames + i // channels) * 0.038)
                            + 0.04 * math.sin(i * (0.189 + 0.01 * (i % channels)))
                            for i in range(frames * channels)
                        )
                    )
                    length = native.opus_encode_float(
                        encoder, samples, frames, wire, len(wire)
                    )
                    self.assertGreater(length, 2)
                toc, unit = wire[0], bytes(wire[1:length])
                self.assertEqual(toc & 3, 0)
                self.assertIn(toc >> 3, configs)
                self.assertLess(len(unit), 252)
                for packet, origins in [
                    (bytes([toc]) + unit, [0]),
                    (bytes([toc | 2, 0]) + unit, [1, 0]),
                    (
                        bytes([toc | 3, 0x83, len(unit), 1]) + unit + b"\xff" + unit,
                        [0, 1, 0],
                    ),
                    (bytes([toc | 2, 0, 0xFF]), [1, 1]),
                    (bytes([toc | 3, 6]) + unit * 6, [0] * 6),
                    (bytes([toc]) + unit, [0]),
                ]:
                    wire = (c.c_uint8 * len(packet)).from_buffer_copy(packet)
                    count = frames * len(origins)
                    pcm, expected = (c.c_float * count)(), (c.c_float * count)()
                    spans = (DecodeSpan * len(origins))()
                    result = DecodeResult(struct_size=c.sizeof(DecodeResult))
                    self.assertEqual(
                        api.decode_with_provenance(
                            decoder, wire, len(wire), None, 0, None, 0, c.byref(result)
                        ),
                        2,
                    )
                    self.assertEqual((result.frames, result.span_count), (0, 0))
                    self.assertEqual(
                        (result.required_pcm_capacity, result.required_span_capacity),
                        (count, len(origins)),
                    )
                    self.assertEqual(
                        api.decode_with_provenance(
                            decoder,
                            wire,
                            len(wire),
                            pcm,
                            count,
                            spans,
                            len(spans),
                            c.byref(result),
                        ),
                        0,
                    )
                    self.assertEqual(
                        native.opus_decode_float(
                            reference, wire, len(wire), expected, count, 0
                        ),
                        count,
                    )
                    self.assertEqual(result.frames, count)
                    self.assertEqual(bytes(pcm), bytes(expected))
                    expanded = []
                    for span in spans[: result.span_count]:
                        self.assertEqual(span.offset_frames, len(expanded) * frames)
                        self.assertEqual(span.frame_count % frames, 0)
                        expanded.extend([span.origin] * (span.frame_count // frames))
                    self.assertEqual(expanded, origins)

    def test_ilbc_mixed_units_match_native_pcm_and_subsequent_history(self):
        native = c.CDLL("librptadv_ilbc2.so.2")
        native.WebRtcIlbcfix_DecoderCreate.argtypes = [c.POINTER(c.c_void_p)]
        native.WebRtcIlbcfix_DecoderInit.argtypes = [c.c_void_p, c.c_int16]
        native.WebRtcIlbcfix_DecoderFree.argtypes = [c.c_void_p]
        native.WebRtcIlbcfix_Decode.argtypes = [
            c.c_void_p,
            c.c_void_p,
            c.c_int16,
            c.c_void_p,
            c.POINTER(c.c_int16),
        ]
        for mode, frames, size, index, shift, mask in [
            (20, 160, 38, 2, 2, 3),
            (30, 240, 50, 5, 5, 7),
        ]:
            for mutation in ("start", "final"):
                for origins in ([0, 1], [1, 0], [0, 1, 0], [1, 1, 1], [1] * 6):
                    with self.subTest(mode=mode, mutation=mutation, origins=origins):
                        _, api, (encoder, decoder) = self.provenance_api(
                            "ilbc", 11, frames, mode
                        )
                        reference = c.c_void_p()
                        self.assertEqual(
                            native.WebRtcIlbcfix_DecoderCreate(c.byref(reference)), 0
                        )
                        self.addCleanup(native.WebRtcIlbcfix_DecoderFree, reference)
                        self.assertEqual(
                            native.WebRtcIlbcfix_DecoderInit(reference, mode), 0
                        )
                        speech = (c.c_float * frames)(
                            *(0.2 * math.sin(i * 0.17) for i in range(frames))
                        )
                        good = (c.c_uint8 * size)()
                        encoded = Encoded(struct_size=c.sizeof(Encoded))
                        self.assertEqual(
                            api.encode(
                                encoder, speech, frames, good, size, 0, c.byref(encoded)
                            ),
                            0,
                        )
                        bad = bytearray(good)
                        if mutation == "start":
                            bad[index] &= ~(mask << shift)
                        else:
                            bad[-1] |= 1
                        units = [
                            bytes(good) if origin == 0 else bytes(bad)
                            for origin in origins
                        ]
                        pcm = (c.c_float * (len(units) * frames))()
                        spans = (DecodeSpan * len(units))()
                        result = DecodeResult(struct_size=c.sizeof(DecodeResult))
                        payload = b"".join(units)
                        packet = (c.c_uint8 * len(payload)).from_buffer_copy(payload)
                        # Both preflight failures must leave the reference state equivalent.
                        for pcm_capacity, span_capacity in [
                            (len(pcm) - 1, len(spans)),
                            (len(pcm), len(spans) - 1),
                        ]:
                            self.assertEqual(
                                api.decode_with_provenance(
                                    decoder,
                                    packet,
                                    len(packet),
                                    pcm,
                                    pcm_capacity,
                                    spans,
                                    span_capacity,
                                    c.byref(result),
                                ),
                                2,
                            )
                            self.assertEqual((result.frames, result.span_count), (0, 0))
                            self.assertEqual(
                                (
                                    result.required_pcm_capacity,
                                    result.required_span_capacity,
                                ),
                                (len(pcm), len(units)),
                            )
                        # Then ordinary valid speech and silence characterize post-recovery history.
                        silence = (c.c_float * frames)()
                        quiet = (c.c_uint8 * size)()
                        self.assertEqual(
                            api.encode(
                                encoder,
                                silence,
                                frames,
                                quiet,
                                size,
                                0,
                                c.byref(encoded),
                            ),
                            0,
                        )
                        for sequence, expected_origins in [
                            (units, origins),
                            ([bytes(good)], [0]),
                            ([bytes(quiet)], [0]),
                        ]:
                            payload = b"".join(sequence)
                            packet = (c.c_uint8 * len(payload)).from_buffer_copy(
                                payload
                            )
                            self.assertEqual(
                                api.decode_with_provenance(
                                    decoder,
                                    packet,
                                    len(packet),
                                    pcm,
                                    len(pcm),
                                    spans,
                                    len(spans),
                                    c.byref(result),
                                ),
                                0,
                            )
                            expanded = []
                            for span in spans[: result.span_count]:
                                self.assertEqual(
                                    span.offset_frames, len(expanded) * frames
                                )
                                self.assertEqual(span.frame_count % frames, 0)
                                expanded.extend(
                                    [span.origin] * (span.frame_count // frames)
                                )
                            self.assertEqual(expanded, expected_origins)
                            expected = []
                            for unit in sequence:
                                wire = (c.c_int16 * (size // 2)).from_buffer_copy(unit)
                                linear = (c.c_int16 * frames)()
                                speech_type = c.c_int16()
                                self.assertEqual(
                                    native.WebRtcIlbcfix_Decode(
                                        reference,
                                        wire,
                                        size,
                                        linear,
                                        c.byref(speech_type),
                                    ),
                                    frames,
                                )
                                expected.extend(x / 32768.0 for x in linear)
                            self.assertEqual(result.frames, len(expected))
                            self.assertEqual(list(pcm[: result.frames]), expected)

    def test_provenance_pointer_record_and_count_validation_is_preflight(self):
        _, api, (encoder, decoder) = self.provenance_api("g711", 1, 160)
        packet = (c.c_uint8 * 160)(*([255] * 160))
        pcm = (c.c_float * 160)(*([0.75] * 160))
        spans = (DecodeSpan * 1)()
        for context, wire, size, output, capacity, metadata, metadata_capacity in [
            (None, packet, 160, pcm, 160, spans, 1),
            (c.c_void_p(1), packet, 160, pcm, 160, spans, 1),
            (encoder, packet, 160, pcm, 160, spans, 1),
            (decoder, None, 160, pcm, 160, spans, 1),
            (decoder, packet, 65504, pcm, 160, spans, 1),
            (decoder, packet, 160, None, 160, spans, 1),
            (decoder, packet, 160, c.c_void_p(1), 160, spans, 1),
            (decoder, packet, 160, pcm, 2**63, spans, 1),
            (decoder, packet, 160, pcm, 160, None, 1),
            (decoder, packet, 160, pcm, 160, c.c_void_p(1), 1),
            (decoder, packet, 160, pcm, 160, spans, 2**63),
        ]:
            result = DecodeResult(struct_size=c.sizeof(DecodeResult))
            self.assertEqual(
                api.decode_with_provenance(
                    context,
                    wire,
                    size,
                    output,
                    capacity,
                    metadata,
                    metadata_capacity,
                    c.byref(result),
                ),
                3,
            )
            self.assertEqual((result.frames, result.span_count), (0, 0))
            self.assertEqual(list(pcm), [0.75] * 160)
        for result in [
            None,
            c.pointer(DecodeResult(struct_size=4)),
            c.pointer(DecodeResult(struct_size=c.sizeof(DecodeResult), reserved=1)),
            c.cast(c.c_void_p(1), c.POINTER(DecodeResult)),
        ]:
            self.assertEqual(
                api.decode_with_provenance(
                    decoder, packet, 160, pcm, 160, spans, 1, result
                ),
                3,
            )
        result = DecodeResult(struct_size=c.sizeof(DecodeResult))
        self.assertEqual(
            api.decode_with_provenance(
                decoder, packet, 160, pcm, 160, spans, 1, c.byref(result)
            ),
            0,
        )
        self.assertEqual((result.frames, result.span_count), (160, 1))
        self.assertEqual(
            (spans[0].offset_frames, spans[0].frame_count, spans[0].origin), (0, 160, 0)
        )
