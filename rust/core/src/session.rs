use crate::{Frame, Key, PRE_SHARED_KEY, clear, handshake, transform_tail, valid};

/// Apply the lamp's per-message cipher. The platform provides one in-place
/// AES-128 block operation (key, encrypt, block). Discard the buffer on error.
pub fn transform<E>(
    key: &Key,
    encrypt: bool,
    data: &mut [u8],
    mut aes: impl FnMut(&Key, bool, &mut Key) -> Result<(), E>,
) -> Result<(), E> {
    let (blocks, tail) = data.as_chunks_mut::<16>();
    for block in blocks {
        aes(key, encrypt, block)?;
    }
    transform_tail(key, tail);
    Ok(())
}

#[derive(PartialEq)]
enum Phase {
    Plain,
    RequestKey,
    Confirm,
    Active,
    Failed,
}

/// A single connection. Start a new session on every reconnect. The caller
/// serializes exchanges and supplies the original request when polling replies.
pub struct Session {
    phase: Phase,
    key: Key,
}

#[derive(Debug, PartialEq)]
pub enum Reply {
    Handshake,
    Command(Frame),
}

impl Session {
    pub fn new(encrypted: bool) -> Self {
        Self {
            phase: if encrypted {
                Phase::RequestKey
            } else {
                Phase::Plain
            },
            key: [0; 16],
        }
    }

    pub fn is_ready(&self) -> bool {
        matches!(self.phase, Phase::Plain | Phase::Active)
    }

    fn step(&self) -> Option<(u8, u32)> {
        match self.phase {
            Phase::RequestKey => Some((1, 6000)),
            Phase::Confirm => Some((2, 1000)),
            _ => None,
        }
    }

    /// The next plaintext handshake request and its timeout in milliseconds.
    pub fn next_handshake(&self, random: &[u8; 17]) -> Option<(Frame, u32)> {
        let (step, timeout) = self.step()?;
        Some((handshake(step, random), timeout))
    }

    pub fn on_timeout(&mut self) {
        match self.phase {
            Phase::RequestKey => self.phase = Phase::Failed,
            // The lamp accepts commands even if confirmation was lost.
            Phase::Confirm => self.phase = Phase::Active,
            _ => {}
        }
    }

    fn accepts(&self, request: &[u8]) -> bool {
        self.is_ready()
            || self.step().is_some_and(|(step, _)| {
                request.len() == crate::FRAME_LEN && request.starts_with(&[0xe7, step])
            })
    }

    fn key(&self) -> &Key {
        if self.phase == Phase::Active {
            &self.key
        } else {
            &PRE_SHARED_KEY
        }
    }

    /// Returns false without modifying the buffer if the session is not ready
    /// for this request. Plain connections never call the AES provider.
    pub fn encode<E>(
        &self,
        data: &mut [u8],
        aes: impl FnMut(&Key, bool, &mut Key) -> Result<(), E>,
    ) -> Result<bool, E> {
        if !self.accepts(data) {
            return Ok(false);
        }
        if self.phase != Phase::Plain {
            transform(self.key(), true, data, aes)?;
        }
        Ok(true)
    }

    /// Ignore unrelated or invalid notifications without changing the phase.
    /// Handshake replies stay inside the core so callers never handle key bytes.
    pub fn receive<E>(
        &mut self,
        request: &[u8],
        wire: &[u8],
        aes: impl FnMut(&Key, bool, &mut Key) -> Result<(), E>,
    ) -> Result<Option<Reply>, E> {
        let Ok(mut reply) = Frame::try_from(wire) else {
            return Ok(None);
        };
        if !self.accepts(request) || request.len() < 2 {
            return Ok(None);
        }
        if self.phase != Phase::Plain
            && let Err(error) = transform(self.key(), false, &mut reply, aes)
        {
            clear(&mut reply);
            return Err(error);
        }
        let result = if !valid(&reply) || reply[..2] != request[..2] {
            None
        } else {
            match self.phase {
                Phase::RequestKey => {
                    self.key.copy_from_slice(&reply[2..18]);
                    self.phase = Phase::Confirm;
                    Some(Reply::Handshake)
                }
                Phase::Confirm => {
                    self.phase = Phase::Active;
                    Some(Reply::Handshake)
                }
                Phase::Plain | Phase::Active => Some(Reply::Command(reply)),
                Phase::Failed => None,
            }
        };
        clear(&mut reply);
        Ok(result)
    }
}

impl Drop for Session {
    fn drop(&mut self) {
        clear(&mut self.key);
    }
}
