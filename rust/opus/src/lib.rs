//! Mono 48 kHz Opus, dynamically backed by libopus. Encoding uses 20 ms units.
//! Received duration is inspected by libopus; packet bytes are never PCM counts.
#![deny(unsafe_op_in_unsafe_fn)]
use rptadv_codec_contract::{Config, DecodeSpan, Descriptor, Mode, Profile, Status};
use rptadv_codec_provider::{Backend, append_span};
use std::{
    ffi::{CStr, c_char, c_int, c_void},
    mem::size_of,
    ptr::NonNull,
};

#[link(name = "opus")]
unsafe extern "C" {
    fn opus_encoder_create(
        rate: c_int,
        channels: c_int,
        application: c_int,
        error: *mut c_int,
    ) -> *mut c_void;
    fn opus_decoder_create(rate: c_int, channels: c_int, error: *mut c_int) -> *mut c_void;
    fn opus_encoder_destroy(state: *mut c_void);
    fn opus_decoder_destroy(state: *mut c_void);
    fn opus_encoder_ctl(state: *mut c_void, request: c_int, ...) -> c_int;
    fn opus_decoder_ctl(state: *mut c_void, request: c_int, ...) -> c_int;
    fn opus_encode_float(
        state: *mut c_void,
        pcm: *const f32,
        frames: c_int,
        out: *mut u8,
        maximum: c_int,
    ) -> c_int;
    fn opus_decode_float(
        state: *mut c_void,
        packet: *const u8,
        bytes: c_int,
        out: *mut f32,
        maximum: c_int,
        fec: c_int,
    ) -> c_int;
    fn opus_packet_get_nb_samples(packet: *const u8, bytes: c_int, rate: c_int) -> c_int;
    fn opus_packet_parse(
        packet: *const u8,
        bytes: c_int,
        toc: *mut u8,
        frames: *mut *const u8,
        sizes: *mut i16,
        payload_offset: *mut c_int,
    ) -> c_int;
    fn opus_get_version_string() -> *const c_char;
}

const MAXIMUM_UNIT_BYTES: usize = 1275;
const MAXIMUM_UNITS: usize = 48;
const GET_FINAL_RANGE: c_int = 4031;

struct PacketUnits {
    sizes: [i16; MAXIMUM_UNITS],
    count: usize,
    payload_offset: usize,
}

impl PacketUnits {
    fn parse(packet: &[u8]) -> Result<Self, Status> {
        let bytes = c_int::try_from(packet.len()).map_err(|_| Status::Malformed)?;
        let mut sizes = [0; MAXIMUM_UNITS];
        let mut payload_offset = 0;
        // SAFETY: libopus reads one complete packet and writes at most 48 frame
        // sizes. TOC and frame pointers are optional; the sizes array is not.
        let parsed = unsafe {
            opus_packet_parse(
                packet.as_ptr(),
                bytes,
                std::ptr::null_mut(),
                std::ptr::null_mut(),
                sizes.as_mut_ptr(),
                &mut payload_offset,
            )
        };
        let count = usize::try_from(parsed).map_err(|_| Status::Malformed)?;
        if !(1..=MAXIMUM_UNITS).contains(&count) {
            return Err(Status::Malformed);
        }
        let payload_offset = usize::try_from(payload_offset).map_err(|_| Status::Malformed)?;
        Ok(Self {
            sizes,
            count,
            payload_offset,
        })
    }
}

static MODE: Mode = Mode {
    struct_size: size_of::<Mode>() as u32,
    id: 0,
    bitrate_bps: 0,
    frame_samples: 960,
    frame_bytes: 0,
};

struct Opus {
    state: NonNull<c_void>,
    encoder: bool,
    provenance: bool,
}

