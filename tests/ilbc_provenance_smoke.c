/** @file
 * @brief Native per-unit call counts, fault fencing and allocation
 * observations. Guards apply only to these exercised operations, not general
 * audio safety.
 */
#include "rptadv_codec.h"
#include <assert.h>
#include <dlfcn.h>
#include <ilbc.h>
#include <stdlib.h>
#include <string.h>

static int guard, allocations, frees, decodes, conceals, fault;
static int16_t (*native_decode)(iLBC_decinst_t *, const int16_t *, int16_t,
                                int16_t *, int16_t *);
static int16_t (*native_conceal)(iLBC_decinst_t *, int16_t *, int16_t);
static int16_t (*native_init)(iLBC_decinst_t *, int16_t);

/* Test executable interposition, never shipped in a provider. */
extern void *__libc_malloc(size_t);
extern void *__libc_calloc(size_t, size_t);
extern void *__libc_realloc(void *, size_t);
extern void __libc_free(void *);
void *malloc(size_t size) {
  allocations += guard;
  return __libc_malloc(size);
}
void *calloc(size_t count, size_t size) {
  allocations += guard;
  return __libc_calloc(count, size);
}
void *realloc(void *pointer, size_t size) {
  allocations += guard;
  return __libc_realloc(pointer, size);
}
void free(void *pointer) {
  frees += guard;
  __libc_free(pointer);
}

int16_t WebRtcIlbcfix_Decode(iLBC_decinst_t *state, const int16_t *wire,
                             int16_t bytes, int16_t *pcm, int16_t *speech) {
  ++decodes;
  int16_t count = native_decode(state, wire, bytes, pcm, speech);
  if (fault == 1)
    return -1; /* Deliberately report Malformed after actual native advancement.
                */
  if (fault == 2)
    ((iLBC_Dec_Inst_t *)state)->prev_enh_pl = 2;
  return count;
}
int16_t WebRtcIlbcfix_DecodePlc(iLBC_decinst_t *state, int16_t *pcm,
                                int16_t units) {
  ++conceals;
  return native_conceal(state, pcm, units);
}
int16_t WebRtcIlbcfix_DecoderInit(iLBC_decinst_t *state, int16_t mode) {
  return fault == 3 ? -1 : native_init(state, mode);
}

int main(int argc, char **argv) {
  assert(argc == 2);
  void *native = dlopen("librptadv_ilbc2.so.2", RTLD_NOW | RTLD_LOCAL);
  assert(native);
  native_decode = dlsym(native, "WebRtcIlbcfix_Decode");
  native_conceal = dlsym(native, "WebRtcIlbcfix_DecodePlc");
  native_init = dlsym(native, "WebRtcIlbcfix_DecoderInit");
  assert(native_decode && native_conceal && native_init);
  void *library = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
  assert(library);
  const rptadv_codec_descriptor_v1_table *(*descriptor)(void) =
      dlsym(library, "rptadv_codec_descriptor_v1");
  assert(descriptor);
  const rptadv_codec_descriptor_v1_table *api = descriptor();
  assert(api->struct_size >= RPTADV_CODEC_DESCRIPTOR_PROVENANCE_SIZE);
  assert(api->decode_with_provenance);
  for (unsigned mode = 20; mode <= 30; mode += 10) {
    unsigned unit = mode == 20 ? 160 : 240, bytes = mode == 20 ? 38 : 50;
    rptadv_codec_config_v1 config = {sizeof(config), RPTADV_CODEC_ILBC, mode,
                                     unit, 150};
    void *encoder = NULL, *decoder = NULL;
    assert(api->open_encoder(&config, &encoder) == 0);
    assert(api->open_decoder(&config, &decoder) == 0);
    float source[240] = {0}, pcm[721];
    uint8_t wire[150];
    rptadv_codec_encode_result_v1 encoded = {.struct_size = sizeof(encoded)};
    assert(api->encode(encoder, source, unit, wire, bytes, 0, &encoded) == 0);
    memcpy(wire + bytes, wire, bytes);
    memcpy(wire + 2 * bytes, wire, bytes);
    wire[2 * bytes - 1] |= 1;
    rptadv_codec_decode_span_v1 spans[4];
    rptadv_codec_decode_result_v1 result = {.struct_size = sizeof(result)};
    decodes = conceals = allocations = frees = 0;
    guard = 1;
    assert(api->decode_with_provenance(decoder, NULL, 0, NULL, 0, NULL, 0,
                                       &result) == 0);
    for (unsigned attempt = 0; attempt < 2; ++attempt) {
      assert(api->decode_with_provenance(decoder, wire, 3 * bytes, pcm,
                                         attempt ? 3 * unit : 3 * unit - 1,
                                         spans, attempt ? 2 : 3,
                                         &result) == RPTADV_CODEC_OUTPUT_FULL);
      assert(result.frames == 0 && result.span_count == 0);
      assert(result.required_pcm_capacity == 3 * unit);
      assert(result.required_span_capacity == 3);
    }
    assert(decodes == 0 && conceals == 0);
    for (unsigned repeat = 0; repeat < 4; ++repeat) {
      pcm[3 * unit] = 7.0f;
      spans[3].origin = 99;
      assert(api->decode_with_provenance(decoder, wire, 3 * bytes, pcm,
                                         3 * unit, spans, 3, &result) == 0);
      assert(result.frames == 3 * unit && result.span_count == 3);
      assert(spans[0].origin == 0 && spans[1].origin == 1 &&
             spans[2].origin == 0);
      assert(pcm[3 * unit] == 7.0f && spans[3].origin == 99);
      assert(decodes == (int)(3 * (repeat + 1)) && conceals == 0);
    }
    assert(allocations == 0 && frees == 0);
    guard = 0;
    for (fault = 1; fault <= 2; ++fault) {
      int previous = decodes;
      assert(api->decode_with_provenance(decoder, wire, 3 * bytes, pcm,
                                         3 * unit, spans, 3,
                                         &result) == RPTADV_CODEC_FAILED);
      assert(decodes == previous + 1 && conceals == 0);
      assert(result.frames == 0 && result.span_count == 0);
      size_t count = 999;
      assert(api->decode(decoder, wire, bytes, pcm, unit, &count) ==
             RPTADV_CODEC_FAILED);
      assert(api->conceal(decoder, unit, pcm, unit, &count) ==
             RPTADV_CODEC_FAILED);
      assert(decodes == previous + 1 && conceals == 0);
      int saved_fault = fault;
      fault = 3;
      assert(api->reset(decoder) == RPTADV_CODEC_FAILED);
      assert(api->decode_with_provenance(decoder, NULL, 0, NULL, 0, NULL, 0,
                                         &result) == RPTADV_CODEC_FAILED);
      fault = 0;
      assert(api->reset(decoder) == 0);
      assert(api->decode_with_provenance(decoder, NULL, 0, NULL, 0, NULL, 0,
                                         &result) == 0);
      fault = saved_fault;
    }
    fault = 0;
    api->destroy(decoder);
    api->destroy(encoder);
  }
  dlclose(library);
  dlclose(native);
  return 0;
}
