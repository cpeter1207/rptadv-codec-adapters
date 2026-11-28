cmake_minimum_required(VERSION 3.10)
project(rptadv_spandsp_decode C)
include(GNUInstallDirs)
add_library(rptadv_spandsp_decode SHARED decoder.c
  "${UPSTREAM_SOURCE_DIR}/src/bitstream.c" "${UPSTREAM_SOURCE_DIR}/src/g722.c"
  "${UPSTREAM_SOURCE_DIR}/src/g726.c" "${UPSTREAM_SOURCE_DIR}/src/lpc10_decode.c")
target_include_directories(rptadv_spandsp_decode PRIVATE "${UPSTREAM_SOURCE_DIR}/src")
# The released portable math fallback uses Autoconf's per-function HAVE flags.
target_compile_definitions(rptadv_spandsp_decode PRIVATE HAVE_MATH_H HAVE_SINF HAVE_COSF HAVE_TANF
  HAVE_ASINF HAVE_ACOSF HAVE_ATANF HAVE_ATAN2F HAVE_CEILF HAVE_FLOORF HAVE_POWF HAVE_EXPF
  HAVE_LOGF HAVE_LOG10F)
target_compile_options(rptadv_spandsp_decode PRIVATE -ffunction-sections -fdata-sections)
set_source_files_properties(decoder.c PROPERTIES COMPILE_FLAGS "-Wall -Wextra -Werror")
# Decoder state and bitstream state are private to this library.
target_link_libraries(rptadv_spandsp_decode PRIVATE spandsp m)
set_target_properties(rptadv_spandsp_decode PROPERTIES VERSION 1.0.0 SOVERSION 1
  LINK_FLAGS "-Wl,--gc-sections,--version-script=${CMAKE_CURRENT_SOURCE_DIR}/exports.map,-z,defs"
  LINK_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/exports.map")
install(TARGETS rptadv_spandsp_decode LIBRARY DESTINATION "${CMAKE_INSTALL_LIBDIR}")
