# Verifying the Companion Lab

The reference implementation runs as a custom integration on stock Home Assistant.
Use an isolated Python 3.14 environment from this directory. Running from the
Core repository root would import the adjacent Core checkout.

```sh
python3.14 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-lab.txt
python -m pytest -q
```

## What the tests exercise

| Scenario | Expected result |
| --- | --- |
| Ordinary notification before and after a call | Same Home Assistant notification channel, same content, no call left open. |
| Different user, same user on a second handset, stale invitation | Control and caller lookup denied. |
| Device disabled, registration rotated, explicit unsubscribe | No new offers. Withdraw the existing invitation. |
| Reload Mobile App | Retain the same authorized subscription and restore the phone without touching the app. |
| Two sockets overlap | Only the same login can take over. A late close on the original socket cannot withdraw the replacement. |
| Enrolled phone is asleep | Queue one synthetic wake, verify the login on reconnect and reject late or revoked invitations. |
| Socket lost during ringing | Resume on the same login within 15 seconds, keeping the previous deadline. |
| Socket lost while connecting | Cancel work, release the peer and retire the reference. |
| Mobile clock 1.3 seconds slow or 10 seconds fast | Check live remaining time with HA. Never add time to a 90-second ring or discard a live eight-second call based on the phone clock. |
| Manual answer before WebRTC is ready | No adoption yet. Reject premature readiness. |
| Two clients become ready together | One active session, one answered-elsewhere result. Only the winner hears its own test signal. |
| Call cancelled during a stalled answer | The provider is released once. No media starts. |
| Provider fails or a user declines | A new invitation works immediately. A delayed command cannot affect it. |
| Software shutdown | Expire outstanding invitations and detach subscriptions. |
| Unsupported protocol or unsupported capability | No takeover of existing mobile app behavior. |

The audio test creates two actual aiortc peers through the HA WebSocket test
client. They offer different tones to the demo provider. It decodes the echo
and compares the frequency against the winning participant. The clients stand
in for mobile devices. No physical phone is needed for this test.

## Registration and delivery checks

We ran 39 Companion Lab checks and eight PBX checks on each of Home Assistant
2026.11.1, 2026.12.2 and the [Core development revision](https://github.com/home-assistant/core/commit/a92a7a3f08653b1262b854cb13d3a587447e3408).
All passed. We created a mobile registration with HA's HTTP API, reloaded its config entry twice and
rang it through the original socket after each reload. A separate test kept
two sockets open for the same login. Only the replacement could control the
invitation. A second login for the same user could not take over.

The [eight PBX checks](https://github.com/n-IA-hane/esphome-intercom/blob/99b4c11a41020517f37c4401edc4d221d919cfa8/tools/companion_lab/qualification.py)
include two pending mobile answers with a SIP or mobile winner. The standalone
demo separately exercises two simultaneous WebRTC ready requests.

We passed a synthetic wake snapshot from a disconnected installation to both
offline payload builders. They produced the same six fields after decoding
the string values in the Android message. The client had to authenticate on
the matching registration before it could obtain the caller.

The updated Android branch passed 253 JVM tests and the Swift controller
passed 20 portable tests on Linux. We checked a phone clock ten seconds fast
with an eight-second invitation in those tests. The Android emulator clock
was left unchanged in the [call and reconnect trials](ANDROID17.md).

## Initial lab results

On December 15, 2026 the lab passed 26 checks on Home Assistant 2026.11.1
and 2026.12.2, including the authenticated WebSocket, the shared message
schema and the two-client WebRTC echo test. The additional six PBX scenarios
passed on both versions. All 32 also passed on the [Core development revision](https://github.com/home-assistant/core/commit/a92a7a3f08653b1262b854cb13d3a587447e3408) used for this fork with the demo and provider dependencies installed. On the mixed account we let the SIP peer win,
then the browser, then one of the two Companion clients. In each case there
was one committed participant and all per-call resources were released.

The Android lab passed 243 focused JVM tests.
The Swift suite passed 15 portable tests on Linux. We tested the two offline
push builders with 13 Node checks. Neither exercise sends a notification
through Google or Apple.

## Cross-project tests

The [Android](https://github.com/n-IA-hane/android/blob/lab/companion-calls/docs/companion-calls.md),
[Swift](https://github.com/n-IA-hane/iOS/tree/lab/companion-calls/companion_lab) and
[relay](https://github.com/n-IA-hane/mobile-apps-fcm-push/tree/lab/companion-calls/companion_lab)
experiments consume the same JSON examples from [vectors.json](protocol/vectors.json).
Changes to the wire format should start with a failing vector.
The [VoIP Stack tests](https://github.com/n-IA-hane/esphome-intercom/tree/dev/tools/companion_lab)
exercise that provider's own decision when a browser or SIP phone answers first.

The shared fixtures run offline. A separate [Google delivery test](ANDROID17-FCM.md)
covered Doze on Android 17. Tests on a cellular network and after process
death remain open. The portable Swift suite uses a
substitute for system calls and media. Check the Apple adapters with Xcode,
the correct entitlements, a real iPhone and a registered PushKit token before
relying on them. Test a late wake after a desk phone has already answered
and cancellation before and during the first authenticated round trip.

## Removal

End any call and disable the opt-in on each phone. Remove the test configuration
and restart HA before deleting the two custom component folders. No entities,
credentials or migrations are created by the lab. If you linked a phone to a
VoIP Stack account, the account editor owns that selection and can remove it.
