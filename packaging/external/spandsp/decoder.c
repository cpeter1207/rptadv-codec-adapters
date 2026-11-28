/** @file
 * @brief Private float decoders using the released SpanDSP predictors and
 * synthesis. The private Rust caller validates packet sizes and output
 * capacity.
 */
#include <stddef.h>
#include <stdint.h>

#include "spandsp/telephony.h"

/* SpanDSP declares codec functions using the preceding telephony macros. */
#include "spandsp/g722.h"
#include "spandsp/g726.h"
#include "spandsp/lpc10.h"

/* The build changes only the upstream decoder's PCM output representation. */
int g722_decode_wide(g722_decode_state_t *state, float *pcm,
                     const uint8_t *packet, int bytes);

int g726_decode_wide(g726_state_t *state, float *pcm, const uint8_t *packet,
                     int bytes);
int lpc10_decode_wide(lpc10_decode_state_t *state, float *pcm,
                      const uint8_t *packet, int bytes);

/** Create the mono 16 kHz, 64 kbit/s decoder used for IAX G.722. */
void *rptadv_g722_decoder_create(void) {
  return g722_decode_init(NULL, 64000, 0);
}

/** Release a decoder allocated by this shared object. */
void rptadv_g722_decoder_destroy(void *state) { g722_decode_free(state); }

/** Decode bytes into twice as many float samples, retaining QMF headroom.
 * The caller supplies storage for two output frames per encoded byte.
 */
int rptadv_g722_decode_f32(void *state, float *pcm, const uint8_t *packet,
                           int bytes) {
  return g722_decode_wide(state, pcm, packet, bytes);
}

/** Create the 32 kbit/s linear G.726 decoder for LEFT or RIGHT wire packing. */
void *rptadv_g726_decoder_create(int packing) {
  return g726_init(NULL, 32000, G726_ENCODING_LINEAR, packing);
}

/** Release a decoder allocated by this shared object. */
void rptadv_g726_decoder_destroy(void *state) { g726_free(state); }

/** Decode into two float samples per byte, retaining the predictor's range. */
int rptadv_g726_decode_f32(void *state, float *pcm, const uint8_t *packet,
                           int bytes) {
  return g726_decode_wide(state, pcm, packet, bytes);
}

/** Create the LPC10 decoder with error correction enabled. */
void *rptadv_lpc10_decoder_create(void) { return lpc10_decode_init(NULL, 1); }

/** Release a decoder allocated by this shared object. */
void rptadv_lpc10_decoder_destroy(void *state) { lpc10_decode_free(state); }

/** Decode complete 7-byte frames into 180 float samples per frame. */
int rptadv_lpc10_decode_f32(void *state, float *pcm, const uint8_t *packet,
                            int bytes) {
  return lpc10_decode_wide(state, pcm, packet, bytes);
}
