# Incoming calls with FCM on Android 17

[Watch a separate recorded run](demo/README.md#an-incoming-call-with-the-screen-off) · [See the control flow](protocol/flows.md)

Four FCM wake messages reached the background client after its Home Assistant WebSocket was deliberately disconnected. In each case the app logged one wake, reopened the socket and received one authenticated invitation. Google Play services stayed connected and the Android app process stayed alive.

The lab used a private Android debug build, a Google Play emulator, Home Assistant 2026.11.1 and a registered SIP caller. Times below are milliseconds from the first captured SIP INVITE. Android notification records were sampled, so these times are approximate.

| Case | FCM received | First Android call notification | Result |
| --- | ---: | ---: | --- |
| WebSocket connected | None | 123 | Answered |
| WebSocket disconnected | 354 | 524 | Answered |
| Caller cancelled before dispatch | None | None | No alert after reconnection |
| Caller cancelled after wake, locked | 267 | 332 | Alert removed while locked |
| Disconnected, locked | 259 | 331 | Answered after unlock |
| Connected, locked | None | 110 | Answered after unlock |
| Disconnected, forced deep Doze | 297 | 440 | Answered after unlock |

The phone was still in deep idle when Android posted the Doze notification. With the screen locked, both the connected control and the Doze trial showed Android Telecom ringing at one and two seconds. The call notification offered Answer and Decline. The display stayed off. After a manual wake, the locked screen showed the incoming call text, but the test could not identify a separate Answer button until unlock. No full-screen intent was present.

Android briefly reported two records during updates after answer. The first control counted records only. Every answered call with identity measurements showed a single notification ID and key. Each answered call had one invitation and one media negotiation.

All five answered calls carried continuous 440 Hz playback for 5.75 s and a 997 Hz virtual microphone tone for 6.50 s at the SIP peer. Both WebRTC endpoints used TURN over UDP. The capture showed no SRTP sequence gaps. All allocations closed and all 21 PBX call resource counters returned to zero. Neither cancellation opened a media relay.

This checks the private build and test adapter. It does not establish physical handset behavior, cellular performance, recovery after process termination or battery life.

## Reproduction boundaries

The Android binary for these calls came from commit `4b94920bb`. The test
assertion and the single-match lookup cleanup that followed were verified
separately in software. The device measurements refer to the first build.
The [relay helper](https://github.com/n-IA-hane/mobile-apps-fcm-push/tree/lab/companion-calls/companion_lab)
built data-only HTTP v1 messages restricted to the debug package. A private
test adapter attached the consented device in memory. A separate sender
owned the Firebase credentials. The example server by itself cannot send
cloud messages.

The lab closed only the app's HA connection and restored its route before
dispatch. The sender rechecked that the original invitation was still
ringing and the phone still disconnected. The first automatic reconnect
without a wake was observed about five seconds after the SIP INVITE in the
cancel-before-dispatch case. All four Google callbacks preceded a new
authenticated subscription. The numbers include the lab's network controls.