impl Opus {
    fn unit_origin(&self, bytes: usize, hybrid: bool) -> Result<u32, Status> {
        // libopus 1.5.2 treats each 0/1-byte unit as PLC/DTX even when the
        // containing RTP packet and the ordinary decode both succeed.
        if bytes <= 1 {
            return Ok(1);
        }
        if hybrid {
            // Invalid redundancy can reduce the CELT portion of a hybrid
            // unit to PLC. The pinned decoder sets a zero final range then.
            // Zero can also arise from the entropy ranges, so do not assert
            // either origin. A failed provenance result requires reset.
            let mut range = 0_u32;
            // SAFETY: this live decoder owns the just-decoded coding unit.
            let result = unsafe {
                opus_decoder_ctl(self.state.as_ptr(), GET_FINAL_RANGE, &mut range as *mut u32)
            };
            if result != 0 || range == 0 {
                return Err(Status::Failed);
            }
        }
        Ok(0)
    }
}

impl Drop for Opus {
    fn drop(&mut self) {
        unsafe {
            if self.encoder {
                opus_encoder_destroy(self.state.as_ptr());
            } else {
                opus_decoder_destroy(self.state.as_ptr());
            }
        }
    }
}
impl Backend for Opus {
    const COUNT: usize = 1;
    fn profile(index: usize) -> Option<Profile> {
        (index == 0).then_some(Profile {
            struct_size: size_of::<Profile>() as u32,
            id: 16,
            sample_rate_hz: 48000,
            channels: 1,
            directions: 3,
            lookahead_frames: 312,
            maximum_frame_samples: 5760,
            maximum_frame_bytes: MAXIMUM_UNIT_BYTES as u32,
            mode_count: 1,
            modes: &MODE,
        })
    }
    fn open(config: &Config, encoder: bool) -> Result<Self, Status> {
        if config.profile_id != 16 || config.mode_id != 0 {
            return Err(Status::Unsupported);
        }
        if config.packet_frames != 960 || config.max_packet_bytes > c_int::MAX as usize {
            return Err(Status::Malformed);
        }
        let mut error = 0;
        let state = unsafe {
            if encoder {
                opus_encoder_create(48000, 1, 2048, &mut error)
            } else {
                opus_decoder_create(48000, 1, &mut error)
            }
        };
        let state = NonNull::new(state).ok_or(Status::Failed)?;
        // SAFETY: libopus returns a static, nul-terminated version string.
        let provenance =
            !encoder && unsafe { CStr::from_ptr(opus_get_version_string()) } == c"libopus 1.5.2";
        let context = Self {
            state,
            encoder,
            provenance,
        };
        if error != 0 {
            return Err(Status::Failed);
        }
        // Explicitly disable DTX; local transmission/key state is not a codec side effect.
        if encoder && unsafe { opus_encoder_ctl(state.as_ptr(), 4016, 0 as c_int) } != 0 {
            return Err(Status::Failed);
        }
        Ok(context)
    }
    fn unit(&self) -> (usize, usize) {
        (960, MAXIMUM_UNIT_BYTES)
    }
    fn drain_frames(&self) -> Result<usize, Status> {
        // OPUS_GET_LOOKAHEAD is total codec preskip and its documented finite-stream
        // compensation budget, not an encoder-only buffering measurement.
        let mut frames: c_int = 0;
        if unsafe { opus_encoder_ctl(self.state.as_ptr(), 4027, &mut frames as *mut c_int) } != 0 {
            return Err(Status::Failed);
        }
        usize::try_from(frames).map_err(|_| Status::Failed)
    }
    fn inspect(&self, packet: &[u8]) -> Result<u32, Status> {
        let bytes = c_int::try_from(packet.len()).map_err(|_| Status::Malformed)?;
        let frames = unsafe { opus_packet_get_nb_samples(packet.as_ptr(), bytes, 48000) };
        if !(1..=5760).contains(&frames) {
            return Err(Status::Malformed);
        }
        Ok(frames as u32)
    }
    fn encode(&mut self, pcm: &[f32], out: &mut [u8]) -> Result<usize, Status> {
        let encoded = unsafe {
            opus_encode_float(
                self.state.as_ptr(),
                pcm.as_ptr(),
                960,
                out.as_mut_ptr(),
                MAXIMUM_UNIT_BYTES as c_int,
            )
        };
        usize::try_from(encoded).map_err(|_| Status::Failed)
    }
    fn decode(&mut self, packet: &[u8], out: &mut [f32]) -> Result<usize, Status> {
        let frames = unsafe {
            opus_decode_float(
                self.state.as_ptr(),
                packet.as_ptr(),
                packet.len() as c_int,
                out.as_mut_ptr(),
                out.len() as c_int,
                0,
            )
        };
        usize::try_from(frames).map_err(|_| Status::Malformed)
    }
    fn provenance_capacity(&self, packet: &[u8]) -> Result<usize, Status> {
        if !self.provenance {
            return Err(Status::Unsupported);
        }
        if packet.is_empty() {
            return Ok(0);
        }
        Ok(PacketUnits::parse(packet)?.count)
    }

