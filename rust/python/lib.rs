#[pyo3::pymodule]
mod _native {
    use govee_h6076_core as codec;
    use pyo3::exceptions::{PyRuntimeError, PyValueError};
    use pyo3::prelude::*;
    use pyo3::types::PyBytes;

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
    fn kelvin_preview(kelvin: f64) -> PyResult<(u8, u8, u8)> {
        codec::kelvin_preview(kelvin, f64::ln, f64::powf)
            .map(Into::into)
            .ok_or_else(|| PyValueError::new_err("math domain error"))
    }

    #[pyfunction]
    fn valid_brightness(percent: f64) -> bool {
        codec::valid_brightness(percent)
    }

    #[pyfunction]
    fn valid_kelvin(kelvin: f64) -> bool {
        codec::valid_kelvin(kelvin)
    }

    #[pyfunction]
    fn valid_rgb(rgb: [f64; 3]) -> bool {
        codec::valid_rgb(rgb)
    }

    fn aes(
        provider: Bound<'_, PyAny>,
    ) -> impl FnMut(&codec::Key, bool, &mut codec::Key) -> PyResult<()> {
        move |key, encrypt, block| {
            *block = provider.call1((*key, encrypt, *block))?.extract()?;
            Ok(())
        }
    }

    #[pyfunction]
    fn transform(
        key: codec::Key,
        encrypt: bool,
        mut data: Vec<u8>,
        provider: Bound<'_, PyAny>,
    ) -> PyResult<Vec<u8>> {
        codec::transform(&key, encrypt, &mut data, aes(provider))?;
        Ok(data)
    }

    #[pyclass]
    struct Session(codec::Session);

    #[pymethods]
    impl Session {
        #[new]
        fn new(encrypted: bool) -> Self {
            Self(codec::Session::new(encrypted))
        }

        fn is_ready(&self) -> bool {
            self.0.is_ready()
        }

        fn next_handshake(&self, random: [u8; 17]) -> PyResult<(codec::Frame, u32)> {
            self.0
                .next_handshake(&random)
                .ok_or_else(|| PyRuntimeError::new_err("no handshake pending"))
        }

        fn on_timeout(&mut self) {
            self.0.on_timeout();
        }

        fn encode(&self, mut data: Vec<u8>, provider: Bound<'_, PyAny>) -> PyResult<Vec<u8>> {
            if !self.0.encode(&mut data, aes(provider))? {
                return Err(PyRuntimeError::new_err("session not ready"));
            }
            Ok(data)
        }

        fn receive<'py>(
            &mut self,
            request: &[u8],
            wire: &[u8],
            provider: Bound<'py, PyAny>,
        ) -> PyResult<Option<Bound<'py, PyBytes>>> {
            let py = provider.py();
            Ok(match self.0.receive(request, wire, aes(provider))? {
                Some(codec::Reply::Handshake) => Some(PyBytes::new(py, &[])),
                Some(codec::Reply::Command(reply)) => Some(PyBytes::new(py, &reply)),
                None => None,
            })
        }
    }
}
