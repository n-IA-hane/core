# Incoming calls, from invitation to hangup

[Overview](../README.md) · [Wire format](README.md) · [Example messages](vectors.json) · [Android measurements](../ANDROID17-FCM.md)

**What should a Companion app do if another phone answers while it is reconnecting?**
That timing question connects three parts of the design. Home Assistant knows which installation is authorized. The doorbell or PBX knows who took the call. The platform decides how and when to show it.

## 1. One app, two servers

A user has connected a phone to home and work. Home offers audio calls. Work runs an older server. Each connection negotiates for its own registration. The opt-in belongs to that server, even if the user switches dashboards.

```mermaid
sequenceDiagram
    participant H as Home
    participant A as Android
    participant W as Work
    Note over H,W: Existing authenticated HA connections
    A->>H: Subscribe for this installation
    H-->>A: v1, notify and calls.audio
    H-->>A: hello with binding ID
    A->>W: Subscribe if enabled for Work
    W-->>A: Unknown command
    Note over A,W: No calls if support stays unavailable
    W-->>A: Ordinary Local Push still uses its channel
    H-->>A: Incoming call for Home
    A->>H: Get invitation on Home
```

This is the intended coexistence behavior. We tested the subscription and Local Push paths separately in software. The Firebase trial used one test server. A live dual-server trial remains open. During server startup, Android waits once for the integration to load before deciding that calls are unavailable. The [exact retry conditions](README.md#one-registration-per-server) prevent an authorization failure from becoming a retry loop.

The experiment resolves the current Mobile App registration on the server. The future Companion integration could supply that identity and the negotiated capabilities. The provider would still offer a call to a device and decide when to accept it. See [Companion roadmap #248](https://github.com/OpenHomeFoundation/roadmap/issues/248) for the scope of the planned migration.

## 2. The Android connection is closed

A private sender can reach a previously enrolled phone. The push contains only an opaque invitation ID, a binding ID, an expiry, a version and the two fields identifying a call start. To retrieve the caller or answer, the phone reconnects with its existing HA login.

```mermaid
sequenceDiagram
    participant P as Provider
    participant H as HA
    participant F as FCM
    participant A as Android
    P->>H: Offer to this device
    alt HA socket open
        H->>A: Start on existing socket
    else Socket closed, phone enrolled
        H->>F: Recheck pending call and send wake
        F-->>A: Call reference and expiry
        A->>H: Reconnect and subscribe
        H-->>A: hello, then start if still ringing
    end
    A->>H: Get current invitation
    H-->>A: Caller and remaining time
    A->>A: Present in Telecom
    A->>H: User taps Answer
    H->>P: Prepare participant
    Note over P,A: Negotiate WebRTC over the HA connection
    A->>H: Media connected, ready
    H->>P: Confirm this participant
    P-->>H: Accepted
    H-->>A: Active
    P->>A: WebRTC audio, direct or via TURN
    A->>P: Microphone audio on the same peer
```

The example shows the successful path. The sender drops a wake when the call ends before dispatch. Android ignores a stale or mismatched wake. If the socket is already open, the invitation travels over it. Only signaling goes through the lab. In the [Doze trial](../ANDROID17-FCM.md), the existing Android process received the wake 297 ms after the SIP INVITE and the first call notification was observed at about 440 ms. The display stayed off.

## 3. A desk phone picks up during setup

The Android user taps Answer while somebody else picks up a desk phone. The PBX can see both participants. It can accept the desk phone before Android finishes connecting.

```mermaid
sequenceDiagram
    participant A as Android
    participant H as HA
    participant P as PBX
    participant D as Desk phone
    P->>H: Invite Android
    P->>D: Ring
    H->>A: Start
    A->>H: Answer
    H->>P: Prepare WebRTC
    D->>P: Pick up
    P-->>H: Desk phone won
    H-->>A: End, answered_elsewhere
    A->>A: Stop ringing and release media
    Note over P,D: Conversation continues on the desk phone
```

A phone can decline its own invitation without cancelling the other phones. If the caller hangs up before anyone answers, the reason is `cancelled`. If another participant wins, the reason is `answered_elsewhere`. These are reasons on the same terminal event, sent over each live authenticated connection.

## 4. The call ends while the app reconnects

| When the provider ends the call | What the receiver can learn |
| --- | --- |
| Before the sender dispatches a wake | No wake is sent. |
| After wake delivery, before the app reconnects | A late `get` or `answer` returns `state: ended` and the same reason as the live event. |
| While the app is connected | The app receives `kind: end` with the specific reason. |

After a VoIP wake, report the incoming call immediately. Resume on the
authenticated connection with `get`. If HA still reports ringing, keep the
existing call. Hold any pending Answer action until connected. If HA returns
`ended` or sends an end event, fail the pending Answer action first and report
the end to CallKit once.

| HA reason | CallKit end reason |
| --- | --- |
| `answered_elsewhere` | `.answeredElsewhere` |
| `declined_elsewhere` or `declined` | `.declinedElsewhere` |
| `cancelled` or `hangup` | `.remoteEnded` |
| `timeout` or legacy `expired` | `.unanswered` |
| Anything else, including `failed`, `busy` and `revoked` | `.failed` |

The [late wake tests](../checks/test_wake.py) cover the original login, a
different phone, revocation and expiry. Once the retention window closes, HA
returns `not_found` as it does for an unknown or unauthorized reference.

## What changes on iOS?

The [Swift experiment](https://github.com/n-IA-hane/iOS/tree/lab/companion-calls/companion_lab) uses the same invitation vocabulary. For a VoIP push requiring a report, the adapter reports to CallKit immediately and checks with HA afterwards. Android verifies the invitation before presentation. Apple's [PushKit guidance](https://developer.apple.com/documentation/pushkit/responding-to-voip-notifications-from-pushkit) recommends using the server connection for cancellation and updates. Only a start is eligible for a VoIP push in this experiment.

The portable Swift controller has software tests. Restoring a trusted binding on cold launch, integrating the Apple app and testing PushKit, CallKit and audio on an iPhone remain open. The Android trial deliberately kept the app process alive.
