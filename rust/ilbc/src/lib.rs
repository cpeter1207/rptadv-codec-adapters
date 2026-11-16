//! Explicit 20/30 ms iLBC contexts backed by released libilbc 2.0.2.
//! No guessed aggregate mode or automatic mid-stream mode substitution.
#![deny(unsafe_op_in_unsafe_fn)]
use rptadv_codec_contract::{Config, DecodeSpan, Descriptor, Mode, Profile, Status};
use rptadv_codec_provider::Backend;
use std::{
    ffi::c_void,
    mem::size_of,
    ptr::{self, NonNull},
};

#[link(name = "rptadv_ilbc2")]
unsafe extern "C" {
    fn WebRtcIlbcfix_version(version: *mut std::ffi::c_char);
    fn WebRtcIlbcfix_EncoderCreate(out: *mut *mut c_void) -> i16;
    fn WebRtcIlbcfix_DecoderCreate(out: *mut *mut c_void) -> i16;
    fn WebRtcIlbcfix_EncoderFree(state: *mut c_void) -> i16;
    fn WebRtcIlbcfix_DecoderFree(state: *mut c_void) -> i16;
    fn WebRtcIlbcfix_EncoderInit(state: *mut c_void, mode: i16) -> i16;
    fn WebRtcIlbcfix_DecoderInit(state: *mut c_void, mode: i16) -> i16;
    fn WebRtcIlbcfix_Encode(state: *mut c_void, pcm: *const i16, frames: i16, out: *mut i16)
    -> i16;
    fn WebRtcIlbcfix_Decode(
        state: *mut c_void,
        packet: *const i16,
        bytes: i16,
        out: *mut i16,
        speech: *mut i16,
    ) -> i16;
    fn WebRtcIlbcfix_DecodePlc(state: *mut c_void, out: *mut i16, lost_frames: i16) -> i16;
}
unsafe extern "C" {
    fn rptadv_ilbc_unit_recovered(state: *const c_void) -> std::ffi::c_int;
}
static MODES: [Mode; 2] = [
    Mode {
        struct_size: size_of::<Mode>() as u32,
        id: 30,
        bitrate_bps: 13333,
        frame_samples: 240,
        frame_bytes: 50,
    },
    Mode {
        struct_size: size_of::<Mode>() as u32,
        id: 20,
        bitrate_bps: 15200,
        frame_samples: 160,
        frame_bytes: 38,
    },
];
struct Ilbc {
    state: NonNull<c_void>,
    encoder: bool,
    mode: u32,
}
impl Ilbc {
    fn decode_units(
        &mut self,
        packet: &[u8],
        out: &mut [f32],
        mut provenance: Option<&mut [DecodeSpan]>,
    ) -> Result<(usize, usize), Status> {
        let mut span_count = 0;
        let mut offset = 0;
        let (unit, bytes) = self.unit();
        for (frame, pcm) in packet.chunks_exact(bytes).zip(out.chunks_exact_mut(unit)) {
            let mut encoded = [0i16; 25];
            for (word, source) in encoded.iter_mut().zip(frame.chunks_exact(2)) {
                *word = i16::from_ne_bytes([source[0], source[1]]);
            }
            let mut linear = [0i16; 240];
            let mut speech = 0;
            if unsafe {
                WebRtcIlbcfix_Decode(
                    self.state.as_ptr(),
                    encoded.as_ptr(),
                    bytes as i16,
                    linear.as_mut_ptr(),
                    &mut speech,
                )
            } != unit as i16
            {
                return Err(Status::Malformed);
            }
            if let Some(spans) = provenance.as_deref_mut() {
                let origin = unsafe { rptadv_ilbc_unit_recovered(self.state.as_ptr()) };
                let origin = u32::try_from(origin).map_err(|_| Status::Failed)?;
                rptadv_codec_provider::append_span(spans, &mut span_count, offset, unit, origin)?;
            }
            offset += unit;
            for (target, sample) in pcm.iter_mut().zip(linear) {
                *target = f32::from(sample) / 32768.0;
            }
        }
        Ok((offset, span_count))
    }
    fn initialize(&mut self) -> Result<(), Status> {
        let result = unsafe {
            if self.encoder {
                WebRtcIlbcfix_EncoderInit(self.state.as_ptr(), self.mode as i16)
            } else {
                WebRtcIlbcfix_DecoderInit(self.state.as_ptr(), self.mode as i16)
            }
        };
        if result != 0 {
            return Err(Status::Failed);
        }
        Ok(())
    }
}
impl Drop for Ilbc {
    fn drop(&mut self) {
        unsafe {
            if self.encoder {
                WebRtcIlbcfix_EncoderFree(self.state.as_ptr());
            } else {
                WebRtcIlbcfix_DecoderFree(self.state.as_ptr());
            }
        }
    }
}
impl Backend for Ilbc {
    const COUNT: usize = 1;
    fn profile(index: usize) -> Option<Profile> {
        (index == 0).then_some(Profile {
            struct_size: size_of::<Profile>() as u32,
            id: 11,
            sample_rate_hz: 8000,
            channels: 1,
            directions: 3,
            lookahead_frames: 0,
            maximum_frame_samples: 240,
            maximum_frame_bytes: 50,
            mode_count: 2,
            modes: MODES.as_ptr(),
        })
    }
    fn open(config: &Config, encoder: bool) -> Result<Self, Status> {
        if config.profile_id != 11 || !matches!(config.mode_id, 20 | 30) {
            return Err(Status::Unsupported);
        }
        let mut version = [0u8; 20];
        unsafe {
            WebRtcIlbcfix_version(version.as_mut_ptr().cast());
        }
        // A sanity check, not attestation: source/header/DSO identities are qualified at build/package time.
        if &version[..6] != b"2.0.2\0" {
            return Err(Status::Failed);
        }
        let mut pointer = ptr::null_mut();
        let result = unsafe {
            if encoder {
                WebRtcIlbcfix_EncoderCreate(&mut pointer)
            } else {
                WebRtcIlbcfix_DecoderCreate(&mut pointer)
            }
        };
        let state = NonNull::new(pointer).ok_or(Status::Failed)?;
        let mut context = Self {
            state,
            encoder,
            mode: config.mode_id,
        };
        if result != 0 {
            return Err(Status::Failed);
        }
        context.initialize()?;
        Ok(context)
    }
    fn unit(&self) -> (usize, usize) {
        if self.mode == 20 {
            (160, 38)
        } else {
            (240, 50)
        }
    }
    fn packet_mode(&self, _packet: &[u8]) -> u32 {
        self.mode
    }
    fn inspect(&self, packet: &[u8]) -> Result<u32, Status> {
        let (frames, bytes) = self.unit();
        if packet.len() % bytes != 0 {
            return Err(Status::Malformed);
        }
        // Preserve libilbc's native concealment of damaged complete units.
        u32::try_from(packet.len() / bytes * frames).map_err(|_| Status::Malformed)
    }
    fn encode(&mut self, pcm: &[f32], out: &mut [u8]) -> Result<usize, Status> {
        let (unit, bytes) = self.unit();
        for (frame, packet) in pcm.chunks_exact(unit).zip(out.chunks_exact_mut(bytes)) {
            let mut linear = [0i16; 240];
            for (target, sample) in linear.iter_mut().zip(frame) {
                *target = (sample.clamp(-1.0, 1.0) * 32768.0) as i16;
            }
            let mut encoded = [0i16; 25];
            if unsafe {
                WebRtcIlbcfix_Encode(
                    self.state.as_ptr(),
                    linear.as_ptr(),
                    unit as i16,
                    encoded.as_mut_ptr(),
                )
            } != bytes as i16
            {
                return Err(Status::Failed);
            }
            for (word, target) in encoded.iter().zip(packet.chunks_exact_mut(2)) {
                target.copy_from_slice(&word.to_ne_bytes());
            }
        }
        Ok(pcm.len() / unit * bytes)
    }
    fn decode(&mut self, packet: &[u8], out: &mut [f32]) -> Result<usize, Status> {
        self.decode_units(packet, out, None)
            .map(|(frames, _)| frames)
    }
    fn provenance_capacity(&self, packet: &[u8]) -> Result<usize, Status> {
        Ok(packet.len() / self.unit().1)
    }
    fn decode_provenance(
        &mut self,
        packet: &[u8],
        out: &mut [f32],
        spans: &mut [DecodeSpan],
    ) -> Result<(usize, usize), Status> {
        self.decode_units(packet, out, Some(spans))
    }
    fn reset(&mut self) -> Result<(), Status> {
        self.initialize()
    }
    fn conceal(&mut self, out: &mut [f32]) -> Result<(), Status> {
        let unit = self.unit().0;
        if out.len() % unit != 0 || out.len() > 960 {
            return Err(Status::Unsupported);
        }
        let mut linear = [0i16; 960];
        let count = unsafe {
            WebRtcIlbcfix_DecodePlc(
                self.state.as_ptr(),
                linear.as_mut_ptr(),
                (out.len() / unit) as i16,
            )
        };
        if count != out.len() as i16 {
            return Err(Status::Failed);
        }
        for (target, sample) in out.iter_mut().zip(linear) {
            *target = f32::from(sample) / 32768.0;
        }
        Ok(())
    }
}
static DESCRIPTOR: Descriptor = rptadv_codec_provider::descriptor::<Ilbc>();
/// Return the immutable explicit-mode iLBC provider table.
#[unsafe(no_mangle)]
pub extern "C" fn rptadv_codec_descriptor_v1() -> *const Descriptor {
    &DESCRIPTOR
}

#[cfg(test)]
mod tests;
