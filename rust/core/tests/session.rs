use govee_h6076_core::*;

const LAMP_KEY: Key = [42; 16];

fn identity(_: &Key, _: bool, _: &mut Key) -> Result<(), ()> {
    Ok(())
}

fn notification(mut frame: Frame) -> Frame {
    transform(&PRE_SHARED_KEY, true, &mut frame, identity).unwrap();
    frame
}

#[test]
fn plain_session_never_calls_aes() {
    let mut session = Session::new(false);
    let no_aes = |_: &Key, _: bool, _: &mut Key| -> Result<(), ()> { panic!() };
    assert!(session.is_ready());
    assert_eq!(session.next_handshake(&[0; 17]), None);
    let mut data = keep_alive();
    assert_eq!(session.encode(&mut data, no_aes), Ok(true));
    assert_eq!(data, keep_alive());
    assert_eq!(session.receive(&data, &power(true), no_aes), Ok(None));
    assert_eq!(
        session.receive(&data, &data, no_aes),
        Ok(Some(Reply::Command(data)))
    );
}

#[test]
fn both_handshakes_use_the_shared_key_then_switch() {
    for confirm in [false, true] {
        let mut session = Session::new(true);
        let random = [7; 17];
        let (first, ms) = session.next_handshake(&random).unwrap();
        assert_eq!((first, ms), (handshake(1, &random), 6000));
        assert_eq!(session.encode(&mut power(true), identity), Ok(false));
        let key_reply = notification(handshake(1, &[42; 17]));
        let mut corrupt = key_reply;
        corrupt[19] ^= 1;
        for bad in [&key_reply[..19], &corrupt, &notification(power(true))] {
            assert_eq!(session.receive(&first, bad, identity), Ok(None));
        }
        assert_eq!(
            session.receive(&first, &key_reply, |_, _, _| Err(1)),
            Err(1)
        );
        assert_eq!(session.next_handshake(&random), Some((first, ms)));
        assert_eq!(
            session.receive(&first, &key_reply, identity),
            Ok(Some(Reply::Handshake))
        );
        assert!(!session.is_ready());
        let (second, ms) = session.next_handshake(&random).unwrap();
        assert_eq!((second, ms), (handshake(2, &random), 1000));
        assert_eq!(session.receive(&second, &key_reply, identity), Ok(None));
        let mut wire = second;
        assert_eq!(session.encode(&mut wire, identity), Ok(true));
        assert_eq!(wire, notification(second));
        if confirm {
            assert_eq!(
                session.receive(&second, &wire, identity),
                Ok(Some(Reply::Handshake))
            );
        } else {
            session.on_timeout();
        }
        assert!(session.is_ready());
        let mut data = power(true);
        assert_eq!(
            session.encode(&mut data, |key, encrypt, _| {
                assert!(encrypt);
                assert_eq!(*key, LAMP_KEY);
                Ok::<_, ()>(())
            }),
            Ok(true)
        );
        assert_eq!(
            session.receive(&power(true), &data, identity),
            Ok(Some(Reply::Command(power(true))))
        );
    }
}

#[test]
fn late_key_cannot_revive_failed_handshake() {
    let mut session = Session::new(true);
    let (request, _) = session.next_handshake(&[0; 17]).unwrap();
    session.on_timeout();
    assert!(!session.is_ready());
    assert_eq!(session.next_handshake(&[0; 17]), None);
    assert_eq!(
        session.receive(&request, &notification(request), identity),
        Ok(None)
    );
    assert_eq!(session.encode(&mut power(true), identity), Ok(false));
}

#[test]
fn cipher_handles_whole_blocks_and_one_tail() {
    for size in [0, 1, 15, 16, 17, 20, 32, 39] {
        let mut data = vec![0; size];
        let mut calls = 0;
        transform(&LAMP_KEY, true, &mut data, |_, _, block| {
            calls += 1;
            block.fill(1);
            Ok::<_, ()>(())
        })
        .unwrap();
        assert_eq!(calls, size / 16);
        let split = 16 * calls;
        assert_eq!(data[..split], vec![1; split]);
        let mut tail = vec![0; size - split];
        transform_tail(&LAMP_KEY, &mut tail);
        assert_eq!(data[split..], tail);
    }
}

#[test]
fn strict_ranges_and_preview_match_device_packets() {
    assert!(valid_brightness(1.) && valid_brightness(100.));
    assert!(!valid_brightness(100.1) && !valid_brightness(0.));
    assert!(valid_rgb([0., 255., 1.]));
    assert!(!valid_rgb([0., -0.1, 1.]));
    assert!(!valid_kelvin(2699.) && !valid_kelvin(6501.));
    assert_eq!(kelvin_preview(0., f64::ln, f64::powf), None);
    for k in (2700..=6500).step_by(100) {
        assert!(valid_kelvin(k as f64));
        assert_eq!(
            kelvin_preview(k as f64, f64::ln, f64::powf).unwrap(),
            white(k)[9..12]
        );
    }
}
