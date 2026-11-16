/** @file
 * @brief Observe one completed native unit using the pinned public 2.0.2
 * header.
 */
#include <ilbc.h>

/** Read the native unit's PLC outcome without changing decoder state. */
int rptadv_ilbc_unit_recovered(const void *state) {
  return ((const iLBC_Dec_Inst_t *)state)->prev_enh_pl;
}
