# Incoming audio calls for Companion

A visitor presses the doorbell. The wall tablet, two phones and a desk phone
ring. Someone picks up the desk phone while Android is still connecting.
The doorbell or PBX knows who answered and tells the other devices to stop.

[Watch two Android demos](demo/README.md) · [Run the local doorbell](#try-a-call-without-a-pbx) · [Follow the messages](protocol/flows.md) · [Review the protocol](protocol/README.md)

This independent experiment for [Home Assistant discussion #5974](https://github.com/orgs/home-assistant/discussions/5974)
runs as two custom integrations on stock Home Assistant. The client opts in
per server. A phone uses its Home Assistant login and can receive calls from
different providers without SIP credentials. The existing Mobile App integration
and the official push service stay unchanged.

## Start with the local doorbell

[![The Home Assistant demo doorbell rings an Android phone and returns the microphone audio over the LAN](demo/doorbell-echo.gif)](demo/doorbell-echo.mp4?raw=true)

[Play the local recording · 22 seconds](demo/doorbell-echo.mp4?raw=true) · [Watch the Firebase wake test · 28 seconds](demo/README.md#an-incoming-call-with-the-screen-off)

The local call above worked with internet access disabled. To try it, use
the **Android lab branch** linked below. The Companion Phone APK in the
original discussion speaks a different protocol.

## Try a call without a PBX

Get just the lab directory from this fork.

```sh
git clone --depth 1 --filter=blob:none --sparse --branch lab/companion-calls https://github.com/n-IA-hane/core.git companion-demo
cd companion-demo
git sparse-checkout set companion_lab
cd companion_lab
```

You need a disposable Home Assistant instance with **Mobile App** enabled and
an Android phone or emulator on a network that permits direct WebRTC audio.
The demo rings for 30 seconds. Use headphones to avoid feedback.

1. Copy the two folders inside [custom_components](custom_components) to
   the test instance's `custom_components` folder. Add these entries to
   `configuration.yaml` and restart the test instance.

   ```yaml
   companion_lab:
   companion_lab_demo:
   ```

2. Follow the [Android build and installation steps](https://github.com/n-IA-hane/android/blob/lab/companion-calls/docs/companion-calls.md#build-and-install-the-minimal-app)
   in a separate test profile. The minimal build needs no Firebase project.
3. Add your test server in Companion. On that trusted server, enable
   **Remotely control app & device** under **Security**. Open **Persistent
   connection**, choose **Always** and enable **Incoming calls**. Allow
   microphone, notifications and, when requested, local network access.
4. As an administrator, open **Developer tools > Actions** in Home Assistant.
   Select `companion_lab_demo.ring`, choose the registered Android device and
   run the action. Answer and speak. You should hear your own voice returned
   by the server.
5. Hang up or run `companion_lab_demo.cancel`. To test the subscription on its
   own, run `companion_lab_demo.notice`. The app should show **Companion Lab
   is connected**. See [cleanup instructions](VERIFY.md#removal) when done.

[Watch the local echo test](demo/README.md#local-doorbell) · [Run the software tests without a phone](VERIFY.md)

## Which part belongs where?

![Connected Android devices use the HA socket. A previously enrolled disconnected phone can use Firebase to reconnect. WebRTC carries the audio after acceptance.](demo/delivery.svg)

| Component | Responsibility and scope |
| --- | --- |
| [Companion Lab](custom_components/companion_lab) | Match the authenticated connection to the opted-in device and deliver one invitation per phone. |
| [Demo doorbell](custom_components/companion_lab_demo) | Choose a winner and echo that participant's microphone over a direct WebRTC connection. |
| [VoIP Stack](https://github.com/n-IA-hane/esphome-intercom/tree/dev/tools/companion_lab) | An optional second provider. Phone, browser, ESP and SIP clients can share an extension. |
| [Android](https://github.com/n-IA-hane/android/blob/lab/companion-calls/docs/companion-calls.md) | Handle the system call with Core-Telecom and connect the existing native WebRTC module. Tested on an Android 17 emulator. |
| [Swift and iOS](https://github.com/n-IA-hane/iOS/tree/lab/companion-calls/companion_lab) | Exercise the portable controller. App integration, PushKit delivery and physical CallKit tests remain open. |
| [Push messages](https://github.com/n-IA-hane/mobile-apps-fcm-push/tree/lab/companion-calls/companion_lab) | Build and validate the Android and Apple envelopes offline. The live Android trial used a separate private sender. |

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

## When a phone wakes late

Someone answers on the tablet while the phone reconnects. The phone can now
learn that another device answered, even after the live invitation is gone.
Following [FRHOME's suggestion](https://github.com/orgs/home-assistant/discussions/5974#discussioncomment-20428941),
the server keeps the result for the ring timeout plus 60 seconds. In the demo
that gives the phone 90 seconds after the invitation ends. Only an invited
phone on the original login can retrieve its result.
[Follow the late wake and CallKit sequence](protocol/flows.md#4-the-call-ends-while-the-app-reconnects).

## Review and reproduce

- [Wire diagrams, coexistence with older servers and cancellation](protocol/flows.md)
- [Protocol, ownership, failure cases and migration](protocol/README.md)
- [Machine-readable schema](protocol/v1.schema.json) and [shared examples](protocol/vectors.json)
- [Tests and limits](VERIFY.md)

The [Companion roadmap](https://github.com/OpenHomeFoundation/roadmap/issues/248)
starts with migration of existing features. The lab tests device registration and
a notification independently of its optional incoming audio capability.
[Two-way audio](https://github.com/OpenHomeFoundation/roadmap/issues/201) supplies
useful media primitives. A native incoming call also needs a destination, expiry,
an answer decision and a way to end the call on every device.
