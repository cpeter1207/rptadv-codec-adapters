/** @file
 * @brief Inject native Opus failures only into this test executable's DSO.
 * Real signal conformance and PLC use the unmodified released library.
 */
#include "rptadv_codec.h"
#include <assert.h>
#include <dlfcn.h>
#include <limits.h>
#include <opus/opus.h>
#include <stdarg.h>

static void *native;
static int fault, calls, live;

const char *opus_get_version_string(void) {
  const char *(*version)(void) = dlsym(native, "opus_get_version_string");
  return fault == 9 ? "unreviewed libopus" : version();
}

OpusEncoder *opus_encoder_create(opus_int32 rate, int channels, int application,
                                 int *error) {
  OpusEncoder *(*create)(opus_int32, int, int, int *) =
      dlsym(native, "opus_encoder_create");
  if (fault == 1) {
    ++calls;
    return NULL;
  }
  OpusEncoder *state = create(rate, channels, application, error);
  assert(state);
  ++live;
  if (fault == 2) {
    ++calls;
    *error = OPUS_INTERNAL_ERROR;
  }
  return state;
}

OpusDecoder *opus_decoder_create(opus_int32 rate, int channels, int *error) {
  OpusDecoder *(*create)(opus_int32, int, int *) =
      dlsym(native, "opus_decoder_create");
  if (fault == 1) {
    ++calls;
    return NULL;
  }
  OpusDecoder *state = create(rate, channels, error);
  assert(state);
  ++live;
  if (fault == 2) {
    ++calls;
    *error = OPUS_INTERNAL_ERROR;
  }
  return state;
}

void opus_encoder_destroy(OpusEncoder *state) {
  void (*destroy)(OpusEncoder *) = dlsym(native, "opus_encoder_destroy");
  --live;
  destroy(state);
}

void opus_decoder_destroy(OpusDecoder *state) {
  void (*destroy)(OpusDecoder *) = dlsym(native, "opus_decoder_destroy");
  --live;
  destroy(state);
}

int opus_encoder_ctl(OpusEncoder *state, int request, ...) {
  (void)state;
  int result = OPUS_OK;
  va_list arguments;
  va_start(arguments, request);
  if (request == OPUS_SET_DTX_REQUEST) {
    int enabled = va_arg(arguments, int);
    assert(enabled == 0);
    if (fault == 3)
      result = OPUS_INTERNAL_ERROR;
  } else if (request == OPUS_GET_LOOKAHEAD_REQUEST) {
    opus_int32 *value = va_arg(arguments, opus_int32 *);
    *value = fault == 5 ? -1 : 312;
    if (fault == 4)
      result = OPUS_INTERNAL_ERROR;
  } else {
    assert(request == OPUS_RESET_STATE);
    if (fault == 6)
      result = OPUS_INTERNAL_ERROR;
  }
  va_end(arguments);
  ++calls;
  return result;
}

int opus_decoder_ctl(OpusDecoder *state, int request, ...) {
  int (*control)(OpusDecoder *, int, ...) = dlsym(native, "opus_decoder_ctl");
  ++calls;
  if (request == OPUS_RESET_STATE)
    return fault == 6 ? OPUS_INTERNAL_ERROR : control(state, request);
  assert(request == OPUS_GET_FINAL_RANGE_REQUEST);
  va_list arguments;
  va_start(arguments, request);
  opus_uint32 *range = va_arg(arguments, opus_uint32 *);
  va_end(arguments);
  if (fault == 11)
    return OPUS_INTERNAL_ERROR;
  int result = control(state, request, range);
  if (fault == 7 && result == OPUS_OK)
    *range = 0;
  return result;
}

opus_int32 opus_encode_float(OpusEncoder *state, const float *pcm, int frames,
                             unsigned char *packet, opus_int32 maximum) {
  (void)state;
  (void)pcm;
  (void)frames;
  (void)packet;
  (void)maximum;
  ++calls;
  return OPUS_INTERNAL_ERROR;
}

int opus_packet_parse(const unsigned char *packet, opus_int32 length,
                      unsigned char *toc, const unsigned char *frames[48],
                      opus_int16 sizes[48], int *offset) {
  if (fault == 10)
    return 0;
  int (*parse)(const unsigned char *, opus_int32, unsigned char *,
               const unsigned char **, opus_int16 *, int *) =
      dlsym(native, "opus_packet_parse");
  return parse(packet, length, toc, frames, sizes, offset);
}

