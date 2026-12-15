# Companion Lab protocol 1

[Sequence diagrams](flows.md) · [Try the demo](../README.md#try-a-call-without-a-pbx) · [Recorded calls](../demo/README.md)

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

The current Android lab build requires both `notify` and `calls.audio` in the reply.
The server can negotiate a smaller common set with a different client.

A `calls.audio` subscriber can receive `start` and `end` events. All invited phones
can share one opaque UUIDv4 in the existing `invitation_id` field. The server
uses the authenticated subscription to select that phone's participant. The
provider keeps its internal call ID private. Addresses, credentials, SIP details and session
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
A live description includes `invitation_id`, `state`, `remaining_ms` and `caller`. A terminal
event may precede the result of the command that caused it. Unknown, expired or
unauthorized references return `not_found`. Out-of-order actions return `invalid_state`.
Repeated Answer while connecting and Ready while active are idempotent.
A late command cannot reopen a closed invitation.

### Resume or answer after the call ends

A late `get` (resume) or `answer` (accept) succeeds with just this result,
including when another phone wins while an answer is pending.

```json
{"state": "ended", "reason": "answered_elsewhere"}
```

The live `kind: end` event carries the same reason. Neither path sends another
push or starts media. Providers can signal `declined_elsewhere` when a decline
ends the call for everyone. A local `decline` only withdraws one phone.
The [CallKit table](flows.md#4-the-call-ends-while-the-app-reconnects) covers
all reasons. Clients must handle a terminal result before reading caller fields.

The in-memory record is keyed by call UUID. Each invited participant has its
own outcome so that an active winner and a dismissed phone can coexist. Each
outcome contains a reason, a monotonic expiry and a fingerprint of the original
registration, device, user, login and webhook. It contains no caller or media.
The server rechecks the authorized `calls.audio` subscription at lookup. The
window lasts the configured ring duration plus 60 seconds after the participant
ends, up to 150 seconds. Reads never extend it. An explicit unsubscribe or
revocation removes access. A server restart clears all records.

### Failure and recovery

- The server's monotonic clock enforces the ringing budget, up to 90 seconds.
  On the authenticated socket, the client validates the timestamp's format and
  asks HA for `remaining_ms`. A phone ten seconds ahead can still receive an
  eight-second call. Start the local countdown at the monotonic time of the
  request and deduct the round trip. A replay can only shorten this deadline.
  An unsolicited wake still requires a future absolute expiry.
- Reloading Mobile App suspends new invitations until the same registration
  loads again. The existing subscription survives. Removing or disabling the
  device, changing its owner or rotating its webhook withdraws access.
- If the replacement socket arrives first, the same authorized login may take
  over its own registration. The old subscription loses control immediately.
  Close and unsubscribe callbacks from that socket cannot remove its replacement.
- After socket loss, a ringing phone has up to 15 seconds to rejoin with the
  same login. The same invitation ID and deadline are replayed. Android waits
  for the retiring Telecom presentation before presenting the replacement.
  Media setup and active calls end on disconnect. An explicit unsubscribe
  revokes the route immediately. Server restart retires all invitation IDs.
- Duplicate starts show one call. An end received before a start suppresses the
  stale start. Clear the decline, answer and notification controls at teardown.
  One active installation can be busy while other devices remain available.
- Setup has a 25-second budget. Each provider operation is bounded to 15 seconds.
  A cancellation interrupts an outstanding negotiation. After detaching the
  participant, close the peer and release any reserved media resources.
- Ring expiry is `timeout`. Setup failure is `failed`. A revoked subscription
  can receive a final `revoked` event but cannot retrieve a retained result.

## Implement a provider

See the [Python interface](../custom_components/companion_lab/calls.py) and the
[standalone doorbell](../custom_components/companion_lab_demo/__init__.py).

1. Resolve the intended user and device and check your own permissions. The
   provider chooses the permitted targets. Capability discovery alone grants
   no permission to call another user's phone.
2. Get the hub from `hass.data["companion_lab"]`, check `hub.targets("calls.audio")`
   and generate a fresh `call_id = uuid4()` once per call. Pass that same UUID
   to `hub.ring(device_id, user_id, caller, timeout, participant, call_id=call_id)`
   for each recipient. Omitting it generates a fresh UUID for a single offer.
   An unavailable or busy phone returns `None`.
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

The shipped test clients use their authenticated WebSocket. A trusted delivery
adapter can explicitly attach a wake route to a live, authorized installation
with `detach = hub.attach_wake(device_id, binding_id, enqueue)`. Use the binding
returned by that installation's authenticated `hello`. The adapter must obtain
the user's consent and own the delivery token. There is no public token setter.

While the socket is open, it receives the invitation directly. After socket
loss, an enrolled installation remains eligible for calls only. A single
synchronous, nonblocking `enqueue` receives the [wake message builder](https://github.com/n-IA-hane/mobile-apps-fcm-push/tree/lab/companion-calls/companion_lab)
snapshot with `hello`, `start`, `state` and `remaining_ms`. The adapter must drop
expired or withdrawn work before delivery. Only the original HA login can
reconnect and fetch the caller. A late cleanup from a previous adapter cannot
detach its successor. Call `detach()` when consent or the token is withdrawn.

The registration survives app socket loss in memory. Logout, an explicit
unsubscribe, removal or replacement of the registration and server shutdown
revoke it. A production delivery service still needs secure token storage,
re-enrollment after a server restart, rate limits and physical validation.
The included tests use a local queue and synthetic token references. They
never contact Apple or Google.

An opt-in private [Android build](https://github.com/n-IA-hane/android/tree/lab/companion-calls)
can use an urgent FCM data message to resume its existing HA connection.
The client checks the registration and deadline before requesting a reconnect.
Only the authenticated invitation starts ringing. The [delivery trial](../ANDROID17-FCM.md)
used a separate sender and kept the Android process alive.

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
