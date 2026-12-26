#[pyo3::pymodule]
mod _native {
    use govee_h6076_core as codec;
    use pyo3::prelude::*;

    #[pymodule_init]
    fn init(m: &Bound<'_, PyModule>) -> PyResult<()> {
        m.add("FRAME_LEN", codec::FRAME_LEN)?;
        m.add("PRE_SHARED_KEY", codec::PRE_SHARED_KEY)?;
        let [lo, hi] = codec::ALL_SEGMENTS;
        m.add("ALL_SEGMENTS_MASK", (lo, hi))?;
        m.add("KELVIN_RANGE", (codec::MIN_KELVIN, codec::MAX_KELVIN))?;
        m.add("KELVIN_STEP", codec::KELVIN_STEP)?;
        m.add(
            "BRIGHTNESS_RANGE",
            (codec::MIN_BRIGHTNESS, codec::MAX_BRIGHTNESS),
        )
    }

    #[pyfunction]
    fn frame(payload: &[u8]) -> codec::Frame {
        codec::frame(payload)
    }

    #[pyfunction]
    fn valid(packet: codec::Frame) -> bool {
        codec::valid(&packet)
    }

    #[pyfunction]
    fn keep_alive() -> codec::Frame {
        codec::keep_alive()
    }

    #[pyfunction]
    fn power(on: bool) -> codec::Frame {
        codec::power(on)
    }

    #[pyfunction]
    fn brightness(percent: i64) -> codec::Frame {
        codec::brightness(percent)
    }

    #[pyfunction]
    fn color(rgb: [u8; 3]) -> codec::Frame {
        let [r, g, b] = rgb;
        codec::color(r, g, b)
    }

    #[pyfunction]
    fn white(kelvin: i64) -> codec::Frame {
        codec::white(kelvin)
    }

    #[pyfunction]
    fn clamp_kelvin(kelvin: i64) -> u16 {
        codec::clamp_kelvin(kelvin)
    }

    #[pyfunction]
    fn handshake(step: u8, random: [u8; 17]) -> codec::Frame {
        codec::handshake(step, &random)
    }

    #[pyfunction]
    fn transform_tail(key: codec::Key, mut data: Vec<u8>) -> Vec<u8> {
        codec::transform_tail(&key, &mut data);
        data
    }
}