    fn decode_provenance(
        &mut self,
        packet: &[u8],
        out: &mut [f32],
        spans: &mut [DecodeSpan],
    ) -> Result<(usize, usize), Status> {
        let units = PacketUnits::parse(packet)?;
        let sizes = &units.sizes[..units.count];
        let hybrid = matches!(packet[0] >> 3, 12..=15);
        let split = hybrid && units.count > 1 && sizes.iter().any(|&bytes| bytes > 1);
        if !split && self.decode(packet, out)? != out.len() {
            return Err(Status::Failed);
        }

        let unit_frames = out.len() / units.count;
        let mut packet_start = units.payload_offset;
        let mut count = 0;
        let mut unit = [0; MAXIMUM_UNIT_BYTES + 1];
        // A code-0 packet preserves the mode, bandwidth and coded channel
        // count. Each hybrid unit advances this same decoder exactly once.
        unit[0] = packet[0] & !3;
        for (index, &size) in sizes.iter().enumerate() {
            let bytes = usize::try_from(size).map_err(|_| Status::Failed)?;
            let start = index * unit_frames;
            if split {
                let packet_end = packet_start + bytes;
                let wire = packet.get(packet_start..packet_end).ok_or(Status::Failed)?;
                let framed = unit.get_mut(..=bytes).ok_or(Status::Failed)?;
                framed[1..].copy_from_slice(wire);
                if self.decode(framed, &mut out[start..start + unit_frames])? != unit_frames {
                    return Err(Status::Failed);
                }
                packet_start = packet_end;
            }
            let origin = self.unit_origin(bytes, hybrid)?;
            append_span(spans, &mut count, start, unit_frames, origin)?;
        }
        Ok((out.len(), count))
    }

    fn conceal(&mut self, out: &mut [f32]) -> Result<(), Status> {
        // Opus PLC uses a null packet and a duration in 2.5 ms units, <=120 ms.
        if out.len() % 120 != 0 || out.len() > 5760 {
            return Err(Status::Unsupported);
        }
        let frames = unsafe {
            opus_decode_float(
                self.state.as_ptr(),
                std::ptr::null(),
                0,
                out.as_mut_ptr(),
                out.len() as c_int,
                0,
            )
        };
        if frames != out.len() as c_int {
            return Err(Status::Failed);
        }
        Ok(())
    }
    fn reset(&mut self) -> Result<(), Status> {
        let result = unsafe {
            if self.encoder {
                opus_encoder_ctl(self.state.as_ptr(), 4028)
            } else {
                opus_decoder_ctl(self.state.as_ptr(), 4028)
            }
        };
        if result != 0 {
            return Err(Status::Failed);
        }
        Ok(())
    }
}

static DESCRIPTOR: Descriptor = rptadv_codec_provider::descriptor::<Opus>();
/// Return the immutable Opus provider table.
#[unsafe(no_mangle)]
pub extern "C" fn rptadv_codec_descriptor_v1() -> *const Descriptor {
    &DESCRIPTOR
}
