# Companion Lab protocol 1

A call provider decides who can answer. A phone decides whether to participate.
The server carries signaling on an authenticated Home Assistant connection. The
operating system presents the call. WebRTC connects the phone to the provider.

This is a proposal for a capability within a future Companion integration.
The lab uses its own namespace to let a server host both protocols.
The wire examples are in [vectors.json](vectors.json) and the types are in
[v1.schema.json](v1.schema.json). The schema describes the payloads inside
[Home Assistant WebSocket messages](https://developers.home-assistant.io/docs/api/websocket/).
The connection supplies request IDs, result envelopes and event subscription IDs.

## One registration per server

An app user first enables the feature on a trusted server. The app opens a
subscription on its existing authenticated WebSocket. The subscription
request carries that server's mobile registration. Here is the request before
adding its normal WebSocket request ID. The registration in the example is fictitious.

```json
{
  "type": "companion_lab/subscribe",
  "webhook_id": "example-registration",
  "versions": [1],
  "capabilities": ["notify", "calls.audio"]
}
```

The server returns the highest supported common version (currently 1) and the
intersection of supported capabilities. A `hello` event carries these values and an
opaque `binding_id`. Unknown capabilities are ignored. No common version or
capability means no subscription. The existing app remains usable.

A binding is scoped to one HA instance, mobile registration, device, user and
authenticated login. A second handset on the same user account cannot operate
this invitation by knowing its ID. A new login must not inherit a pending call.
The app routes by the server that delivered the invitation even when the user
is looking at a dashboard on another server.

**Compatibility.** This lab borrows the existing mobile registration and resolves
it through configuration entries and the device registry. A future native
Companion registration can supply the same identity at this boundary. The
lab does not write to the registration, migrate entities or redefine existing
notification actions. It uses no polling task. A separate Companion Phone
build advertises its existing `native_calls: 2` protocol. That number belongs
to the older application and does not participate in this negotiation.

Keep protocol debugging off on a real installation. Webhook IDs, ICE candidates,
SDP and TURN credentials are sensitive. Transport-level debug logs can contain
them even when the call implementation logs only an error type. Use a protected
Home Assistant connection for remote access.

During an HA restart, the WebSocket server can accept connections before the
call integration loads. If the subscription returns `unknown_command`, the
Android client uses `integration/wait` for `companion_lab` on that socket.
It retries once after an explicit `integration_loaded: true` only if the
registration is still current. No retry follows a denial, logout or timeout.

## Two capabilities

A `notification` carries a short message. The lab uses it to check the connection
before any audio is involved. A `notify`-only client cannot receive calls.

A `calls.audio` subscriber can receive `start` and `end` events. Every participant
has its own random UUID, even when two phones share a number. The provider keeps
its own call ID private. Addresses, credentials, SIP details and session
descriptions stay out of both events.

| Request action | Result | Provider effect |
| --- | --- | --- |
| `get` | Caller, state and remaining ring time | Read a live invitation once before presentation or on reconnect. |
| `answer` | `connecting` | Prepare the participant on manual acceptance. Other destinations remain eligible. |
| `offer` | One SDP answer | Negotiate one bidirectional audio track. |
| `candidate` | Empty result | Pass a remote ICE candidate or the empty end marker to that session. |
| `ready` | `active` for the winner | Check connectivity and ask the provider to commit this participant. |
| `decline` or `busy` | `ended` | Drop one ringing invitation. Other destinations continue. |
| `hangup` | `ended` | Stop preparing or end the connected call through its provider. |

Send actions as `companion_lab/call` with the invitation ID on the same connection.
A description includes `invitation_id`, `state`, `remaining_ms` and `caller`. A terminal
event may precede the result of the command that caused it. Unknown or revoked
invitations return `not_found`. Out-of-order actions return `invalid_state`.
Repeated Answer while connecting and Ready while active are idempotent.
A late command cannot reopen a closed invitation.

### Failure and recovery

- A provider chooses a ringing timeout of up to 90 seconds. The HA event loop's
  monotonic clock enforces it. The absolute deadline is for rejecting stale
  delivery. A phone 1.3 seconds behind HA can see 91.3 seconds on a fresh
  invitation. It still checks `get`. Its local timer uses the shortest of the
  remaining server budget, time to expiry and 90 seconds.
- A disconnected WebSocket has up to 15 seconds to resume a ringing invitation
  on the same login. The original expiry still applies. An explicit unsubscribe
  withdraws consent immediately. Media setup and active calls end on disconnect.
  After a server restart, a previous ID is unknown. A client must resubscribe.
- Duplicate starts show one call. An end received before a start suppresses the
  stale start. Clear the decline, answer and notification controls at teardown.
  One active installation can be busy while other devices remain available.
- Setup has a 25-second budget. Each provider operation is bounded to 15 seconds.
  A cancellation interrupts an outstanding negotiation. After detaching the
  participant, close the peer and release any reserved media resources.
- Terminal reasons are `answered_elsewhere`, `cancelled`, `expired`, `declined`,
  `busy`, `failed`, `hangup` and `revoked`. A receiver never reopens a terminal call.

## Implement a provider

See the [Python interface](../custom_components/companion_lab/calls.py) and the
[standalone doorbell](../custom_components/companion_lab_demo/__init__.py).

1. Resolve the intended user and device and check your own permissions. The
   provider chooses the permitted targets. Capability discovery alone grants
   no permission to call another user's phone.
2. Get the hub from `hass.data["companion_lab"]`, check `hub.targets("calls.audio")`
   and call `hub.ring(device_id, user_id, caller, timeout, participant)` once per
   recipient. An unavailable or busy phone returns `None`.
3. Prepare one participant on `async_answer`. Supply an SDP answer in `async_offer`
   and handle trickle ICE in `async_candidate`. Start the microphone muted.
4. Return true from `async_ready` only after a connected participant wins your
   existing answer decision. Return false when someone else answered. End the
   losing invitations with `await invitation.end("answered_elsewhere")`.
5. On `async_close(reason, withdraw=...)`, release local media in all cases.
   Withdraw the participant from your call only if the device or server initiated
   the end. Provider-initiated ends pass `withdraw=False` to avoid recursion.

The demo selects the first connected phone. A PBX can also select a SIP phone
or a browser through the very same decision. Media stays with the provider.
VoIP Stack requests current ICE servers from HA on each offer. The phone uses
`web_rtc/ice_servers`. SDP is limited to 65,536 characters, trickled candidates
to 48 per invitation and 1,024 characters each. Only audio is supported here.
A future video capability should negotiate send and receive separately.

## Delivery when the app is suspended

The live lab uses only the established WebSocket. The [wake simulator](https://github.com/n-IA-hane/mobile-apps-fcm-push/tree/lab/companion-calls/companion_lab)
uses synthetic references to test a possible second route. It sends nothing.
A future delivery service needs a stable registration, authorized tokens per
installation, rotation, revocation, deduplication and separate rate limits.
The lab's in-memory binding cannot route a cold start on its own.

On Android a future high-priority data message should wake only for a visible
incoming call. The [Android app](https://github.com/n-IA-hane/android/tree/lab/companion-calls)
uses the system call channel and the native WebRTC module. Google delivery is
outside the tested path.

On iOS the [Swift prototype](https://github.com/n-IA-hane/iOS/tree/lab/companion-calls/companion_lab)
uses a separate PushKit registration. Report a mandatory incoming call to
CallKit immediately, then verify the invitation through the authenticated
connection. CallKit audio activation and the provider's acceptance are both
required before microphone audio flows. Updates and cancellations travel on
the established session, following [Apple's PushKit guidance](https://developer.apple.com/documentation/pushkit/responding-to-voip-notifications-from-pushkit).

The future relay should accept a single wake request for a still-ringing
participant and refuse arbitrary notification content. The simulated wake
contains only a version, binding ID, invitation ID, deadline, type and kind.
A wake provides no authority to read caller details, answer or initiate media.
