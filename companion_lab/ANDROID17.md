# Companion Lab v1 on Android 17

A registered SIP peer rang the Android debug app through Home Assistant. Call control used the existing Home Assistant WebSocket. Both WebRTC endpoints used a private TURN server over UDP in a network with direct media blocked. This was an Android 17 Google Play emulator (API 37.2, x86_64, 16 KiB pages), Home Assistant 2026.11.1 and an isolated SIP peer. ADB installed the debug package alongside the signed Companion Phone test.2 app. The temporary package was removed after testing and the signed APK hash was verified again.

The [original app](https://github.com/n-IA-hane/android/tree/7d43f0fb801d7e40a7a6824446a1de0b6d9046f2),
[timer fix](https://github.com/n-IA-hane/android/tree/d084c846136f114ec48e0c83a0e9119b01068464)
and [restart fix](https://github.com/n-IA-hane/android/tree/c122d09076c827b442be259a0d335156495e39e9)
were tested in that order. The [VoIP Stack adapter](https://github.com/n-IA-hane/esphome-intercom/commit/9fe0e7b20d7ba2460f9572f31353ff4332b6b6cf)
bridges the authenticated client to its assigned account.

| Inbound call | Android playback at 440 Hz | Microphone received by SIP peer at 997 Hz |
| --- | ---: | ---: |
| Initial build, 120 s ring setting | No alert | No media |
| Same build, 45 s control | 5.75 s | 6.50 s |
| Timer fix, 120 s, SIP peer hangs up | 5.75 s | 6.50 s |
| Timer fix, 120 s, Android hangs up | 29.75 s | 30.75 s |
| Repeat with updated server components | 29.75 s | 31.00 s |
| Recovery fix, 120 s, after automatic reconnection | 5.75 s | 6.75 s |

The emulator clock was 1.3 s behind the server. With a 120 s account timeout, the server capped its invitation at 90 s. The first client rejected that invitation before asking the server for details. The corrected build handled the same call without a clock adjustment.

Durations are continuous matching quarter-second windows. One sequence number was missing 121 ms into the first long Android stream, before the measured tone. The repeat had 1,644 SRTP packets in each direction and no sequence gaps. All connected calls completed BYE and 200 OK, released both TURN allocations and returned the PBX's 21 call resource counts to zero. Account identities stayed intact.

**Controls**

Persistent connection was set to Always. With local network access denied, the signed-in test app could show Incoming calls enabled while its background worker stayed offline. Granting the temporary package local network access through ADB and selecting Always started the worker. Its Bluetooth permissions stayed off. Turning incoming calls off removed the phone from the picker. Turning them on reactivated the same account. The separate demo notice appeared in Android notifications.

**Server restart**

An early subscription during Home Assistant startup returned `unknown_command`. The timer-fix build stayed unavailable after startup until incoming calls were toggled off and back on. It recovered automatically when the server finished loading before subscription.

The revised Android client repeated the early subscription on a fresh connection after a restart. It received the same error, waited once for Home Assistant to load the integration (1.857 s), then retried once on that socket. The subscription succeeded and the client received its hello response. It answered the next inbound call without manual intervention. The relay carried 363 SRTP packets in each direction without a gap.

**Resource samples**

Each row covers about 20 s on the timer-fix build with the emulator awake and the app in the background. The restart fix was tested separately. The process CPU clock advances in 10 ms ticks. Network totals cover the Android app UID.

| State | CPU time | PSS start / end, KiB | Bytes received / sent |
| --- | ---: | ---: | ---: |
| Incoming calls off | 30 ms | 232619 / 232233 | 0 / 0 |
| Incoming calls on | 20 ms | 246025 / 245728 | 63 / 133 |
| In call | 1300 ms | 246805 / 246884 | 363105 / 150009 |
| Incoming calls on | 10 ms | 245343 / 245943 | 0 / 0 |
| Incoming calls off | 30 ms | 242477 / 242365 | 62 / 133 |
| In call, repeat | 1170 ms | 240241 / 244233 | 364864 / 149059 |

No new subscriptions appeared inside the six windows. Two worker wake locks were present with incoming calls both off and on. Two additional wake locks during calls disappeared on hangup. These short observations cannot predict battery life or establish a CPU or memory cost for the switch. Physical audio, mobile networks, Bluetooth, iOS and installation through the package installer remain untested.
