# The Blue Connect Bluetooth protocol

What this project knows about talking to the sensor. It comes from community
reverse engineering (see [Sources](#sources)) and from watching one unit. The
manufacturer has published nothing, so treat every detail as "works on the
unit I have".

## Generations

| Generation | Bluetooth name | How a reading is obtained | Supported here |
|---|---|---|---|
| Blueriiot Blue Connect | `B20` + serial | Connect, write a command, wait for a notification | Yes, tested on one unit |
| Zodiac Blue Connect, 2026 models | `BC3-` + serial | Broadcasts its latest reading; a reading on demand needs an access code | No |

The sources report that some `B20` units want an access code and a different
command byte (`0x02`) before they measure. The unit this was tested on needs
neither. If `read` fails on every attempt with the sensor in good range, that
difference is the first thing to suspect.

## Taking a reading

| | Characteristic | Handle on the tested unit |
|---|---|---|
| Command | `f3300002-f0a2-9b06-0c59-1bc4763b5c00` | `0x0012` |
| Notify | `f3300003-f0a2-9b06-0c59-1bc4763b5c00` | `0x0014`, configuration descriptor `0x0015` |

1. Connect.
2. Turn notifications on: write `01 00` to the notify characteristic's client configuration descriptor.
3. Start a measurement: write `01` to the command characteristic.
4. Wait. Between 10 and 40 seconds later the sensor sends one 12-byte notification.
5. Disconnect.

The poller looks the handles up by UUID once at start-up, and falls back to
the ones above if that connection fails. It does the lookup separately from
measuring because on a weak link the extra traffic costs readings.

With `gatttool` by hand:

```
gatttool -b 00:A0:50:12:34:56 -I
> connect
> char-write-req 0x0015 0100
> char-write-req 0x0012 01
Notification handle = 0x0014 value: 33 58 0c 8d 07 cd 0b 37 82 11 0e 22
```

## The measurement frame

Little-endian, 12 bytes. Older firmware is reported to send 11 bytes with a
`0x23` marker; the decoder accepts both, but only the 12-byte form has been
seen here.

| Bytes | Meaning | Conversion |
|---|---|---|
| 0 | Marker, `0x33` | |
| 1-2 | Water temperature | raw / 100 = °C |
| 3-4 | pH | (2048 - raw) / 232 + 7 |
| 5-6 | ORP | raw / 4 = mV |
| 7-8 | Conductivity | 0 means no reading |
| 9-10 | Battery | millivolts |
| 11 | Unknown | |

Worked example, `33 58 0c 8d 07 cd 0b 37 82 11 0e 22`:

| Bytes | Raw value | Result |
|---|---|---|
| `58 0c` | 3160 | 31.60 °C |
| `8d 07` | 1933 | pH 7.50 |
| `cd 0b` | 3021 | 755.25 mV |
| `37 82` | 33335 | 31.8 µS/cm |
| `11 0e` | 3601 | 3601 mV, shown as 84% |

Notes on the numbers:

- **pH and ORP** use the community's formulas. They have not been compared against the vendor's app, which may apply a calibration of its own.
- **Battery percentage** is a straight line from 3400 mV (0%) to 3640 mV (100%). Treat it as a rough guide.
- **Conductivity** is converted as 1,000,000 / raw × 1.0615 µS/cm, again from community code. The tested unit reports values far too low for pool water, so it probably has no salt probe. The dashboard does not show it.
- **There is no chlorine value.** ORP is the usual stand-in for sanitiser strength.

## Things that bite

- **One connection at a time.** While the vendor's phone app is connected, the poller cannot connect, and the other way round.
- **Linux drops weak connections quickly.** BlueZ's default link supervision timeout is 0.42 seconds; the sensor asks for 10. The poller writes `1000` (units of 10 ms) to `/sys/kernel/debug/bluetooth/hci0/supervision_timeout`, which needs root and debugfs.
- **Do not leave the connection idle.** In one manual session where the connection sat unused for a while before the command was written, no reading came back. Writing straight after connecting has always worked.
- **Range is short.** The antenna is at the waterline. On a Raspberry Pi 3 B+, readings were reliable at about -80 dBm and failed at -95 dBm.
- **Nothing is authenticated or encrypted** on this generation. Anyone in range can take a reading, and a device imitating the sensor's address could supply false ones.
- **The sensor holds identifiers you should keep to yourself.** Other characteristics expose its serial number and a code that looks like its radio-network pairing code. The poller never reads them. If you explore the device, do not post those values.

## Sources

- [Adrien40/ha-blue-connect-local](https://github.com/Adrien40/ha-blue-connect-local)
- [nledenyi/blueconnect-ble](https://github.com/nledenyi/blueconnect-ble)
- Home Assistant community: [Blue Connect pool measurements](https://community.home-assistant.io/t/blue-connect-pool-measurements/118901)
- Home Assistant community: [Zodiac 2026 version Blue Connect](https://community.home-assistant.io/t/zodiac-2026-version-blue-connect-pool-water-quality-monitor/1015005)
