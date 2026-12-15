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

## Watch one call race in a test

Run this one case after installation. Two local WebRTC peers answer the same
call from the demo provider, both with the same opaque invitation ID. The
test verifies that only one peer receives audio and the other sees
`answered_elsewhere`.

```sh
python -m pytest -q checks/test_calls.py::test_two_devices_ready_together_no_sip
```

To check the case where a wake arrives after another device answered, run
the following test. A late `get` and a late `answer` both return `ended` with
`answered_elsewhere` and no caller information.
No second push is sent.

```sh
python -m pytest -q 'checks/test_wake.py::test_stale_wake_cannot_resurrect_a_call[answered_elsewhere]'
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

## What passed

With retained outcomes, all 44 server checks passed on the Core development
revision linked below. The two WebRTC peers use one shared call ID. The
loser can still retrieve `answered_elsewhere` after the winner hangs up.
The late wake checks include a new login, an uninvited sibling phone,
unsubscribe, redial, timer cleanup and shutdown.

Before adding retained outcomes, we ran 40 server checks on December 15, 2026 on Home Assistant 2026.11.1,
2026.12.2 and [Core development revision a92a7a3](https://github.com/home-assistant/core/commit/a92a7a3f08653b1262b854cb13d3a587447e3408).
The pinned environment above uses 2026.12.2. We installed its dependencies
from scratch and repeated both selected checks.

| Test surface | Result | What it establishes |
| --- | --- | --- |
| HA registration | 40 server checks per version, including reload and takeover | Reloading Mobile App twice preserved the phone. A different login for the same user could not take control. |
| [VoIP Stack](https://github.com/n-IA-hane/esphome-intercom/blob/99b4c11a41020517f37c4401edc4d221d919cfa8/tools/companion_lab/qualification.py) | 8 provider checks | Browser, SIP or mobile can win. The other participants release their resources. |
| [Android](https://github.com/n-IA-hane/android/blob/lab/companion-calls/docs/companion-calls.md) | 242 selected JVM tests on the recorded build | Protocol handling, local push, call controls and WebRTC lifecycle. The two subsequent changes have separate targeted checks. |
| [Swift](https://github.com/n-IA-hane/iOS/tree/lab/companion-calls/companion_lab) | 21 portable tests on Linux | Controller behavior with simulated Apple services and media, including local microphone denial. |
| [Push envelopes](https://github.com/n-IA-hane/mobile-apps-fcm-push/tree/lab/companion-calls/companion_lab) | 19 Node tests | Capability, expiry, envelope contents and package restriction. No live cloud credentials are required. |

The [two recorded calls](demo/README.md) are separate from the software
suite and the [seven earlier Android trials](ANDROID17-FCM.md). The Android
lab used a Google Play emulator with a virtual microphone. The [TURN and
reconnect report](ANDROID17.md) describes the earlier network tests.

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
