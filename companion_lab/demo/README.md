# Two incoming calls on Android 17

[Run the local doorbell](../README.md#try-a-call-without-a-pbx) · [Jump to the Firebase recording](#an-incoming-call-with-the-screen-off) · [Sequence diagrams](../protocol/flows.md)

These are screen recordings of the same Companion prototype on a Google Play
emulator. The captions and timing panels come from the lab measurements.
Both clips are silent. Select a preview to open the full resolution MP4.
The local doorbell is reproducible with the published components. The Firebase
recording also required a private delivery adapter and sender.

## Local doorbell

[![Home Assistant rings the demo doorbell. The Android phone answers and three tone indicators show audio returning to the phone.](doorbell-echo.gif)](doorbell-echo.mp4?raw=true)

[Play or download the local echo test · 22 seconds](doorbell-echo.mp4?raw=true)

We disabled the PBX, disconnected the test network from the internet,
removed the wake adapter and stopped the TURN server. Home Assistant and
the Android emulator could still reach each other directly. A separate
ring-and-cancel check cleared the alert before any answer.

| Time in the recording | What happened |
| --- | --- |
| 0:02 | An administrator runs `companion_lab_demo.ring`. Android shows **Demo doorbell**. |
| 0:06 | We tap Answer. The Android client and the demo provider open a direct WebRTC connection. |
| 0:09 | The test sends 661, 997 and 1423 Hz to the virtual microphone in sequence. Check marks show the first detection of each tone in playback. |
| 0:18 | We hang up. The media socket closes and the call notification disappears. |

We detected the tones in that order. The detector matched 1.50, 1.25 and
1.00 seconds respectively, with gaps between some matching windows. Repeating
the input before and after the call gave zero matches. This verifies the
echo path. It does not measure continuous speech quality.

## An incoming call with the screen off

[![A call from Front door wakes the app. A manual press of Power reveals the call. The tester unlocks, answers and hangs up.](android-firebase.gif)](android-firebase.mp4?raw=true)

[Play or download the Firebase test · 28 seconds](android-firebase.mp4?raw=true)

A SIP test phone named **Front door** rang the Android client
through VoIP Stack. We disconnected the app's HA socket and left Google Play services
online. When the call arrived, the lab restored network access to HA before
releasing the Firebase message. The app process was running in the background.

| Time in the recording | What happened |
| --- | --- |
| 0:00 | The screen goes off. The test interrupts the HA connection. |
| 0:04 | FCM delivers a reference. Android reconnects and reads the caller from HA. The event panel shows measured times relative to the SIP INVITE. |
| 0:06 | We press Power. The lock screen shows the incoming call. |
| 0:10 | We unlock the emulator and open the notification shade. |
| 0:14 | We tap Answer. The provider confirms the connection and audio starts. |
| 0:19 | The caption reports the test tones measured at the two receivers. |
| 0:24 | We tap Hang Up. HA closes both TURN allocations and all 21 PBX resource counters return to zero. |

In this recording the FCM callback ran about **323 ms** after the INVITE.
HA delivered the invitation at **439 ms** and Android's call notification
was first sampled at **567 ms**. The emulator's display stayed off until
Power was pressed. The screen recording covers the top of the display.
The event panels replace part of the dark interval and the final idle screen.

At the Android output we measured a continuous 440 Hz tone for 5.75 seconds.
At the SIP caller, we measured 997 Hz from the Android virtual microphone
for 7 seconds. We observed 451 SRTP audio packets from Android and 452 from
HA, with no gaps in sequence numbers. No microphone audio was sent before
answer.

The [earlier Doze and cancellation trials](../ANDROID17-FCM.md) were separate
calls. The cloud test used a private delivery adapter and sender.

## Reproducing the two paths

Both recordings used Home Assistant 2026.11.1 and the same [private Android
debug build](https://github.com/n-IA-hane/android/commit/4b94920bbe4c52eb4a3a3aed982bd38628c810cf).
Its Firebase resources and signing keys stay private. The local doorbell
used only the open HA connection for call signaling.

### Can I reproduce the local call with the minimal build?

Yes. In a separate run we built [Android revision 1bd9985a3](https://github.com/n-IA-hane/android/commit/1bd9985a3879b244843e129a7085fa9c03793b3b)
with the repository's mock configuration and installed it on the x86_64
Android 17 emulator. Follow the [minimal build instructions](https://github.com/n-IA-hane/android/blob/lab/companion-calls/docs/companion-calls.md#build-and-install-the-minimal-app)
and [server setup](../README.md#try-a-call-without-a-pbx). No Firebase project
is required for this path.

With only the lab and demo custom integrations loaded, the phone registered
without a cloud push URL or token. All three actions used one HA WebSocket.

- `notice` displayed **Companion Lab is connected**.
- `ring` followed by `cancel` cleared the alert before any audio session.
- A second `ring` followed by Answer returned all three test tones in order.
  We observed gaps in tone detection. Hangup closed the direct WebRTC
  socket and released the Android call service.

The [server-side tests](../VERIFY.md) run without Android hardware. The
[Swift package](https://github.com/n-IA-hane/iOS/tree/lab/companion-calls/companion_lab)
exercises the portable iOS logic. Neither recording demonstrates iPhone
delivery, process restart, a physical handset or operation on a cellular network.