int opus_decode_float(OpusDecoder *state, const unsigned char *packet,
                      opus_int32 bytes, float *pcm, int maximum, int fec) {
  ++calls;
  if (fault == 12)
    return maximum - 1;
  if (fault >= 7) {
    int (*decode)(OpusDecoder *, const unsigned char *, opus_int32, float *,
                  int, int) = dlsym(native, "opus_decode_float");
    return decode(state, packet, bytes, pcm, maximum, fec);
  }
  return packet ? OPUS_INVALID_PACKET : maximum - 1;
}

int main(int argc, char **argv) {
  assert(argc == 2);
  native = dlopen("libopus.so.0", RTLD_NOW | RTLD_LOCAL);
  assert(native);
  void *library = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
  assert(library);
  const rptadv_codec_descriptor_v1_table *(*descriptor)(void) =
      dlsym(library, "rptadv_codec_descriptor_v1");
  assert(descriptor);
  const rptadv_codec_descriptor_v1_table *api = descriptor();
  rptadv_codec_config_v1 config = {sizeof(config), RPTADV_CODEC_OPUS_MONO, 0,
                                   960, 65503};
  void *invalid_context = NULL;
  config.packet_frames = 480;
  assert(api->open_encoder(&config, &invalid_context) ==
         RPTADV_CODEC_MALFORMED);
  config.packet_frames = 960;
  config.max_packet_bytes = (size_t)INT_MAX + 1;
  assert(api->open_encoder(&config, &invalid_context) ==
         RPTADV_CODEC_MALFORMED);
  config.max_packet_bytes = 65503;
  for (fault = 1; fault <= 5; ++fault) {
    void *context = (void *)1;
    calls = 0;
    assert(api->open_encoder(&config, &context) == RPTADV_CODEC_FAILED);
    assert(!context && live == 0 && calls > 0);
    if (fault <= 2) {
      calls = 0;
      assert(api->open_decoder(&config, &context) == RPTADV_CODEC_FAILED);
      assert(!context && live == 0 && calls > 0);
    }
  }
  fault = 0;
  void *encoder = NULL, *decoder = NULL;
  assert(api->open_encoder(&config, &encoder) == RPTADV_CODEC_COMPLETE);
  assert(api->open_decoder(&config, &decoder) == RPTADV_CODEC_COMPLETE);
  float pcm[6000] = {0};
  uint8_t packet[1275] = {0};
  uint8_t invalid_packet = 0xff;
  rptadv_codec_packet_info_v1 info = {.struct_size = sizeof(info)};
  assert(api->inspect(decoder, &invalid_packet, 1, &info) ==
         RPTADV_CODEC_MALFORMED);
  rptadv_codec_encode_result_v1 result = {.struct_size = sizeof(result)};
  calls = 0;
  assert(api->encode(encoder, pcm, 960, packet, sizeof(packet), 0, &result) ==
         RPTADV_CODEC_FAILED);
  assert(calls == 1 && !result.encoded_bytes);
  size_t frames = 123;
  calls = 0;
  assert(api->decode(decoder, packet, 1, pcm, 960, &frames) ==
         RPTADV_CODEC_MALFORMED);
  assert(calls == 1 && frames == 0);
  calls = 0;
  assert(api->conceal(decoder, 960, pcm, 960, &frames) == RPTADV_CODEC_FAILED);
  assert(calls == 1 && frames == 0);
  for (uint32_t invalid = 1; invalid <= 6000; invalid += 5999)
    assert(api->conceal(decoder, invalid, pcm, 6000, &frames) ==
           RPTADV_CODEC_UNSUPPORTED);
  fault = 6;
  calls = 0;
  assert(api->reset(encoder) == RPTADV_CODEC_FAILED);
  assert(api->reset(decoder) == RPTADV_CODEC_FAILED);
  assert(calls == 2);

  /* A successful native hybrid decode with uncertain origin publishes nothing.
   * Its poisoned context needs an acknowledged reset before more PCM. */
  const uint8_t hybrid[] = {0x78, 0, 0};
  rptadv_codec_decode_span_v1 span = {0};
  rptadv_codec_decode_result_v1 decoded = {.struct_size = sizeof(decoded)};
  fault = 8;
  assert(api->reset(decoder) == RPTADV_CODEC_COMPLETE);
  calls = 0;
  const uint8_t malformed[] = {0x02, 0xFF};
  assert(api->decode_with_provenance(decoder, malformed, sizeof(malformed), pcm,
                                     960, &span, 1,
                                     &decoded) == RPTADV_CODEC_MALFORMED);
  assert(api->decode_with_provenance(decoder, hybrid, sizeof(hybrid), NULL, 0,
                                     NULL, 0,
                                     &decoded) == RPTADV_CODEC_OUTPUT_FULL);
  assert(calls == 0 && decoded.frames == 0 && decoded.span_count == 0);
  assert(decoded.required_pcm_capacity == 960 &&
         decoded.required_span_capacity == 1);
  fault = 7;
  calls = 0;
  assert(api->decode_with_provenance(decoder, hybrid, sizeof(hybrid), pcm, 960,
                                     &span, 1,
                                     &decoded) == RPTADV_CODEC_FAILED);
  assert(calls == 2 && decoded.frames == 0 && decoded.span_count == 0);
  fault = 8;
  calls = 0;
  assert(api->decode_with_provenance(decoder, hybrid, sizeof(hybrid), pcm, 960,
                                     &span, 1,
                                     &decoded) == RPTADV_CODEC_FAILED);
  assert(calls == 0);
  assert(api->reset(decoder) == RPTADV_CODEC_COMPLETE);
  assert(api->decode_with_provenance(decoder, hybrid, sizeof(hybrid), pcm, 960,
                                     &span, 1,
                                     &decoded) == RPTADV_CODEC_COMPLETE);
  assert(calls == 3 && decoded.frames == 960 && decoded.span_count == 1);
  assert(span.offset_frames == 0 && span.frame_count == 960 &&
         span.origin == 0);

  fault = 10;
  assert(api->reset(decoder) == RPTADV_CODEC_COMPLETE);
  calls = 0;
  assert(api->decode_with_provenance(decoder, hybrid, sizeof(hybrid), pcm, 960,
                                     &span, 1,
                                     &decoded) == RPTADV_CODEC_MALFORMED);
  assert(calls == 0 && decoded.frames == 0 && decoded.span_count == 0);

  /* Reject a failed final-range query and short native results from both
   * a whole-packet decode and a split aggregated hybrid packet. */
  for (fault = 11; fault <= 12; ++fault) {
    assert(api->reset(decoder) == RPTADV_CODEC_COMPLETE);
    assert(api->decode_with_provenance(decoder, hybrid, sizeof(hybrid), pcm,
                                       960, &span, 1,
                                       &decoded) == RPTADV_CODEC_FAILED);
    assert(decoded.frames == 0 && decoded.span_count == 0);
  }
  fault = 12;
  assert(api->reset(decoder) == RPTADV_CODEC_COMPLETE);
  const uint8_t aggregate[] = {0x79, 0, 0, 0, 0};
  rptadv_codec_decode_span_v1 aggregate_spans[2] = {0};
  assert(api->decode_with_provenance(decoder, aggregate, sizeof(aggregate), pcm,
                                     1920, aggregate_spans, 2,
                                     &decoded) == RPTADV_CODEC_FAILED);
  assert(decoded.frames == 0 && decoded.span_count == 0);

  api->destroy(encoder);
  api->destroy(decoder);
  fault = 9;
  assert(api->open_decoder(&config, &decoder) == RPTADV_CODEC_COMPLETE);
  calls = 0;
  assert(api->decode_with_provenance(decoder, NULL, 0, NULL, 0, NULL, 0,
                                     &decoded) == RPTADV_CODEC_UNSUPPORTED);
  assert(calls == 0);
  assert(api->decode(decoder, hybrid, sizeof(hybrid), pcm, 960, &frames) ==
         RPTADV_CODEC_COMPLETE);
  assert(calls == 1 && frames == 960);
  api->destroy(decoder);
  assert(live == 0);
  assert(dlclose(library) == 0);
  assert(dlclose(native) == 0);
  return 0;
}
