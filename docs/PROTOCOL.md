# Govee H6076 Bluetooth LE protocol

The shared Rust core defines [H6076 frames and colour encoding](../rust/core/src/lib.rs)
and the [per-connection protocol](../rust/core/src/session.rs). The Python SDK exposes
[packet helpers](../src/govee_h6076/protocol.py) and handles
[Bluetooth I/O](../src/govee_h6076/light.py).

The protocol was reverse-engineered by the community, not by this project. See [Sources](#sources).

## Discovery

| Item | Value |
|---|---|
| Advertised name | `Govee_H6076_xxxx`; the last 4 hex digits are the lamp id used by the CLI |
| Channel | bit `0x40` in the low byte of the advertised manufacturer (company) id set = encrypted channel, clear = plain |

A lamp usually stops advertising while another app (for example Govee Home) is connected to it,
and it accepts only one connection at a time.

## GATT

| Role | UUID |
|---|---|
| Service | `00010203-0405-0607-0809-0a0b0c0d1910` |
| Write (without response) | `00010203-0405-0607-0809-0a0b0c0d2b11` |
| Notify (replies) | `00010203-0405-0607-0809-0a0b0c0d2b10` |

## Frames

Every command and reply is 20 bytes: up to 19 payload bytes, zero-padded, and a last byte that
is the XOR of the first 19.

```
byte  0    1    2 ... 18          19
      op   sub  payload, 0-padded  XOR(0..18)
```

## Encrypted channel

On the encrypted channel every frame is encrypted before it is written and decrypted after it
is received:

| Bytes | Cipher |
|---|---|
| 0-15 | AES-128 ECB |
| 16-19 | RC4 keystream from the same key, restarted for every frame |

Handshake, right after connecting and subscribing to notifications:

1. Send `e7 01 <17 random bytes>`, encrypted with the pre-shared key `MakingLifeSmarte`.
2. The reply, decrypted with the same key, carries the 16-byte session key in bytes 2-17.
3. Send `e7 02 <17 random bytes>` under the pre-shared key to confirm. The lamp acknowledges, but
   the session key works without waiting for that acknowledgement.
4. Every later frame, both ways, uses the session key.

Create a fresh `Session` for each connection. For each request, pass its original plaintext
and each notification to `receive`. Only a 20-byte reply with a valid checksum and matching
first two bytes completes the exchange. Ignore other notifications without restarting the
timer. If the timer expires, call `on_timeout`. The first handshake step fails after 6 s
without a key. The second step allows 1 s for confirmation before proceeding with that key.

On the encrypted channel, plain frames are ignored and the lamp drops the link after about 10 s.
On the plain channel there is no handshake and frames go out unencrypted.

## Commands

| Command | Frame (before the XOR byte) | Reply |
|---|---|---|
| Power on / off | `33 01 01` / `33 01 00` | `33 01 …` |
| Power query (also a keep-alive) | `aa 01` | `aa 01 <1 on, 0 off>` |
| Brightness | `33 04 <1-100>` (percent; 0 is not off, use power) | `33 04 …` |
| Colour, all 7 segments | `33 05 15 01 R G B 00 00 00 00 00 7f 00` | `33 05 …` |
| White | `33 05 15 01 ff ff ff <K hi> <K lo> <preview R G B> 7f 00` | `33 05 …` |

- Bytes 12-13 of the colour and white frames are a little-endian segment mask. `7f 00` selects
  all seven segments; `govee-h6076` always sends that.
- White takes 2700-6500 K in 100 K steps. The lamp renders its own white; the preview RGB is the
  approximate black-body colour that the vendor app stores (Tanner Helland's fit).

## Acknowledgements

A reply with a valid XOR byte and the same first two bytes as the command acknowledges it. Lamps retransmit
replies, so `govee-h6076` ignores repeats within one request and discards leftovers before the
next request. A delayed duplicate can still match a later command with the same prefix.

An acknowledgement confirms that the lamp received the command, not what it now shows. The power
query is the only state the lamp reports here; it does not report brightness or colour.

## Sources

`govee-h6076` re-implements the protocol from these sources. Each is MIT licensed.

| Source | Used for |
|---|---|
| [Kalisen/argb-controller](https://github.com/Kalisen/argb-controller), `docs/phase2-govee-ble.md` | H6076 handshake and frames, test vectors |
| [teh-hippo/ha-govee-led-ble](https://github.com/teh-hippo/ha-govee-led-ble) | H6076 profile: Kelvin range, white frame layout |
| [Brady Woods, govee-ble-local](https://github.com/Brady-Woods/govee-ble-local) | The encrypted channel |
| Tanner Helland's black-body colour fit | The white preview colour |
