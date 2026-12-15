# Companion Lab

A visitor presses the doorbell. The wall tablet, a desk phone and two mobiles ring.
Someone answers on the tablet. Both mobiles stop ringing, even if one of them
was still connecting its audio.

This experiment gives an integration a way to offer an incoming audio call
to a Companion installation. The same interface works with the included
demo doorbell and with a PBX. Each provider can see all of its own destinations
and decides who gets the call.

```text
                   Home Assistant
                          │
       ┌──────────────────┴─────────────────┐
       │                                    │
 Demo doorbell                     VoIP Stack
       │                            ├─ SIP phone
       │                            ├─ Browser
       │                            └─ ESP intercom
       └──────────────────┬─────────────────┘
                          │
                    Companion Lab
                 one invite per phone
                          │
            ┌─────────────┴──────────────┐
            │                            │
      Live HA socket              Optional wake
            │                   FCM / APNs demo
            │                            ┊
            └─────────────┬──────────────┘
                  ┌───────┴────────┐
                  │                │
               Android            iOS
             Core-Telecom       CallKit
                  │                │
                  └───────┬────────┘
                          │
             WebRTC audio with provider
                direct or through TURN
```

**Status.** This is an independent prototype on a fork. All server code lives
under this directory. Home Assistant Core, its built-in `mobile_app` integration
and the existing notification service stay unchanged. The protocol is a
proposal for [discussion 5974](https://github.com/orgs/home-assistant/discussions/5974).

| Part | What you can try |
| --- | --- |
| [Companion Lab](custom_components/companion_lab) | Subscribe over HA's authenticated WebSocket, negotiate capabilities, exchange call events and signaling. |
| [Demo doorbell](custom_components/companion_lab_demo) | Send a test message, ring one or more phones and hear your own voice. Runs locally without a phone account. |
| [Android](https://github.com/n-IA-hane/android/blob/lab/companion-calls/docs/companion-calls.md) | Opt in per server. Answer through Android Telecom and talk over native WebRTC. |
| [iOS](https://github.com/n-IA-hane/iOS/tree/lab/companion-calls/companion_lab) | Exercise the portable Swift controller and inspect the CallKit and PushKit adapters. App wiring, signing and physical testing remain open. |
| [Wake messages](https://github.com/n-IA-hane/mobile-apps-fcm-push/tree/lab/companion-calls/companion_lab) | Check Android and iOS payloads offline. A separate private sender exercised Google delivery. No production service is deployed. |
| [VoIP Stack](https://github.com/n-IA-hane/esphome-intercom/tree/dev/tools/companion_lab) | Share an extension with existing SIP, ESP and dashboard clients. The phone needs no SIP credentials. |

## Try a call without a PBX

Use a disposable Home Assistant instance with the official mobile app integration
enabled. Copy the two folders inside [custom_components](custom_components) to
the instance's `custom_components` directory. Add these entries to its configuration
and restart the test instance.

```yaml
companion_lab:
companion_lab_demo:
```

1. Build the [Android lab branch](https://github.com/n-IA-hane/android/tree/lab/companion-calls).
   Use a separate test profile. The distributed Companion Phone APK uses VoIP
   Stack's own interface. This prototype tests a shared interface that a
   doorbell or another provider can also use.
2. Onboard the test server normally. Grant access to notifications, microphone and,
   where required, the local network. In the server's Companion settings open
   **Persistent connection**, choose **Always** and enable **Incoming calls**.
3. As an administrator, open **Developer tools > Actions**. Run
   `companion_lab_demo.notice` for the phone. A test message confirms the
   subscription without starting a call.
4. Put on headphones. Run `companion_lab_demo.ring` with that device selected.
   Answer and speak. The demo sends your audio back to you on the local network.
   With two phones selected the first to connect hears the echo. A decline
   withdraws just that phone.
5. Hang up or use `companion_lab_demo.cancel`. Turn off **Incoming calls** to
   withdraw the subscription. Remove the two entries and restart to retire the lab.

Only the demo depends on aiortc. It uses direct LAN candidates and keeps no
recordings. Other providers choose their own media engine. For example, VoIP Stack
uses the current HA WebRTC servers to support TURN. A TURN server helps audio
cross networks. It cannot wake a suspended app.

## What happens when two phones answer?

```mermaid
sequenceDiagram
    participant P as Provider
    participant H as Companion Lab
    participant A as Phone A
    participant B as Phone B
    P->>H: Offer to A and B
    H->>A: Start A
    H->>B: Start B
    A->>H: Get A, then answer
    B->>H: Get B, then answer
    H->>P: Prepare both participants
    A->>H: Audio offer and ICE
    H->>P: Forward signaling for A
    P-->>H: SDP answer
    H-->>A: SDP answer
    A->>H: Ready
    H->>P: May A take this call?
    P-->>H: Commit A, withdraw B
    H-->>B: End B, answered elsewhere
    H-->>A: Active
    A->>P: WebRTC microphone audio
    P->>A: WebRTC speaker audio
    A->>H: Hang up
    H->>P: Release A
```

The diagram shows the demo provider, which can prepare both phones at once.
On a normal VoIP Stack call, browsers and mobile clients on the same extension
take turns preparing their media. A second phone can press Answer while the
first one connects. The SIP phone can still win during that wait.

Conversation audio starts once the provider confirms the winner.

## What happens if the app disconnects?

During ringing the same login can resume its invitation for up to 15 seconds,
within the original deadline. Reloading Mobile App keeps a valid subscription.
A negotiated conversation ends when its connection is lost.

If the phone was already asleep when the call started, a trusted adapter can
queue a wake through [an opt-in registration](protocol/README.md). The phone
must reconnect to retrieve the caller's name or answer. The registration
lives in memory until revoked or HA restarts. The standard walkthrough uses an
open connection. We tested the optional wake path with a private sender.

## Measurements

The [Android 17 lab report](ANDROID17.md) follows the same incoming call through
a forced TURN route, the delayed-start case and a full hangup. In a separate
[Firebase trial](ANDROID17-FCM.md), the emulator received four real Google
messages, including one in deep Doze. Telecom reported ringing while the
display stayed off. We unlocked the emulator to answer.

## Review and reproduce

- [Protocol, ownership, failure cases and migration](protocol/README.md)
- [Machine-readable schema](protocol/v1.schema.json) and [shared examples](protocol/vectors.json)
- [Tests and limits](VERIFY.md)

The [Companion roadmap](https://github.com/OpenHomeFoundation/roadmap/issues/248)
starts with migration of existing features. The lab tests device registration and
a notification independently of its optional incoming audio capability.
[Two-way audio](https://github.com/OpenHomeFoundation/roadmap/issues/201) supplies
useful media primitives. A native incoming call also needs a destination, expiry,
an answer decision and a way to end the call on every device.
