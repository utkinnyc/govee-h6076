#![no_std]
//! H6076 packet definitions shared by the Python SDK and embedded clients.
//! Transport, randomness and AES block operations belong to the platform.

mod session;
pub use session::{Reply, Session, transform};

pub const FRAME_LEN: usize = 20;
pub type Frame = [u8; FRAME_LEN];
pub type Key = [u8; 16];
pub const PRE_SHARED_KEY: Key = *b"MakingLifeSmarte";
pub const ALL_SEGMENTS: [u8; 2] = [0x7f, 0];
pub const MIN_KELVIN: u16 = 2700;
pub const MAX_KELVIN: u16 = 6500;
pub const KELVIN_STEP: u16 = 100;
pub const MIN_BRIGHTNESS: u8 = 1;
pub const MAX_BRIGHTNESS: u8 = 100;

pub fn valid_brightness(percent: f64) -> bool {
    (f64::from(MIN_BRIGHTNESS)..=f64::from(MAX_BRIGHTNESS)).contains(&percent)
}

pub fn valid_kelvin(kelvin: f64) -> bool {
    (f64::from(MIN_KELVIN)..=f64::from(MAX_KELVIN)).contains(&kelvin)
}

pub fn valid_rgb(rgb: [f64; 3]) -> bool {
    rgb.iter().all(|channel| (0.0..=255.0).contains(channel))
}

/// Tanner Helland's approximation for arbitrary positive temperatures.
/// Supply ln and pow from the host math library. Firmware white packets use
/// the precomputed values below and need no floating-point math library.
pub fn kelvin_preview(
    kelvin: f64,
    ln: impl Fn(f64) -> f64,
    pow: impl Fn(f64, f64) -> f64,
) -> Option<[u8; 3]> {
    if kelvin <= 0.0 {
        return None;
    }
    let t = kelvin / 100.0;
    let (r, g) = if t <= 66.0 {
        (255.0, 99.4708025861 * ln(t) - 161.1195681661)
    } else {
        (
            329.698727446 * pow(t - 60.0, -0.1332047592),
            288.1221695283 * pow(t - 60.0, -0.0755148492),
        )
    };
    let b = if t >= 66.0 {
        255.0
    } else if t <= 19.0 {
        0.0
    } else {
        138.5177312231 * ln(t - 10.0) - 305.0447927307
    };
    // Float-to-u8 casts truncate and saturate at the channel limits.
    Some([r as u8, g as u8, b as u8])
}

fn checksum(bytes: &[u8]) -> u8 {
    bytes.iter().fold(0, |acc, &byte| acc ^ byte)
}

/// Match the SDK's raw packet API, truncating input before the checksum.
pub fn frame(payload: &[u8]) -> Frame {
    let mut out = [0; FRAME_LEN];
    let n = payload.len().min(FRAME_LEN - 1);
    out[..n].copy_from_slice(&payload[..n]);
    out[FRAME_LEN - 1] = checksum(&payload[..n]);
    out
}

pub fn valid(frame: &Frame) -> bool {
    checksum(frame) == 0
}

pub fn keep_alive() -> Frame {
    frame(&[0xaa, 1])
}

pub fn power(on: bool) -> Frame {
    frame(&[0x33, 1, on.into()])
}

pub fn brightness(percent: i64) -> Frame {
    let value = percent.clamp(MIN_BRIGHTNESS.into(), MAX_BRIGHTNESS.into());
    frame(&[0x33, 4, value as u8])
}

pub fn handshake(step: u8, random: &[u8; 17]) -> Frame {
    let mut payload = [0; 19];
    payload[..2].copy_from_slice(&[0xe7, step]);
    payload[2..].copy_from_slice(random);
    frame(&payload)
}

fn all_segments(rgb: [u8; 3], kelvin: u16, preview: [u8; 3]) -> Frame {
    let mut payload = [0; 14];
    payload[..4].copy_from_slice(&[0x33, 5, 0x15, 1]);
    payload[4..7].copy_from_slice(&rgb);
    payload[7..9].copy_from_slice(&kelvin.to_be_bytes());
    payload[9..12].copy_from_slice(&preview);
    payload[12..].copy_from_slice(&ALL_SEGMENTS);
    frame(&payload)
}

pub fn color(r: u8, g: u8, b: u8) -> Frame {
    all_segments([r, g, b], 0, [0; 3])
}

pub fn clamp_kelvin(input: i64) -> u16 {
    let k = input.clamp(MIN_KELVIN.into(), MAX_KELVIN.into()) as u16;
    (k + KELVIN_STEP / 2) / KELVIN_STEP * KELVIN_STEP
}

pub fn white(input: i64) -> Frame {
    // Green and blue from the SDK's Tanner Helland preview at each supported
    // temperature. Red is always 255. Avoid floating-point math on the board.
    #[rustfmt::skip]
    const GB: [(u8, u8); 39] = [
        (166,87), (170,95), (173,102), (177,109), (180,116), (183,123),
        (186,129), (189,135), (192,140), (195,146), (198,151), (200,156),
        (203,161), (205,166), (208,170), (210,175), (213,179), (215,183),
        (217,187), (219,191), (221,195), (223,198), (226,202), (228,205),
        (229,209), (231,212), (233,215), (235,219), (237,222), (239,225),
        (241,228), (242,231), (244,234), (246,236), (247,239), (249,242),
        (251,244), (252,247), (254,250),
    ];
    let k = clamp_kelvin(input);
    let (g, b) = GB[((k - MIN_KELVIN) / KELVIN_STEP) as usize];
    all_segments([255; 3], k, [255, g, b])
}

/// Apply the H6076 legacy RC4 remainder after the platform handles whole
/// AES blocks. The lamp resets the stream on each frame. Protocol use only.
pub fn transform_tail(key: &Key, tail: &mut [u8]) {
    if tail.is_empty() {
        return;
    }
    let mut state: [u8; 256] = core::array::from_fn(|i| i as u8);
    let mut j = 0u8;
    for i in 0..256 {
        j = j.wrapping_add(state[i]).wrapping_add(key[i % key.len()]);
        state.swap(i, j as usize);
    }
    j = 0;
    let mut i = 0u8;
    for byte in tail {
        i = i.wrapping_add(1);
        j = j.wrapping_add(state[i as usize]);
        state.swap(i as usize, j as usize);
        let index = state[i as usize].wrapping_add(state[j as usize]);
        *byte ^= state[index as usize];
    }
    clear(&mut state);
}

fn clear(bytes: &mut [u8]) {
    for byte in bytes {
        // SAFETY: each byte is exclusively borrowed and valid. Keep the
        // previous firmware's explicit cleanup even in optimized builds.
        unsafe { core::ptr::write_volatile(byte, 0) };
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn packets_match_sdk() {
        assert_eq!(
            keep_alive(),
            [
                0xaa, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0xab
            ]
        );
        assert_eq!(power(false), frame(&[0x33, 1, 0]));
        assert_eq!(power(true), frame(&[0x33, 1, 1]));
        assert_eq!(
            color(255, 0, 0),
            [
                0x33, 5, 0x15, 1, 255, 0, 0, 0, 0, 0, 0, 0, 127, 0, 0, 0, 0, 0, 0, 0xa2
            ]
        );
        assert_eq!(
            white(5600),
            [
                0x33, 5, 0x15, 1, 255, 255, 255, 0x15, 0xe0, 255, 239, 225, 127, 0, 0, 0, 0, 0, 0,
                0xa6
            ]
        );
    }

    #[test]
    fn boundaries() {
        assert_eq!(clamp_kelvin(5649), 5600);
        assert_eq!(clamp_kelvin(5650), 5700);
        assert_eq!(white(i64::MIN), white(2700));
        assert_eq!(white(i64::MAX), white(6500));
        assert_eq!(brightness(-1)[2], 1);
        assert_eq!(brightness(i64::MAX)[2], 100);
        assert_eq!(frame(&[1; 24]), [1; 20]);
    }

    #[test]
    fn filler_and_checksum() {
        let mut packet = handshake(2, &[3; 17]);
        assert_eq!(packet[..2], [0xe7, 2]);
        assert_eq!(packet[2..19], [3; 17]);
        assert!(valid(&packet));
        packet[8] ^= 1;
        assert!(!valid(&packet));
    }

    #[test]
    fn tail_resets_per_packet() {
        let mut data = [0xe7, 1, 2, 3];
        transform_tail(&PRE_SHARED_KEY, &mut data);
        assert_eq!(data, [0x8f, 0xef, 0x42, 0x5c]);
        transform_tail(&PRE_SHARED_KEY, &mut data);
        assert_eq!(data, [0xe7, 1, 2, 3]);
    }
}
